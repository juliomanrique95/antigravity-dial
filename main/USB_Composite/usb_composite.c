#include "usb_composite.h"
#include "usb_composite_itf.h"
#include "mic_i2s.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "esp_check.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"
#include "tusb.h"
#include "usb_device_uac.h"
#include "wifi_link.h"

static const char *TAG = "usb_composite";

#define NVS_NS_DIAL          "dial_mem"
#define CMD_SET_SLOT         0x01
#define CMD_SET_ACTIVE       0x02
#define CMD_PING             0x03
#define CMD_SET_SECTION      0x04
#define CMD_SET_UI_STATE     0x05
#define CMD_SET_WIFI_SSID    0x06
#define CMD_SET_WIFI_PASS    0x07
#define CMD_SET_WIFI_COMMIT  0x08
#define CMD_SET_HOST_IP      0x09
#define CMD_SELECT_SLOT      0x10
#define CMD_SWITCH_PROJECT   0x11
#define CMD_STOP_AGENT       0x12
#define CMD_KEY_COMBO        0x13
#define CMD_HELLO            0x14
#define CMD_PAIR_REQUEST     0x15

typedef enum {
    TX_MSG_KEY_COMBO = 0,
    TX_MSG_VENDOR_SELECT,
    TX_MSG_VENDOR_SWITCH_PROJ,
    TX_MSG_VENDOR_STOP_AGENT,
    TX_MSG_VENDOR_PAIR_REQ,
    TX_MSG_VENDOR_TTS,
} tx_msg_type_t;

typedef struct {
    tx_msg_type_t type;
    uint8_t modifier;
    uint8_t keycode;
    uint16_t pre_delay_ms;
    uint8_t slot;
    uint8_t mode;
} hid_tx_msg_t;

typedef struct {
    char name[DIAL_NAME_MAX];
    uint8_t flags;
} dial_slot_t;

static volatile bool s_usb_mounted = false;
static volatile bool s_host_muted = false;
static volatile bool s_user_muted = false;
static volatile bool s_pending_reboot_dfu = false;
static volatile bool s_pending_wifi_save = false;
static volatile bool s_pending_host_ip_save = false;
static char s_prov_ssid[33] = {0};
static char s_prov_pass[65] = {0};
static char s_prov_host[32] = {0};
static char s_prov_host_only[32] = {0};
static QueueHandle_t s_hid_queue = NULL;

/* Dial slot memory protected by spinlock */
static portMUX_TYPE s_dial_mux = portMUX_INITIALIZER_UNLOCKED;
static dial_slot_t s_slots[DIAL_MAX_SLOTS];
static char s_section_name[DIAL_NAME_MAX] = "";
static uint8_t s_slot_count = 6;
static uint8_t s_active_slot = 0;
static volatile uint32_t s_sync_seq = 1;
static volatile int64_t s_last_sync_us = 0;
static volatile bool s_nvs_dirty = false;
static volatile bool s_agent_working = false;
static volatile bool s_has_draft_text = false;
static volatile uint8_t s_tts_state = TTS_STATE_IDLE;
static volatile uint8_t s_tts_output_mode = TTS_OUT_PC;
static volatile uint8_t s_tts_voice_idx = 0;
static int64_t s_nvs_last_save_us = 0;

/* Trackpad coalesced transport & feedback state (protected by s_tp_mux) */
#define TP_GESTURE_RING_SIZE 8

typedef struct {
    uint8_t gesture_id;
    uint8_t arg0;
    uint8_t arg1;
} tp_gesture_item_t;

static portMUX_TYPE s_tp_mux = portMUX_INITIALIZER_UNLOCKED;
static volatile bool s_tp_active = false;
static bool s_tp_mode_dirty = false;
static uint8_t s_tp_mode_active = 0;
static uint8_t s_tp_mode_submode = 0;
static uint8_t s_tp_mode_flags = 0;

static bool s_tp_frame_dirty = false;
static int32_t s_tp_acc_dx = 0;
static int32_t s_tp_acc_dy = 0;
static int32_t s_tp_acc_sx = 0;
static int32_t s_tp_acc_sy = 0;
static int32_t s_tp_acc_pinch = 0;
static uint8_t s_tp_sticky_flags = 0;
static uint8_t s_tp_live_flags = 0;
static uint8_t s_tp_n_fingers = 0;
static uint16_t s_tp_x0 = 0;
static uint16_t s_tp_y0 = 0;
static uint8_t s_tp_speed_u8 = 0;
static uint8_t s_tp_angle_q8 = 0;
static uint8_t s_tp_tx_seq = 0;
static uint8_t s_tp_gest_seq = 0;

