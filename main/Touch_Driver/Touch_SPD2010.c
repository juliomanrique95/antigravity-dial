#include "Touch_SPD2010.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"

static const char *TAG_TP = "SPD2010_TP";

SPD2010_Touch touch_data = {0};
uint8_t Touch_interrupts = 0;

#define TP_MAX_TRACKED_IDS   (10)
#define TP_ABSENT_EXPIRE_US  (50000)
#define TP_IDLE_EXPIRE_US    (90000)

typedef struct {
  bool active;
  uint16_t x;
  uint16_t y;
  uint8_t weight;
  int64_t last_seen_us;
} tp_id_slot_t;

static portMUX_TYPE s_tp_snap_mux = portMUX_INITIALIZER_UNLOCKED;
static tp_id_slot_t s_id_pts[TP_MAX_TRACKED_IDS] = {0};
static tp_multi_frame_t s_multi_snap = {0};
static uint8_t s_i2c_err_cnt = 0;
static int64_t s_int_low_since_us = 0;

static void tp_reset_contacts(void)
{
  portENTER_CRITICAL(&s_tp_snap_mux);
  memset(s_id_pts, 0, sizeof(s_id_pts));
  s_multi_snap.count = 0;
  s_multi_snap.any_pressed = false;
  s_multi_snap.timestamp_us = esp_timer_get_time();
  s_multi_snap.seq++;
  portEXIT_CRITICAL(&s_tp_snap_mux);
}