static tp_gesture_item_t s_tp_gest_ring[TP_GESTURE_RING_SIZE];
static uint8_t s_tp_gest_head = 0;
static uint8_t s_tp_gest_tail = 0;
static uint8_t s_tp_gest_count = 0;

static tp_feedback_t s_tp_feedback = {0};
static uint32_t s_tp_fb_seq = 0;

static int16_t clamp_i16(int32_t v)
{
    if (v > 32767) return 32767;
    if (v < -32767) return -32767;
    return (int16_t)v;
}

static int8_t clamp_i8(int32_t v)
{
    if (v > 127) return 127;
    if (v < -127) return -127;
    return (int8_t)v;
}

static bool tp_has_pending_locked(void)
{
    return s_tp_mode_dirty || (s_tp_gest_count > 0) || s_tp_frame_dirty;
}

static bool tp_build_next_packet(uint8_t *pkt, size_t *out_len)
{
    bool built = false;
    size_t len = 0;
    memset(pkt, 0, CFG_TUD_HID_EP_BUFSIZE);

    portENTER_CRITICAL(&s_tp_mux);
    if (s_tp_mode_dirty) {
        pkt[0] = CMD_TP_MODE;
        pkt[1] = s_tp_mode_active;
        pkt[2] = s_tp_mode_submode;
        pkt[3] = s_tp_mode_flags;
        s_tp_mode_dirty = false;
        len = 4;
        built = true;
    } else if (s_tp_gest_count > 0) {
        tp_gesture_item_t item = s_tp_gest_ring[s_tp_gest_head];
        s_tp_gest_head = (uint8_t)((s_tp_gest_head + 1) % TP_GESTURE_RING_SIZE);
        s_tp_gest_count--;
        pkt[0] = CMD_TP_GESTURE;
        pkt[1] = ++s_tp_gest_seq;
        pkt[2] = item.gesture_id;
        pkt[3] = item.arg0;
        pkt[4] = item.arg1;
        len = 5;
        built = true;
    } else if (s_tp_frame_dirty) {
        int16_t dx = clamp_i16(s_tp_acc_dx);
        int16_t dy = clamp_i16(s_tp_acc_dy);
        int8_t sx = clamp_i8(s_tp_acc_sx);
        int8_t sy = clamp_i8(s_tp_acc_sy);
        int16_t pinch = clamp_i16(s_tp_acc_pinch);
        uint8_t flags = (uint8_t)(s_tp_live_flags | s_tp_sticky_flags);

        pkt[0] = CMD_TP_FRAME;
        pkt[1] = ++s_tp_tx_seq;
        pkt[2] = flags;
        pkt[3] = s_tp_n_fingers;
        pkt[4] = (uint8_t)(dx & 0xFF);
        pkt[5] = (uint8_t)(((uint16_t)dx >> 8) & 0xFF);
        pkt[6] = (uint8_t)(dy & 0xFF);
        pkt[7] = (uint8_t)(((uint16_t)dy >> 8) & 0xFF);
        pkt[8] = (uint8_t)sx;
        pkt[9] = (uint8_t)sy;
        pkt[10] = (uint8_t)(pinch & 0xFF);
        pkt[11] = (uint8_t)(((uint16_t)pinch >> 8) & 0xFF);
        pkt[12] = (uint8_t)(s_tp_x0 & 0xFF);
        pkt[13] = (uint8_t)((s_tp_x0 >> 8) & 0xFF);
        pkt[14] = (uint8_t)(s_tp_y0 & 0xFF);
        pkt[15] = (uint8_t)((s_tp_y0 >> 8) & 0xFF);
        pkt[16] = s_tp_speed_u8;
        pkt[17] = s_tp_angle_q8;

        s_tp_acc_dx = 0;
        s_tp_acc_dy = 0;
        s_tp_acc_sx = 0;
        s_tp_acc_sy = 0;
        s_tp_acc_pinch = 0;
        s_tp_sticky_flags = 0;
        s_tp_frame_dirty = false;
        len = 18;
        built = true;
    }
    portEXIT_CRITICAL(&s_tp_mux);

    if (out_len) {
        *out_len = len;
    }
    return built;
}

static void sanitize_ascii(const char *src, size_t max_in, char *dst, size_t dst_sz)
{
    if (!dst || dst_sz == 0) {
        return;
    }
    size_t j = 0;
    for (size_t i = 0; i < max_in && j + 1 < dst_sz; i++) {
        uint8_t c = (uint8_t)src[i];
        if (c == 0) {
            break;
        }
        if (c >= 0x20 && c <= 0x7E) {
            dst[j++] = (char)c;
        }
    }
    while (j > 0 && dst[j - 1] == ' ') {
        j--;
    }
    dst[j] = '\0';
}

static void dial_nvs_load(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS_DIAL, NVS_READONLY, &h) != ESP_OK) {
        return;
    }

    uint8_t cnt = 6;
    uint8_t act = 0;
    if (nvs_get_u8(h, "count", &cnt) == ESP_OK && cnt >= 1 && cnt <= DIAL_MAX_SLOTS) {
        s_slot_count = cnt;
    }
    if (nvs_get_u8(h, "active", &act) == ESP_OK && act < s_slot_count) {
        s_active_slot = act;
    }

    char key[8];
    for (uint8_t i = 0; i < DIAL_MAX_SLOTS; i++) {
        snprintf(key, sizeof(key), "s%u", i);
        size_t len = DIAL_NAME_MAX;
        char buf[DIAL_NAME_MAX] = {0};
        if (nvs_get_str(h, key, buf, &len) == ESP_OK) {
            sanitize_ascii(buf, DIAL_NAME_MAX - 1, s_slots[i].name, DIAL_NAME_MAX);
        }
    }

    nvs_close(h);
    ESP_LOGI(TAG, "Loaded dial memory from NVS: count=%u active=%u", s_slot_count, s_active_slot);
}

static void dial_nvs_save_if_dirty(bool force)
{
    if (!s_nvs_dirty) {
        return;
    }
    int64_t now = esp_timer_get_time();
    if (!force && (now - s_nvs_last_save_us) < 1500000) {
        return; /* Debounce NVS writes to 1.5s */
    }

    dial_slot_t snap[DIAL_MAX_SLOTS];
    uint8_t cnt;
    uint8_t act;

    portENTER_CRITICAL(&s_dial_mux);
    memcpy(snap, s_slots, sizeof(snap));
    cnt = s_slot_count;
    act = s_active_slot;
    s_nvs_dirty = false;
    portEXIT_CRITICAL(&s_dial_mux);

    nvs_handle_t h;
    if (nvs_open(NVS_NS_DIAL, NVS_READWRITE, &h) != ESP_OK) {
        return;
    }
    nvs_set_u8(h, "count", cnt);
    nvs_set_u8(h, "active", act);
    char key[8];
    for (uint8_t i = 0; i < DIAL_MAX_SLOTS; i++) {
        snprintf(key, sizeof(key), "s%u", i);
        nvs_set_str(h, key, snap[i].name);
    }
    nvs_commit(h);
    nvs_close(h);
    s_nvs_last_save_us = now;
}

void usb_composite_notify_mount(bool mounted)
{
    s_usb_mounted = mounted;
    if (!mounted) {
        s_host_muted = false;
    }
    ESP_LOGI(TAG, "USB %s", mounted ? "mounted" : "unmounted/suspended");
}