static void spd2010_recover(void)
{
  ESP_LOGW(TAG_TP, "Recovering SPD2010 touch controller...");
  s_i2c_err_cnt = 0;
  s_int_low_since_us = 0;
  tp_reset_contacts();
  SPD2010_Touch_Reset();
  SPD2010_Touch tmp = {0};
  for (int i = 0; i < 6; i++) {
    tp_read_data(&tmp);
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

/* SPD2010 requires separate WRITE (with STOP) + 200us delay + READ transactions.
 * Repeated-start write-read fails on this controller. */
esp_err_t I2C_Read_Touch(uint8_t Driver_addr, uint16_t Reg_addr, uint8_t *Reg_data, uint32_t Length)
{
  if (!Reg_data || Length == 0) {
    return ESP_ERR_INVALID_ARG;
  }
  uint8_t buf_addr[2];
  buf_addr[0] = (uint8_t)(Reg_addr >> 8);
  buf_addr[1] = (uint8_t)Reg_addr;
  I2C_Lock();
  esp_err_t err = i2c_master_write_to_device(I2C_MASTER_NUM, Driver_addr, buf_addr, 2, pdMS_TO_TICKS(100));
  if (err != ESP_OK) {
    I2C_Unlock();
    return err;
  }
  esp_rom_delay_us(200);
  err = i2c_master_read_from_device(I2C_MASTER_NUM, Driver_addr, Reg_data, Length, pdMS_TO_TICKS(100));
  esp_rom_delay_us(200);
  I2C_Unlock();
  return err;
}

esp_err_t I2C_Write_Touch(uint8_t Driver_addr, uint16_t Reg_addr, uint8_t *Reg_data, uint32_t Length)
{
  if (Length > 30 || (Length > 0 && !Reg_data)) {
    return ESP_ERR_INVALID_SIZE;
  }
  uint8_t buf[32];
  buf[0] = (uint8_t)(Reg_addr >> 8);
  buf[1] = (uint8_t)Reg_addr;
  if (Length > 0) {
    memcpy(&buf[2], Reg_data, Length);
  }
  I2C_Lock();
  esp_err_t err = i2c_master_write_to_device(I2C_MASTER_NUM, Driver_addr, buf, Length + 2, pdMS_TO_TICKS(100));
  esp_rom_delay_us(200);
  I2C_Unlock();
  return err;
}

uint8_t Touch_Init(void) {
  gpio_config_t int_cfg = {
    .pin_bit_mask = BIT64(EXAMPLE_PIN_NUM_TOUCH_INT),
    .mode = GPIO_MODE_INPUT,
    .pull_up_en = GPIO_PULLUP_ENABLE,
    .pull_down_en = GPIO_PULLDOWN_DISABLE,
    .intr_type = GPIO_INTR_DISABLE,
  };
  gpio_config(&int_cfg);

  SPD2010_Touch_Reset();
  SPD2010_Read_cfg();

  /* Drive SPD2010 BIOS -> CPU -> point-mode startup handshake before LVGL starts */
  SPD2010_Touch tmp = {0};
  for (int i = 0; i < 10; i++) {
    tp_read_data(&tmp);
    vTaskDelay(pdMS_TO_TICKS(20));
  }
  ESP_LOGI(TAG_TP, "SPD2010 touch initialized (INT=GPIO%d)", EXAMPLE_PIN_NUM_TOUCH_INT);
  return true;
}

/* Reset controller */
uint8_t SPD2010_Touch_Reset(void)
{
  Set_EXIO(TCA9554_EXIO1, false);
  vTaskDelay(pdMS_TO_TICKS(50));
  Set_EXIO(TCA9554_EXIO1, true);
  vTaskDelay(pdMS_TO_TICKS(120));
  return true;
}

uint16_t SPD2010_Read_cfg(void) {
  read_fw_version();
  return 1;
}

void Touch_Read_Data(void) {
  uint8_t touch_cnt = 0;
  SPD2010_Touch touch = {0};
  if (tp_read_data(&touch) != ESP_OK) {
    touch_data.touch_num = 0;
    return;
  }

  touch_cnt = (touch.touch_num > CONFIG_ESP_LCD_TOUCH_MAX_POINTS ? CONFIG_ESP_LCD_TOUCH_MAX_POINTS : touch.touch_num);
  touch_data.touch_num = touch_cnt;
  for (int i = 0; i < touch_cnt; i++) {
    touch_data.rpt[i].x = touch.rpt[i].x;
    touch_data.rpt[i].y = touch.rpt[i].y;
    touch_data.rpt[i].weight = touch.rpt[i].weight;
  }
}

bool Touch_Get_xy(uint16_t *x, uint16_t *y, uint16_t *strength, uint8_t *point_num, uint8_t max_point_num) {
  SPD2010_Touch touch = {0};
  int64_t now_us = esp_timer_get_time();

  esp_err_t err = tp_read_data(&touch);
  if (err != ESP_OK) {
    s_i2c_err_cnt++;
    if (s_i2c_err_cnt >= 5) {
      spd2010_recover();
      if (point_num) *point_num = 0;
      return false;
    }
  } else {
    s_i2c_err_cnt = 0;
  }

  bool got_active = (err == ESP_OK && touch.touch_num > 0);
  bool changed = false;

  if (got_active) {
    bool seen_id[TP_MAX_TRACKED_IDS] = {0};
    uint8_t pkt_cnt = touch.touch_num;
    if (pkt_cnt > TP_MAX_TRACKED_IDS) pkt_cnt = TP_MAX_TRACKED_IDS;

    for (uint8_t i = 0; i < pkt_cnt; i++) {
      uint8_t tid = touch.rpt[i].id;
      if (tid >= TP_MAX_TRACKED_IDS) {
        tid = i;
      }
      seen_id[tid] = true;

      if (touch.rpt[i].weight > 0) {
        if (!s_id_pts[tid].active ||
            s_id_pts[tid].x != touch.rpt[i].x ||
            s_id_pts[tid].y != touch.rpt[i].y ||
            s_id_pts[tid].weight != touch.rpt[i].weight) {
          changed = true;
        }
        s_id_pts[tid].active = true;
        s_id_pts[tid].x = touch.rpt[i].x;
        s_id_pts[tid].y = touch.rpt[i].y;
        s_id_pts[tid].weight = touch.rpt[i].weight;
        s_id_pts[tid].last_seen_us = now_us;
      } else {
        /* Explicit SPD2010 finger-up packet (weight == 0) */
        if (s_id_pts[tid].active) {
          changed = true;
        }
        s_id_pts[tid].active = false;
        s_id_pts[tid].weight = 0;
      }
    }

    /* Expire any previously active contact missing from this active packet after 50 ms */
    for (uint8_t id = 0; id < TP_MAX_TRACKED_IDS; id++) {
      if (s_id_pts[id].active && !seen_id[id] &&
          (now_us - s_id_pts[id].last_seen_us) > TP_ABSENT_EXPIRE_US) {
        s_id_pts[id].active = false;
        s_id_pts[id].weight = 0;
        changed = true;
      }
    }
    s_int_low_since_us = 0;
  } else {
    /* 90 ms without any active packet -> release all active contacts */
    for (uint8_t id = 0; id < TP_MAX_TRACKED_IDS; id++) {
      if (s_id_pts[id].active && (now_us - s_id_pts[id].last_seen_us) > TP_IDLE_EXPIRE_US) {
        s_id_pts[id].active = false;
        s_id_pts[id].weight = 0;
        changed = true;
      }
    }
  }

  /* Pack ordered snapshot of active contacts (by id ascending) */
  tp_multi_pt_t packed[CONFIG_ESP_LCD_TOUCH_MAX_POINTS];
  uint8_t active_cnt = 0;
  for (uint8_t id = 0; id < TP_MAX_TRACKED_IDS; id++) {
    if (s_id_pts[id].active) {
      if (active_cnt < CONFIG_ESP_LCD_TOUCH_MAX_POINTS) {
        packed[active_cnt].id = id;
        packed[active_cnt].x = s_id_pts[id].x;
        packed[active_cnt].y = s_id_pts[id].y;
        packed[active_cnt].weight = s_id_pts[id].weight;
        active_cnt++;
      }
    }
  }

  bool any_pressed = (active_cnt > 0);
  if (!got_active) {
    /* Watchdog for stuck TP_INT (active LOW on SPD2010) */
    if (!any_pressed && gpio_get_level(EXAMPLE_PIN_NUM_TOUCH_INT) == 0) {
      if (s_int_low_since_us == 0) {
        s_int_low_since_us = now_us;
      } else if ((now_us - s_int_low_since_us) > 1200000) {
        spd2010_recover();
        if (point_num) *point_num = 0;
        return false;
      } else if ((now_us - s_int_low_since_us) > 400000) {
        write_tp_clear_int_cmd();
      }
    } else {
      s_int_low_since_us = 0;
    }
  }

  portENTER_CRITICAL(&s_tp_snap_mux);
  if (changed || active_cnt != s_multi_snap.count) {
    s_multi_snap.seq++;
  }
  s_multi_snap.count = active_cnt;
  s_multi_snap.any_pressed = any_pressed;
  s_multi_snap.timestamp_us = now_us;
  if (active_cnt > 0) {
    memcpy(s_multi_snap.pts, packed, active_cnt * sizeof(tp_multi_pt_t));
  }
  portEXIT_CRITICAL(&s_tp_snap_mux);

  if (any_pressed && max_point_num > 0) {
    if (x) x[0] = packed[0].x;
    if (y) y[0] = packed[0].y;
    if (strength) strength[0] = packed[0].weight ? packed[0].weight : 1;
    if (point_num) *point_num = 1;
    return true;
  }

  if (point_num) *point_num = 0;
  return false;
}

bool Touch_Get_Multi(tp_multi_frame_t *out)
{
  if (!out) {
    return false;
  }
  portENTER_CRITICAL(&s_tp_snap_mux);
  *out = s_multi_snap;
  portEXIT_CRITICAL(&s_tp_snap_mux);
  return out->any_pressed;
}



////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
esp_err_t write_tp_point_mode_cmd()
{
  uint8_t sample_data[4];
  sample_data[0] = 0x50;
  sample_data[1] = 0x00;
  sample_data[2] = 0x00;
  sample_data[3] = 0x00;
  I2C_Write_Touch(SPD2010_ADDR, (((uint16_t)sample_data[0] << 8) | (sample_data[1])), &sample_data[2], 2);
  esp_rom_delay_us(200);
  return ESP_OK;
}

esp_err_t write_tp_start_cmd()
{
  uint8_t sample_data[4];
  sample_data[0] = 0x46;
  sample_data[1] = 0x00;
  sample_data[2] = 0x00;
  sample_data[3] = 0x00;
  I2C_Write_Touch(SPD2010_ADDR, (((uint16_t)sample_data[0] << 8) | (sample_data[1])), &sample_data[2], 2);
  esp_rom_delay_us(200);
  return ESP_OK;
}

esp_err_t write_tp_cpu_start_cmd()
{
  uint8_t sample_data[4];
  sample_data[0] = 0x04;
  sample_data[1] = 0x00;
  sample_data[2] = 0x01;
  sample_data[3] = 0x00;
  I2C_Write_Touch(SPD2010_ADDR, (((uint16_t)sample_data[0] << 8) | (sample_data[1])),&sample_data[2], 2);
  esp_rom_delay_us(200);
  return ESP_OK;
}

esp_err_t write_tp_clear_int_cmd()
{
  uint8_t sample_data[4];
  sample_data[0] = 0x02;
  sample_data[1] = 0x00;
  sample_data[2] = 0x01;
  sample_data[3] = 0x00;
  I2C_Write_Touch(SPD2010_ADDR, (((uint16_t)sample_data[0] << 8) | (sample_data[1])),&sample_data[2], 2);
  esp_rom_delay_us(200);
  return ESP_OK;
}

esp_err_t read_tp_status_length(tp_status_t *tp_status)
{
  uint8_t sample_data[4] = {0};
  esp_err_t err = I2C_Read_Touch(SPD2010_ADDR, 0x2000, sample_data, 4);
  if (err != ESP_OK) {
    memset(tp_status, 0, sizeof(*tp_status));
    return err;
  }
  tp_status->status_low.pt_exist = (sample_data[0] & 0x01);
  tp_status->status_low.gesture = (sample_data[0] & 0x02);
  tp_status->status_low.aux = ((sample_data[0] & 0x08)); //aux, cytang
  tp_status->status_high.tic_busy = ((sample_data[1] & 0x80) >> 7);
  tp_status->status_high.tic_in_bios = ((sample_data[1] & 0x40) >> 6);
  tp_status->status_high.tic_in_cpu = ((sample_data[1] & 0x20) >> 5);
  tp_status->status_high.tint_low = ((sample_data[1] & 0x10) >> 4);
  tp_status->status_high.cpu_run = ((sample_data[1] & 0x08) >> 3);
  tp_status->read_len = (sample_data[3] << 8 | sample_data[2]);
  return ESP_OK;
}

esp_err_t read_tp_hdp(tp_status_t *tp_status, SPD2010_Touch *touch)
{
  uint8_t sample_data[4+(10*6)] = {0}; // 4 Bytes Header + 10 Finger * 6 Bytes
  uint8_t i, offset;
  uint8_t check_id;
  if (tp_status->read_len < 5 || tp_status->read_len > sizeof(sample_data)) {
    touch->touch_num = 0;
    touch->gesture = 0;
    return ESP_ERR_INVALID_SIZE;
  }
  esp_err_t err = I2C_Read_Touch(SPD2010_ADDR, 0x0003, sample_data, tp_status->read_len);
  if (err != ESP_OK) {
    touch->touch_num = 0;
    touch->gesture = 0;
    return err;
  }

  check_id = sample_data[4];
  if ((check_id <= 0x0A) && tp_status->status_low.pt_exist) {
    uint8_t count = (uint8_t)((tp_status->read_len - 4) / 6);
    if (count > 10) {
      count = 10;
    }
    touch->touch_num = count;
    touch->gesture = 0x00;
    for (i = 0; i < touch->touch_num; i++) {
      offset = i * 6;
      uint16_t px = (((sample_data[7 + offset] & 0xF0) << 4) | sample_data[5 + offset]);
      uint16_t py = (((sample_data[7 + offset] & 0x0F) << 8) | sample_data[6 + offset]);
      if (px >= EXAMPLE_LCD_WIDTH) px = EXAMPLE_LCD_WIDTH - 1;
      if (py >= EXAMPLE_LCD_HEIGHT) py = EXAMPLE_LCD_HEIGHT - 1;
      touch->rpt[i].id = sample_data[4 + offset];
      touch->rpt[i].x = px;
      touch->rpt[i].y = py;
      touch->rpt[i].weight = sample_data[8 + offset];
    }
    /* For slide gesture recognize */
    if ((touch->rpt[0].weight != 0) && (touch->down != 1)) {
      touch->down = 1;
      touch->up = 0 ;
      touch->down_x = touch->rpt[0].x;
      touch->down_y = touch->rpt[0].y;
    } else if ((touch->rpt[0].weight == 0) && (touch->down == 1)) {
      touch->up = 1;
      touch->down = 0;
      touch->up_x = touch->rpt[0].x;
      touch->up_y = touch->rpt[0].y;
    }
    /* Dump Log */
    // for (uint8_t finger_num = 0; finger_num < touch->touch_num; finger_num++) {
    //   printf("ID[%d], X[%d], Y[%d], Weight[%d]\n",
    //                 touch->rpt[finger_num].id,
    //                 touch->rpt[finger_num].x,
    //                 touch->rpt[finger_num].y,
    //                 touch->rpt[finger_num].weight);
    // }
  } else if ((check_id == 0xF6) && tp_status->status_low.gesture) {
    touch->touch_num = 0x00;
    touch->up = 0;
    touch->down = 0;
    touch->gesture = sample_data[6] & 0x07;
    printf("gesture : 0x%02x\n", touch->gesture);
  } else {
    touch->touch_num = 0x00;
    touch->gesture = 0x00;
  }
  return ESP_OK;
}

esp_err_t read_tp_hdp_status(tp_hdp_status_t *tp_hdp_status)
{
  uint8_t sample_data[8] = {0};
  sample_data[0] = 0xFC;
  sample_data[1] = 0x02;
  esp_err_t err = I2C_Read_Touch(SPD2010_ADDR, (((uint16_t)sample_data[0] << 8) | (sample_data[1])), sample_data, 8);
  if (err != ESP_OK) {
    return err;
  }
  tp_hdp_status->status = sample_data[5];
  tp_hdp_status->next_packet_len = (sample_data[2] | sample_data[3] << 8);
  return ESP_OK;
}

esp_err_t Read_HDP_REMAIN_DATA(tp_hdp_status_t *tp_hdp_status)
{
  uint8_t sample_data[4 + (10 * 6)] = {0}; /* 64 bytes = SPD2010_MAX_PACKET_SIZE */
  uint16_t len = tp_hdp_status->next_packet_len;
  if (len == 0 || len > sizeof(sample_data)) {
    return ESP_ERR_INVALID_SIZE;
  }
  sample_data[0] = 0x00;
  sample_data[1] = 0x03;
  return I2C_Read_Touch(SPD2010_ADDR, 0x0003, sample_data, len);
}

esp_err_t read_fw_version()
{
  uint8_t sample_data[18];
	uint16_t DVer;
	uint32_t Dummy, PID, ICName_H, ICName_L;
  sample_data[0] = 0x26;
  sample_data[1] = 0x00;
  I2C_Read_Touch(SPD2010_ADDR, (((uint16_t)sample_data[0] << 8) | (sample_data[1])),sample_data, 18);
	Dummy = ((sample_data[0] << 24) | (sample_data[1] << 16) | (sample_data[3] << 8) | (sample_data[0]));
	DVer = ((sample_data[5] << 8) | (sample_data[4]));
	PID = ((sample_data[9] << 24) | (sample_data[8] << 16) | (sample_data[7] << 8) | (sample_data[6]));
	ICName_L = ((sample_data[13] << 24) | (sample_data[12] << 16) | (sample_data[11] << 8) | (sample_data[10]));    // "2010"
	ICName_H = ((sample_data[17] << 24) | (sample_data[16] << 16) | (sample_data[15] << 8) | (sample_data[14]));    // "SPD"
  printf("Dummy[%ld], DVer[%d], PID[%ld], Name[%ld-%ld]\r\n", Dummy, DVer, PID, ICName_H, ICName_L);
  return ESP_OK;
}

esp_err_t tp_read_data(SPD2010_Touch *touch)
{
  tp_status_t tp_status = {0};
  tp_hdp_status_t tp_hdp_status = {0};
  esp_err_t err = read_tp_status_length(&tp_status);
  if (err != ESP_OK) {
    return err;
  }
  if (tp_status.status_high.tic_in_bios) {
    /* Write Clear TINT Command */
    write_tp_clear_int_cmd();
    /* Write CPU Start Command */
    write_tp_cpu_start_cmd();
  } else if (tp_status.status_high.tic_in_cpu) {
    /* Write Touch Change Command */
    write_tp_point_mode_cmd();
    /* Write Touch Start Command */
    write_tp_start_cmd();
    /* Write Clear TINT Command */
    write_tp_clear_int_cmd();
  } else if (tp_status.status_high.cpu_run && tp_status.read_len == 0) {
    write_tp_clear_int_cmd();
  } else if (tp_status.status_low.pt_exist || tp_status.status_low.gesture) {
    /* Read HDP and always clear INT on exit so SPD2010 never latches */
    bool cleared = false;
    read_tp_hdp(&tp_status, touch);
    for (int retry = 0; retry < 8; retry++) {
      if (read_tp_hdp_status(&tp_hdp_status) != ESP_OK) {
        break;
      }
      if (tp_hdp_status.status == 0x82) {
        write_tp_clear_int_cmd();
        cleared = true;
        break;
      } else if (tp_hdp_status.status == 0x00) {
        if (Read_HDP_REMAIN_DATA(&tp_hdp_status) != ESP_OK) {
          break;
        }
      } else {
        break;
      }
    }
    if (!cleared) {
      write_tp_clear_int_cmd();
    }
  } else if (tp_status.status_high.cpu_run && tp_status.status_low.aux) {
    write_tp_clear_int_cmd();
  }

  return ESP_OK;
}