void usb_composite_on_vendor_rx(const uint8_t *data, uint16_t len)
{
    if (!data || len < 1) {
        return;
    }

    uint8_t cmd = data[0];
    s_last_sync_us = esp_timer_get_time();

    if (cmd == CMD_SET_SLOT && len >= 6) {
        uint8_t slot = data[1];
        uint8_t total = data[2];
        uint8_t active = data[3];
        uint8_t flags = data[4];
        if (slot >= DIAL_MAX_SLOTS) {
            return;
        }
        char clean[DIAL_NAME_MAX] = {0};
        sanitize_ascii((const char *)&data[5], len - 5, clean, sizeof(clean));

        portENTER_CRITICAL(&s_dial_mux);
        if (total >= 1 && total <= DIAL_MAX_SLOTS) {
            s_slot_count = total;
        }
        if (active < s_slot_count) {
            s_active_slot = active;
        }
        strncpy(s_slots[slot].name, clean, DIAL_NAME_MAX - 1);
        s_slots[slot].name[DIAL_NAME_MAX - 1] = '\0';
        s_slots[slot].flags = flags;
        s_sync_seq++;
        s_nvs_dirty = true;
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_SET_ACTIVE && len >= 2) {
        uint8_t active = data[1];
        uint8_t total = (len >= 3) ? data[2] : 0;

        portENTER_CRITICAL(&s_dial_mux);
        if (total >= 1 && total <= DIAL_MAX_SLOTS) {
            s_slot_count = total;
        }
        if (active < s_slot_count) {
            s_active_slot = active;
        }
        s_sync_seq++;
        s_nvs_dirty = true;
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_SET_SECTION && len >= 2) {
        char clean[DIAL_NAME_MAX] = {0};
        sanitize_ascii((const char *)&data[1], len - 1, clean, sizeof(clean));
        portENTER_CRITICAL(&s_dial_mux);
        strncpy(s_section_name, clean, DIAL_NAME_MAX - 1);
        s_section_name[DIAL_NAME_MAX - 1] = '\0';
        s_sync_seq++;
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_SET_UI_STATE && len >= 2) {
        uint8_t flags = data[1];
        s_agent_working = (flags & 0x01) != 0;
        s_has_draft_text = (flags & 0x02) != 0;
    } else if (cmd == CMD_TP_FEEDBACK && len >= 6) {
        char clean[DIAL_NAME_MAX] = {0};
        if (len > 6) {
            sanitize_ascii((const char *)&data[6], len - 6, clean, sizeof(clean));
        }
        portENTER_CRITICAL(&s_tp_mux);
        s_tp_feedback.cursor_mode = data[1];
        s_tp_feedback.flags = data[2];
        s_tp_feedback.angle_deg_u8 = data[3];
        s_tp_feedback.target_type = data[4];
        s_tp_feedback.pulse_seq = data[5];
        strncpy(s_tp_feedback.label, clean, DIAL_NAME_MAX - 1);
        s_tp_feedback.label[DIAL_NAME_MAX - 1] = '\0';
        s_tp_fb_seq++;
        portEXIT_CRITICAL(&s_tp_mux);
    } else if (cmd == CMD_TTS_STATE && len >= 4) {
        s_tts_state = data[1];
        s_tts_output_mode = data[2];
        s_tts_voice_idx = data[3];
    } else if (cmd == CMD_SET_WIFI_SSID && len >= 1) {
        size_t n = (len > 1) ? (size_t)(len - 1) : 0;
        if (n >= sizeof(s_prov_ssid)) n = sizeof(s_prov_ssid) - 1;
        portENTER_CRITICAL(&s_dial_mux);
        if (n > 0) memcpy(s_prov_ssid, &data[1], n);
        s_prov_ssid[n] = '\0';
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_SET_WIFI_PASS && len >= 1) {
        size_t n = (len > 1) ? (size_t)(len - 1) : 0;
        if (n >= sizeof(s_prov_pass)) n = sizeof(s_prov_pass) - 1;
        portENTER_CRITICAL(&s_dial_mux);
        if (n > 0) memcpy(s_prov_pass, &data[1], n);
        s_prov_pass[n] = '\0';
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_SET_WIFI_COMMIT && len >= 1) {
        size_t n = (len > 1) ? (size_t)(len - 1) : 0;
        if (n >= sizeof(s_prov_host)) n = sizeof(s_prov_host) - 1;
        portENTER_CRITICAL(&s_dial_mux);
        if (n > 0) memcpy(s_prov_host, &data[1], n);
        s_prov_host[n] = '\0';
        s_pending_wifi_save = true;
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_SET_HOST_IP && len >= 2) {
        size_t n = (size_t)(len - 1);
        if (n >= sizeof(s_prov_host_only)) n = sizeof(s_prov_host_only) - 1;
        portENTER_CRITICAL(&s_dial_mux);
        memcpy(s_prov_host_only, &data[1], n);
        s_prov_host_only[n] = '\0';
        s_pending_host_ip_save = true;
        portEXIT_CRITICAL(&s_dial_mux);
    } else if (cmd == CMD_PING) {
        /* Heartbeat already refreshed s_last_sync_us */
    } else if (cmd == 0xFE && len >= 4 && data[1] == 0xB0 && data[2] == 0x07 && data[3] == 0x53) {
        s_pending_reboot_dfu = true;
    }
}

static esp_err_t uac_mic_input_cb(uint8_t *buf, size_t len, size_t *bytes_read, void *cb_ctx)
{
    (void)cb_ctx;
    if (!buf || !bytes_read || len < sizeof(int16_t)) {
        return ESP_ERR_INVALID_ARG;
    }

    if (!usb_composite_is_mounted()) {
        memset(buf, 0, len);
        *bytes_read = len;
        return ESP_OK;
    }

    size_t samples_req = len / sizeof(int16_t);
    size_t samples_out = 0;
    bool muted = s_host_muted || s_user_muted;

    esp_err_t ret = mic_i2s_read_pcm16((int16_t *)buf, samples_req, &samples_out, muted);
    if (ret != ESP_OK) {
        *bytes_read = 0;
        return ret;
    }

    *bytes_read = samples_out * sizeof(int16_t);
    return ESP_OK;
}

static void uac_set_mute_cb(uint32_t mute, void *cb_ctx)
{
    (void)cb_ctx;
    s_host_muted = (mute != 0);
    ESP_LOGI(TAG, "Host set mic mute: %" PRIu32, mute);
}

static void hid_sender_task(void *arg)
{
    (void)arg;
    hid_tx_msg_t msg;

    while (1) {
        bool fast_poll = false;
        portENTER_CRITICAL(&s_tp_mux);
        fast_poll = s_tp_active || tp_has_pending_locked();
        portEXIT_CRITICAL(&s_tp_mux);

        BaseType_t got = xQueueReceive(s_hid_queue, &msg,
                                       pdMS_TO_TICKS(fast_poll ? 10 : 500));
        if (s_pending_reboot_dfu) {
            s_pending_reboot_dfu = false;
            usb_composite_reboot_to_bootloader();
        }
        if (s_pending_wifi_save) {
            char ssid[33], pass[65], host[32];
            portENTER_CRITICAL(&s_dial_mux);
            memcpy(ssid, s_prov_ssid, sizeof(ssid));
            memcpy(pass, s_prov_pass, sizeof(pass));
            memcpy(host, s_prov_host, sizeof(host));
            s_pending_wifi_save = false;
            portEXIT_CRITICAL(&s_dial_mux);
            wifi_link_save_credentials(ssid, pass, host);
        }
        if (s_pending_host_ip_save) {
            char host[32];
            portENTER_CRITICAL(&s_dial_mux);
            memcpy(host, s_prov_host_only, sizeof(host));
            s_pending_host_ip_save = false;
            portEXIT_CRITICAL(&s_dial_mux);
            wifi_link_update_host_ip(host);
        }

        if (got == pdTRUE) {
            if (msg.pre_delay_ms > 0) {
                vTaskDelay(pdMS_TO_TICKS(msg.pre_delay_ms));
            }

            bool use_usb = usb_composite_is_mounted();
            if (!use_usb && !wifi_link_is_pc_online()) {
                ESP_LOGW(TAG, "HID drop: neither USB nor Wi-Fi PC link online");
                continue;
            }

            if (msg.type == TX_MSG_VENDOR_SELECT ||
                msg.type == TX_MSG_VENDOR_SWITCH_PROJ ||
                msg.type == TX_MSG_VENDOR_STOP_AGENT ||
                msg.type == TX_MSG_VENDOR_PAIR_REQ ||
                msg.type == TX_MSG_VENDOR_TTS) {
                uint8_t pkt[CFG_TUD_HID_EP_BUFSIZE] = {0};
                size_t pkt_len = 1;
                if (msg.type == TX_MSG_VENDOR_SELECT) {
                    pkt[0] = CMD_SELECT_SLOT;
                    pkt[1] = msg.slot;
                    pkt[2] = msg.mode;
                    pkt_len = 3;
                } else if (msg.type == TX_MSG_VENDOR_SWITCH_PROJ) {
                    pkt[0] = CMD_SWITCH_PROJECT;
                    pkt[1] = msg.slot; /* direction: 0=prev, 1=next */
                    pkt_len = 2;
                } else if (msg.type == TX_MSG_VENDOR_PAIR_REQ) {
                    pkt[0] = CMD_PAIR_REQUEST;
                    pkt_len = 1;
                } else if (msg.type == TX_MSG_VENDOR_TTS) {
                    pkt[0] = msg.slot; /* CMD_TTS_* opcode */
                    pkt[1] = msg.mode; /* optional arg */
                    pkt_len = 2;
                } else {
                    pkt[0] = CMD_STOP_AGENT;
                    pkt_len = 1;
                }

                if (use_usb) {
                    int wait_ms = 0;
                    while (!tud_hid_n_ready(1) && wait_ms < 200) {
                        vTaskDelay(pdMS_TO_TICKS(10));
                        wait_ms += 10;
                    }
                    if (tud_hid_n_ready(1)) {
                        tud_hid_n_report(1, 0, pkt, sizeof(pkt));
                    }
                } else {
                    wifi_link_send_ctrl(pkt, pkt_len);
                }
                dial_nvs_save_if_dirty(false);
                continue;
            }

            /* TX_MSG_KEY_COMBO -> USB HID Keyboard or Wi-Fi UDP */
            if (!use_usb) {
                wifi_link_send_key_combo(msg.modifier, msg.keycode, 0);
                continue;
            }

            int wait_ms = 0;
            while (!tud_hid_n_ready(0) && wait_ms < 200) {
                vTaskDelay(pdMS_TO_TICKS(10));
                wait_ms += 10;
            }
            if (!tud_hid_n_ready(0)) {
                ESP_LOGW(TAG, "HID kbd busy timeout (key-down)");
                continue;
            }

            uint8_t keycodes[6] = { msg.keycode, 0, 0, 0, 0, 0 };
            tud_hid_n_keyboard_report(0, 0, msg.modifier, keycodes);
            vTaskDelay(pdMS_TO_TICKS(30));

            wait_ms = 0;
            while (!tud_hid_n_ready(0) && wait_ms < 200) {
                vTaskDelay(pdMS_TO_TICKS(10));
                wait_ms += 10;
            }
            if (tud_hid_n_ready(0)) {
                tud_hid_n_keyboard_report(0, 0, 0, NULL);
            } else {
                ESP_LOGW(TAG, "HID kbd busy timeout (key-up)");
            }
            vTaskDelay(pdMS_TO_TICKS(20));
        }

        /* Flush at most one pending trackpad/Air Mouse packet per loop (USB HID or Wi-Fi UDP) */
        bool usb_tp_ready = usb_composite_is_mounted() && tud_hid_n_ready(1);
        if (usb_tp_ready || wifi_link_is_pc_online()) {
            uint8_t tp_pkt[CFG_TUD_HID_EP_BUFSIZE];
            size_t tp_len = 0;
            if (tp_build_next_packet(tp_pkt, &tp_len)) {
                if (usb_tp_ready) {
                    tud_hid_n_report(1, 0, tp_pkt, sizeof(tp_pkt));
                } else {
                    wifi_link_send_ctrl(tp_pkt, tp_len);
                }
            }
        }

        dial_nvs_save_if_dirty(false);
    }
}

esp_err_t usb_composite_init(void)
{
    dial_nvs_load();
    ESP_RETURN_ON_ERROR(mic_i2s_init(), TAG, "mic_i2s_init failed");

    s_hid_queue = xQueueCreate(24, sizeof(hid_tx_msg_t));
    ESP_RETURN_ON_FALSE(s_hid_queue != NULL, ESP_ERR_NO_MEM, TAG, "HID queue alloc failed");

    uac_device_config_t uac_cfg = {
        .skip_tinyusb_init = false,
        .output_cb = NULL,
        .input_cb = uac_mic_input_cb,
        .set_mute_cb = uac_set_mute_cb,
        .set_volume_cb = NULL,
        .cb_ctx = NULL,
        .spk_itf_num = -1,
        .mic_itf_num = ITF_NUM_AUDIO_STREAMING_MIC,
    };

    ESP_RETURN_ON_ERROR(uac_device_init(&uac_cfg), TAG, "uac_device_init failed");

    BaseType_t ok = xTaskCreatePinnedToCore(
        hid_sender_task,
        "hid_sender",
        4608,
        NULL,
        5,
        NULL,
        1
    );
    ESP_RETURN_ON_FALSE(ok == pdPASS, ESP_FAIL, TAG, "hid_sender task create failed");

    ESP_LOGI(TAG, "USB Composite (UAC 16kHz mic + HID kbd + HID vendor sync) started");
    return ESP_OK;
}

bool usb_composite_send_combo(uint8_t modifier, uint8_t keycode)
{
    return usb_composite_send_combo_delayed(modifier, keycode, 0);
}

bool usb_composite_send_combo_delayed(uint8_t modifier, uint8_t keycode, uint16_t pre_delay_ms)
{
    if (!s_hid_queue) {
        return false;
    }
    hid_tx_msg_t msg = {
        .type = TX_MSG_KEY_COMBO,
        .modifier = modifier,
        .keycode = keycode,
        .pre_delay_ms = pre_delay_ms,
    };
    return xQueueSend(s_hid_queue, &msg, 0) == pdTRUE;
}

bool usb_composite_send_select_slot(uint8_t slot, uint8_t mode)
{
    if (!s_hid_queue) {
        return false;
    }
    hid_tx_msg_t msg = {
        .type = TX_MSG_VENDOR_SELECT,
        .slot = slot,
        .mode = mode,
    };
    return xQueueSend(s_hid_queue, &msg, 0) == pdTRUE;
}

bool usb_composite_send_switch_project(uint8_t dir)
{
    if (!s_hid_queue) {
        return false;
    }
    hid_tx_msg_t msg = {
        .type = TX_MSG_VENDOR_SWITCH_PROJ,
        .slot = dir ? 1 : 0,
    };
    return xQueueSend(s_hid_queue, &msg, 0) == pdTRUE;
}

bool usb_composite_send_stop_agent(void)
{
    if (!s_hid_queue) {
        return false;
    }
    hid_tx_msg_t msg = {
        .type = TX_MSG_VENDOR_STOP_AGENT,
    };
    return xQueueSend(s_hid_queue, &msg, 0) == pdTRUE;
}

bool usb_composite_send_pair_request(void)
{
    if (!s_hid_queue) {
        return false;
    }
    hid_tx_msg_t msg = {
        .type = TX_MSG_VENDOR_PAIR_REQ,
    };
    return xQueueSend(s_hid_queue, &msg, 0) == pdTRUE;
}

bool usb_composite_send_tts_cmd(uint8_t cmd, uint8_t arg)
{
    if (!s_hid_queue) {
        return false;
    }
    hid_tx_msg_t msg = {
        .type = TX_MSG_VENDOR_TTS,
        .slot = cmd,
        .mode = arg,
    };
    return xQueueSend(s_hid_queue, &msg, 0) == pdTRUE;
}

uint8_t usb_composite_get_tts_state(void)
{
    return s_tts_state;
}

uint8_t usb_composite_get_tts_output_mode(void)
{
    return s_tts_output_mode;
}

uint8_t usb_composite_get_tts_voice_idx(void)
{
    return s_tts_voice_idx;
}

void usb_composite_tp_set_mode(bool active, uint8_t submode, uint8_t flags)
{
    portENTER_CRITICAL(&s_tp_mux);
    s_tp_active = active;
    s_tp_mode_active = active ? 1 : 0;
    s_tp_mode_submode = submode;
    s_tp_mode_flags = flags;
    s_tp_mode_dirty = true;
    if (!active) {
        s_tp_frame_dirty = false;
        s_tp_acc_dx = 0;
        s_tp_acc_dy = 0;
        s_tp_acc_sx = 0;
        s_tp_acc_sy = 0;
        s_tp_acc_pinch = 0;
        s_tp_sticky_flags = 0;
        s_tp_live_flags = 0;
    }
    portEXIT_CRITICAL(&s_tp_mux);
}

void usb_composite_tp_push_frame(uint8_t flags, uint8_t n_fingers,
                                 int16_t dx, int16_t dy,
                                 int8_t sx, int8_t sy, int16_t pinch,
                                 uint16_t x0, uint16_t y0,
                                 uint8_t speed_u8, uint8_t angle_q8)
{
    portENTER_CRITICAL(&s_tp_mux);
    s_tp_acc_dx += dx;
    s_tp_acc_dy += dy;
    s_tp_acc_sx += sx;
    s_tp_acc_sy += sy;
    s_tp_acc_pinch += pinch;
    s_tp_sticky_flags |= (uint8_t)(flags & (TP_FLAG_FIRST_FRAME | TP_FLAG_LAST_FRAME));
    s_tp_live_flags = (uint8_t)(flags & ~(TP_FLAG_FIRST_FRAME | TP_FLAG_LAST_FRAME));
    s_tp_n_fingers = n_fingers;
    s_tp_x0 = x0;
    s_tp_y0 = y0;
    s_tp_speed_u8 = speed_u8;
    s_tp_angle_q8 = angle_q8;
    s_tp_frame_dirty = true;
    portEXIT_CRITICAL(&s_tp_mux);
}

void usb_composite_tp_push_gesture(uint8_t gesture_id, uint8_t arg0, uint8_t arg1)
{
    portENTER_CRITICAL(&s_tp_mux);
    if (s_tp_gest_count < TP_GESTURE_RING_SIZE) {
        s_tp_gest_ring[s_tp_gest_tail].gesture_id = gesture_id;
        s_tp_gest_ring[s_tp_gest_tail].arg0 = arg0;
        s_tp_gest_ring[s_tp_gest_tail].arg1 = arg1;
        s_tp_gest_tail = (uint8_t)((s_tp_gest_tail + 1) % TP_GESTURE_RING_SIZE);
        s_tp_gest_count++;
    }
    portEXIT_CRITICAL(&s_tp_mux);
}

bool usb_composite_tp_get_feedback(tp_feedback_t *out, uint32_t *last_seq)
{
    if (!out) {
        return false;
    }
    bool updated = false;
    portENTER_CRITICAL(&s_tp_mux);
    if (!last_seq || *last_seq != s_tp_fb_seq) {
        *out = s_tp_feedback;
        if (last_seq) {
            *last_seq = s_tp_fb_seq;
        }
        updated = true;
    }
    portEXIT_CRITICAL(&s_tp_mux);
    return updated;
}

bool usb_composite_is_mounted(void)
{
    return s_usb_mounted && tud_mounted() && !tud_suspended();
}

bool usb_composite_is_bridge_online(void)
{
    bool usb_online = (s_last_sync_us != 0) && ((esp_timer_get_time() - s_last_sync_us) < 12000000);
    return usb_online || wifi_link_is_pc_online();
}

bool usb_composite_is_mic_muted(void)
{
    return s_host_muted || s_user_muted;
}

void usb_composite_set_mic_muted(bool muted)
{
    s_user_muted = muted;
}

uint32_t usb_composite_get_sync_seq(void)
{
    return s_sync_seq;
}

uint8_t usb_composite_get_slot_count(void)
{
    portENTER_CRITICAL(&s_dial_mux);
    uint8_t cnt = s_slot_count;
    portEXIT_CRITICAL(&s_dial_mux);
    if (cnt < 1) cnt = 1;
    if (cnt > DIAL_MAX_SLOTS) cnt = DIAL_MAX_SLOTS;
    return cnt;
}

uint8_t usb_composite_get_active_slot(void)
{
    portENTER_CRITICAL(&s_dial_mux);
    uint8_t act = s_active_slot;
    uint8_t cnt = s_slot_count;
    portEXIT_CRITICAL(&s_dial_mux);
    return (act < cnt) ? act : 0;
}

void usb_composite_set_local_slot(uint8_t slot)
{
    portENTER_CRITICAL(&s_dial_mux);
    if (slot < s_slot_count) {
        s_active_slot = slot;
        s_nvs_dirty = true;
    }
    portEXIT_CRITICAL(&s_dial_mux);
}

void usb_composite_get_slot_name(uint8_t slot, char *out, size_t out_sz)
{
    if (!out || out_sz == 0) {
        return;
    }
    out[0] = '\0';
    if (slot < DIAL_MAX_SLOTS) {
        portENTER_CRITICAL(&s_dial_mux);
        strncpy(out, s_slots[slot].name, out_sz - 1);
        out[out_sz - 1] = '\0';
        portEXIT_CRITICAL(&s_dial_mux);
    }
    if (out[0] == '\0') {
        snprintf(out, out_sz, "CHAT %u", (unsigned)(slot + 1));
    }
}

void usb_composite_get_section_name(char *out, size_t out_sz)
{
    if (!out || out_sz == 0) {
        return;
    }
    out[0] = '\0';
    portENTER_CRITICAL(&s_dial_mux);
    strncpy(out, s_section_name, out_sz - 1);
    out[out_sz - 1] = '\0';
    portEXIT_CRITICAL(&s_dial_mux);
    if (out[0] == '\0') {
        strncpy(out, "PROYECTO", out_sz - 1);
        out[out_sz - 1] = '\0';
    }
}

bool usb_composite_is_agent_working(void)
{
    return s_agent_working;
}

bool usb_composite_has_draft_text(void)
{
    return s_has_draft_text;
}

void usb_composite_reboot_to_bootloader(void)
{
    ESP_LOGW(TAG, "Rebooting into ROM USB Download Mode...");
    dial_nvs_save_if_dirty(true);
    REG_SET_BIT(RTC_CNTL_OPTION1_REG, RTC_CNTL_FORCE_DOWNLOAD_BOOT);
    vTaskDelay(pdMS_TO_TICKS(100));
    esp_restart();
}
