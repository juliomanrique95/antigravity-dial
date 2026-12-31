#include "qmi8658_imu.h"

#include <math.h>
#include <string.h>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs.h"

#include "I2C_Driver.h"
#include "usb_composite.h"

static const char *TAG = "qmi8658";

#define NVS_NS_AIR              "air_cfg"

#define QMI8658_ADDR_HIGH       0x6B
#define QMI8658_ADDR_LOW        0x6A

#define QMI8658_REG_WHO_AM_I    0x00
#define QMI8658_REG_REVISION    0x01
#define QMI8658_REG_CTRL1       0x02
#define QMI8658_REG_CTRL2       0x03
#define QMI8658_REG_CTRL3       0x04
#define QMI8658_REG_CTRL5       0x06
#define QMI8658_REG_CTRL7       0x08
#define QMI8658_REG_AX_L        0x35

#define QMI8658_WHO_AM_I_VAL    0x05
#define QMI8658_ACC_SENS_4G     8192.0f
#define QMI8658_GYRO_SENS_512   64.0f

#define DEG_TO_RAD              0.017453292519943295f
#define TWO_PI                  6.283185307179586476f

/* Fixed-cadence 100 Hz IMU task (10 ms = 1 tick at CONFIG_FREERTOS_HZ=100) */
#define AIR_TASK_PERIOD_MS      10
#define AIR_TASK_STACK          4096
#define AIR_TASK_PRIO           4

/* Mahony 6-axis quaternion fusion parameters */
#define MAHONY_KP               1.25f
#define MAHONY_KI               0.025f
#define ACC_TRUST_FULL_DEV_G    0.12f   /* full accel trust within 1g +/- 0.12g */
#define ACC_TRUST_ZERO_DEV_G    0.35f   /* reject accel completely during fast flicks */

/* Adaptive One-Euro filter parameters (steady slow aim, crisp fast turns) */
#define ONE_EURO_MIN_CUTOFF_HZ  1.8f
#define ONE_EURO_BETA           0.045f
#define ONE_EURO_D_CUTOFF_HZ    1.0f

/* Stationary gyro zero-bias auto-calibration */
#define AIR_STILL_DPS           3.2f
#define AIR_STILL_MIN_US        250000
#define AIR_BIAS_ALPHA          0.035f

/* 2D radial deadzone + smooth ballistic curve */
#define AIR_RADIAL_DZ_DPS       0.85f
#define AIR_RADIAL_KNEE_DPS     3.20f
#define AIR_BASE_GAIN_MIN       1.35f   /* px/deg at sens=1.0x (precision aim) */
#define AIR_BASE_GAIN_MAX       3.25f   /* px/deg at sens=1.0x (fast sweep) */
#define AIR_BALLISTIC_REF_DPS   110.0f
#define AIR_MAX_STEP_PX         96.0f

#define TP_SCREEN_CENTER        206

typedef struct {
    bool init;
    float x_prev;
    float dx_prev;
} one_euro_t;

static portMUX_TYPE s_imu_mux = portMUX_INITIALIZER_UNLOCKED;
static bool s_ready = false;
static uint8_t s_addr = QMI8658_ADDR_HIGH;
static TaskHandle_t s_air_task = NULL;

/* Air Mouse task control flags */
static volatile bool s_air_active = false;
static volatile bool s_air_paused = false;
static volatile bool s_air_dragging = false;
static volatile bool s_reset_req = true;
static volatile bool s_zero_req = false;

/* Configurable axis mapping & sensitivity (persisted in NVS; defaults preserved!) */
static air_mouse_cfg_t s_cfg = {
    .h_src = AIR_SRC_YAW_G,
    .h_inv = false,
    .v_src = AIR_SRC_PITCH_Y,
    .v_inv = false,
    .sens_x10 = AIR_SENS_X10_DEF,
};

/* Mahony 6-axis quaternion (body -> world earth frame) */
static bool s_quat_init = false;
static float s_q0 = 1.0f, s_q1 = 0.0f, s_q2 = 0.0f, s_q3 = 0.0f;
static float s_err_ix = 0.0f, s_err_iy = 0.0f, s_err_iz = 0.0f;

/* Gyro bias & telemetry */
static float s_bias_x = 0.0f, s_bias_y = 0.0f, s_bias_z = 0.0f;
static float s_last_raw_gx = 0.0f, s_last_raw_gy = 0.0f, s_last_raw_gz = 0.0f;
static float s_last_wx = 0.0f, s_last_wy = 0.0f, s_last_wz = 0.0f;
static float s_reticle_nx = 0.0f, s_reticle_ny = 0.0f;
static int64_t s_still_since_us = 0;

/* One-Euro filters & sub-pixel fractional remainder */
static one_euro_t s_euro_h = {0};
static one_euro_t s_euro_v = {0};
static float s_rem_x = 0.0f;
static float s_rem_y = 0.0f;

static bool write_reg8(uint8_t addr, uint8_t reg, uint8_t val)
{
    return I2C_Write(addr, reg, &val, 1) == ESP_OK;
}

static bool probe_addr(uint8_t addr, uint8_t *out_rev)
{
    uint8_t who = 0;
    if (I2C_Read(addr, QMI8658_REG_WHO_AM_I, &who, 1) != ESP_OK) {
        return false;
    }
    if (who != QMI8658_WHO_AM_I_VAL) {
        return false;
    }
    uint8_t rev = 0;
    if (I2C_Read(addr, QMI8658_REG_REVISION, &rev, 1) == ESP_OK && out_rev) {
        *out_rev = rev;
    }
    return true;
}

static void air_cfg_clamp(air_mouse_cfg_t *c)
{
    if (c->h_src >= AIR_SRC_COUNT) c->h_src = AIR_SRC_YAW_G;
    if (c->v_src >= AIR_SRC_COUNT) c->v_src = AIR_SRC_PITCH_Y;
    if (c->sens_x10 < AIR_SENS_X10_MIN) c->sens_x10 = AIR_SENS_X10_MIN;
    if (c->sens_x10 > AIR_SENS_X10_MAX) c->sens_x10 = AIR_SENS_X10_MAX;
}

static void air_load_nvs(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS_AIR, NVS_READONLY, &h) != ESP_OK) {
        return;
    }
    uint8_t v = 0;
    if (nvs_get_u8(h, "h_src", &v) == ESP_OK) s_cfg.h_src = v;
    if (nvs_get_u8(h, "h_inv", &v) == ESP_OK) s_cfg.h_inv = (v != 0);
    if (nvs_get_u8(h, "v_src", &v) == ESP_OK) s_cfg.v_src = v;
    if (nvs_get_u8(h, "v_inv", &v) == ESP_OK) s_cfg.v_inv = (v != 0);
    if (nvs_get_u8(h, "sens10", &v) == ESP_OK) s_cfg.sens_x10 = v;
    nvs_close(h);
    air_cfg_clamp(&s_cfg);
    ESP_LOGI(TAG, "Loaded Air Mouse cfg: H=%s%s V=%s%s sens=%.1fx",
             s_cfg.h_inv ? "-" : "+", qmi8658_air_src_name(s_cfg.h_src),
             s_cfg.v_inv ? "-" : "+", qmi8658_air_src_name(s_cfg.v_src),
             (float)s_cfg.sens_x10 / 10.0f);
}

const char *qmi8658_air_src_name(uint8_t src)
{
    switch (src) {
    case AIR_SRC_YAW_G:   return "YAW(G)";
    case AIR_SRC_PITCH_X: return "PIT-X";
    case AIR_SRC_PITCH_Y: return "PIT-Y";
    case AIR_SRC_GX:      return "GX";
    case AIR_SRC_GY:      return "GY";
    case AIR_SRC_GZ:      return "GZ";
    default:              return "?";
    }
}

void qmi8658_air_get_cfg(air_mouse_cfg_t *out)
{
    if (!out) return;
    portENTER_CRITICAL(&s_imu_mux);
    *out = s_cfg;
    portEXIT_CRITICAL(&s_imu_mux);
}

void qmi8658_air_set_cfg(const air_mouse_cfg_t *cfg)
{
    if (!cfg) return;
    air_mouse_cfg_t c = *cfg;
    air_cfg_clamp(&c);
    portENTER_CRITICAL(&s_imu_mux);
    s_cfg = c;
    s_reset_req = true;
    portEXIT_CRITICAL(&s_imu_mux);
}

void qmi8658_air_reset_defaults(void)
{
    portENTER_CRITICAL(&s_imu_mux);
    s_cfg.h_src = AIR_SRC_YAW_G;
    s_cfg.h_inv = false;
    s_cfg.v_src = AIR_SRC_PITCH_Y;
    s_cfg.v_inv = false;
    s_cfg.sens_x10 = AIR_SENS_X10_DEF;
    s_reset_req = true;
    portEXIT_CRITICAL(&s_imu_mux);
}

esp_err_t qmi8658_air_save_nvs(void)
{
    air_mouse_cfg_t snap;
    qmi8658_air_get_cfg(&snap);

    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS_AIR, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    nvs_set_u8(h, "h_src", snap.h_src);
    nvs_set_u8(h, "h_inv", snap.h_inv ? 1 : 0);
    nvs_set_u8(h, "v_src", snap.v_src);
    nvs_set_u8(h, "v_inv", snap.v_inv ? 1 : 0);
    nvs_set_u8(h, "sens10", snap.sens_x10);
    err = nvs_commit(h);
    nvs_close(h);
    ESP_LOGI(TAG, "Saved Air Mouse cfg to NVS: H=%s%s V=%s%s sens=%.1fx (err=%d)",
             snap.h_inv ? "-" : "+", qmi8658_air_src_name(snap.h_src),
             snap.v_inv ? "-" : "+", qmi8658_air_src_name(snap.v_src),
             (float)snap.sens_x10 / 10.0f, (int)err);
    return err;
}

void qmi8658_imu_zero_bias_now(void)
{
    s_zero_req = true;
}

void qmi8658_imu_get_last_gyro(float *gx, float *gy, float *gz)
{
    portENTER_CRITICAL(&s_imu_mux);
    if (gx) *gx = s_last_wx;
    if (gy) *gy = s_last_wy;
    if (gz) *gz = s_last_wz;
    portEXIT_CRITICAL(&s_imu_mux);
}

void qmi8658_air_set_active(bool active)
{
    if (active && !s_air_active) {
        s_reset_req = true;
    }
    s_air_active = active;
    if (!active) {
        s_air_paused = false;
        s_air_dragging = false;
        portENTER_CRITICAL(&s_imu_mux);
        s_reticle_nx = 0.0f;
        s_reticle_ny = 0.0f;
        portEXIT_CRITICAL(&s_imu_mux);
    }
}

void qmi8658_air_set_paused(bool paused, bool dragging)
{
    s_air_paused = paused;
    s_air_dragging = dragging;
}

void qmi8658_air_get_reticle(float *out_norm_x, float *out_norm_y)
{
    portENTER_CRITICAL(&s_imu_mux);
    if (out_norm_x) *out_norm_x = s_reticle_nx;
    if (out_norm_y) *out_norm_y = s_reticle_ny;
    portEXIT_CRITICAL(&s_imu_mux);
}

void qmi8658_imu_reset_filter(void)
{
    s_reset_req = true;
}

bool qmi8658_imu_is_ready(void)
{
    return s_ready;
}

bool qmi8658_imu_read(qmi8658_sample_t *out)
{
    if (!s_ready || !out) {
        return false;
    }

    uint8_t buf[12];
    if (I2C_Read(s_addr, QMI8658_REG_AX_L, buf, sizeof(buf)) != ESP_OK) {
        return false;
    }

    int16_t raw_ax = (int16_t)((buf[1] << 8) | buf[0]);
    int16_t raw_ay = (int16_t)((buf[3] << 8) | buf[2]);
    int16_t raw_az = (int16_t)((buf[5] << 8) | buf[4]);
    int16_t raw_gx = (int16_t)((buf[7] << 8) | buf[6]);
    int16_t raw_gy = (int16_t)((buf[9] << 8) | buf[8]);
    int16_t raw_gz = (int16_t)((buf[11] << 8) | buf[10]);

    out->ax_g = (float)raw_ax / QMI8658_ACC_SENS_4G;
    out->ay_g = (float)raw_ay / QMI8658_ACC_SENS_4G;
    out->az_g = (float)raw_az / QMI8658_ACC_SENS_4G;
    out->gx_dps = (float)raw_gx / QMI8658_GYRO_SENS_512;
    out->gy_dps = (float)raw_gy / QMI8658_GYRO_SENS_512;
    out->gz_dps = (float)raw_gz / QMI8658_GYRO_SENS_512;
    return true;
}

static void quat_init_from_accel(float ax, float ay, float az)
{
    float an = sqrtf(ax * ax + ay * ay + az * az);
    if (an < 0.2f) {
        s_q0 = 1.0f; s_q1 = 0.0f; s_q2 = 0.0f; s_q3 = 0.0f;
        return;
    }
    ax /= an; ay /= an; az /= an;
    /* Align estimated gravity (0,0,1) to measured normalized accel (ax,ay,az) */
    float pitch = asinf(-ax);
    float roll = atan2f(ay, az);
    float cr = cosf(roll * 0.5f), sr = sinf(roll * 0.5f);
    float cp = cosf(pitch * 0.5f), sp = sinf(pitch * 0.5f);
    s_q0 = cr * cp;
    s_q1 = sr * cp;
    s_q2 = cr * sp;
    s_q3 = -sr * sp;
    float qn = sqrtf(s_q0 * s_q0 + s_q1 * s_q1 + s_q2 * s_q2 + s_q3 * s_q3);
    if (qn > 1e-6f) {
        s_q0 /= qn; s_q1 /= qn; s_q2 /= qn; s_q3 /= qn;
    }
    s_err_ix = s_err_iy = s_err_iz = 0.0f;
    s_quat_init = true;
}

static void mahony_update(float wx_rad, float wy_rad, float wz_rad,
                          float ax_g, float ay_g, float az_g,
                          float dt_s, float *out_gx, float *out_gy, float *out_gz)
{
    if (!s_quat_init) {
        quat_init_from_accel(ax_g, ay_g, az_g);
    }

    float gx_est = 2.0f * (s_q1 * s_q3 - s_q0 * s_q2);
    float gy_est = 2.0f * (s_q0 * s_q1 + s_q2 * s_q3);
    float gz_est = s_q0 * s_q0 - s_q1 * s_q1 - s_q2 * s_q2 + s_q3 * s_q3;

    /* Dynamic accel trust: full near 1g, smoothly rejected during rapid linear flicks */
    float a_norm = sqrtf(ax_g * ax_g + ay_g * ay_g + az_g * az_g);
    float dev = fabsf(a_norm - 1.0f);
    float w_acc = 0.0f;
    if (a_norm > 0.25f && dev < ACC_TRUST_ZERO_DEV_G) {
        if (dev <= ACC_TRUST_FULL_DEV_G) {
            w_acc = 1.0f;
        } else {
            w_acc = (ACC_TRUST_ZERO_DEV_G - dev) / (ACC_TRUST_ZERO_DEV_G - ACC_TRUST_FULL_DEV_G);
        }
    }

    float gx_c = wx_rad;
    float gy_c = wy_rad;
    float gz_c = wz_rad;

    if (w_acc > 0.0f) {
        float ax = ax_g / a_norm;
        float ay = ay_g / a_norm;
        float az = az_g / a_norm;

        /* Cross product error: measured_accel x estimated_gravity */
        float ex = (ay * gz_est - az * gy_est);
        float ey = (az * gx_est - ax * gz_est);
        float ez = (ax * gy_est - ay * gx_est);

        s_err_ix += MAHONY_KI * w_acc * ex * dt_s;
        s_err_iy += MAHONY_KI * w_acc * ey * dt_s;
        s_err_iz += MAHONY_KI * w_acc * ez * dt_s;

        /* Clamp integral drift correction */
        const float max_i = 0.08f;
        if (s_err_ix > max_i) s_err_ix = max_i;
        if (s_err_ix < -max_i) s_err_ix = -max_i;
        if (s_err_iy > max_i) s_err_iy = max_i;
        if (s_err_iy < -max_i) s_err_iy = -max_i;
        if (s_err_iz > max_i) s_err_iz = max_i;
        if (s_err_iz < -max_i) s_err_iz = -max_i;

        gx_c += MAHONY_KP * w_acc * ex + s_err_ix;
        gy_c += MAHONY_KP * w_acc * ey + s_err_iy;
        gz_c += MAHONY_KP * w_acc * ez + s_err_iz;
    }

    /* Integrate quaternion rate: q_dot = 0.5 * q (*) [0, g_c] */
    float hdt = 0.5f * dt_s;
    float qa = s_q0, qb = s_q1, qc = s_q2, qd = s_q3;
    s_q0 += (-qb * gx_c - qc * gy_c - qd * gz_c) * hdt;
    s_q1 += ( qa * gx_c + qc * gz_c - qd * gy_c) * hdt;
    s_q2 += ( qa * gy_c - qb * gz_c + qd * gx_c) * hdt;
    s_q3 += ( qa * gz_c + qb * gy_c - qc * gx_c) * hdt;

    float qn = sqrtf(s_q0 * s_q0 + s_q1 * s_q1 + s_q2 * s_q2 + s_q3 * s_q3);
    if (qn > 1e-6f) {
        s_q0 /= qn; s_q1 /= qn; s_q2 /= qn; s_q3 /= qn;
    }

    *out_gx = 2.0f * (s_q1 * s_q3 - s_q0 * s_q2);
    *out_gy = 2.0f * (s_q0 * s_q1 + s_q2 * s_q3);
    *out_gz = s_q0 * s_q0 - s_q1 * s_q1 - s_q2 * s_q2 + s_q3 * s_q3;
}

static float one_euro_alpha(float cutoff_hz, float dt_s)
{
    float tau = 1.0f / (TWO_PI * cutoff_hz);
    return 1.0f / (1.0f + tau / dt_s);
}

static float one_euro_apply(one_euro_t *f, float x, float dt_s)
{
    if (!f->init) {
        f->init = true;
        f->x_prev = x;
        f->dx_prev = 0.0f;
        return x;
    }
    float a_d = one_euro_alpha(ONE_EURO_D_CUTOFF_HZ, dt_s);
    float dx = (x - f->x_prev) / dt_s;
    float edx = a_d * dx + (1.0f - a_d) * f->dx_prev;
    f->dx_prev = edx;

    float cutoff = ONE_EURO_MIN_CUTOFF_HZ + ONE_EURO_BETA * fabsf(edx);
    float a = one_euro_alpha(cutoff, dt_s);
    float y = a * x + (1.0f - a) * f->x_prev;
    f->x_prev = y;
    return y;
}

static float eval_axis_source(uint8_t src, float wx, float wy, float wz,
                              float gx, float gy, float gz)
{
    switch (src) {
    case AIR_SRC_YAW_G:
        return -(wx * gx + wy * gy + wz * gz);
    case AIR_SRC_PITCH_X: {
        float rx = 1.0f - gx * gx;
        float ry = -gx * gy;
        float rz = -gx * gz;
        float rn = sqrtf(rx * rx + ry * ry + rz * rz);
        if (rn > 0.25f) {
            return -(wx * (rx / rn) + wy * (ry / rn) + wz * (rz / rn));
        }
        return -wx;
    }
    case AIR_SRC_PITCH_Y: {
        float rx = -gy * gx;
        float ry = 1.0f - gy * gy;
        float rz = -gy * gz;
        float rn = sqrtf(rx * rx + ry * ry + rz * rz);
        if (rn > 0.25f) {
            return -(wx * (rx / rn) + wy * (ry / rn) + wz * (rz / rn));
        }
        return -wy;
    }
    case AIR_SRC_GX: return wx;
    case AIR_SRC_GY: return wy;
    case AIR_SRC_GZ: return wz;
    default:         return 0.0f;
    }
}

static void imu_air_task(void *arg)
{
    (void)arg;
    TickType_t last_wake = xTaskGetTickCount();
    int64_t last_us = esp_timer_get_time();

    while (1) {
        if (!s_ready || !s_air_active) {
            vTaskDelay(pdMS_TO_TICKS(50));
            last_wake = xTaskGetTickCount();
            last_us = esp_timer_get_time();
            continue;
        }

        TickType_t period_ticks = pdMS_TO_TICKS(AIR_TASK_PERIOD_MS);
        if (period_ticks < 1) {
            period_ticks = 1;
        }
        vTaskDelayUntil(&last_wake, period_ticks);

        int64_t now_us = esp_timer_get_time();
        float dt_s = (float)(now_us - last_us) / 1000000.0f;
        last_us = now_us;
        if (dt_s < 0.002f) dt_s = 0.010f;
        if (dt_s > 0.025f) dt_s = 0.010f;

        if (s_reset_req) {
            s_reset_req = false;
            s_quat_init = false;
            s_euro_h.init = false;
            s_euro_v.init = false;
            s_rem_x = 0.0f;
            s_rem_y = 0.0f;
            s_still_since_us = 0;
        }

        qmi8658_sample_t s;
        if (!qmi8658_imu_read(&s)) {
            continue;
        }

        s_last_raw_gx = s.gx_dps;
        s_last_raw_gy = s.gy_dps;
        s_last_raw_gz = s.gz_dps;

        if (s_zero_req) {
            s_zero_req = false;
            s_bias_x = s_last_raw_gx;
            s_bias_y = s_last_raw_gy;
            s_bias_z = s_last_raw_gz;
            s_err_ix = s_err_iy = s_err_iz = 0.0f;
            s_euro_h.init = false;
            s_euro_v.init = false;
            s_rem_x = 0.0f;
            s_rem_y = 0.0f;
            s_still_since_us = 0;
            ESP_LOGI(TAG, "Zero bias set: (%.2f, %.2f, %.2f) dps", s_bias_x, s_bias_y, s_bias_z);
        }

        /* Stationary gyro zero-bias auto-calibration */
        bool is_still = (fabsf(s.gx_dps - s_bias_x) < AIR_STILL_DPS &&
                         fabsf(s.gy_dps - s_bias_y) < AIR_STILL_DPS &&
                         fabsf(s.gz_dps - s_bias_z) < AIR_STILL_DPS);
        if (is_still) {
            if (s_still_since_us == 0) {
                s_still_since_us = now_us;
            } else if ((now_us - s_still_since_us) >= AIR_STILL_MIN_US) {
                s_bias_x = (1.0f - AIR_BIAS_ALPHA) * s_bias_x + AIR_BIAS_ALPHA * s.gx_dps;
                s_bias_y = (1.0f - AIR_BIAS_ALPHA) * s_bias_y + AIR_BIAS_ALPHA * s.gy_dps;
                s_bias_z = (1.0f - AIR_BIAS_ALPHA) * s_bias_z + AIR_BIAS_ALPHA * s.gz_dps;
            }
        } else {
            s_still_since_us = 0;
        }

        float wx = s.gx_dps - s_bias_x;
        float wy = s.gy_dps - s_bias_y;
        float wz = s.gz_dps - s_bias_z;

        /* 6-axis Mahony quaternion sensor fusion -> zero-lag tilt-invariant gravity */
        float grav_x = 0.0f, grav_y = 0.0f, grav_z = 1.0f;
        mahony_update(wx * DEG_TO_RAD, wy * DEG_TO_RAD, wz * DEG_TO_RAD,
                      s.ax_g, s.ay_g, s.az_g, dt_s, &grav_x, &grav_y, &grav_z);

        air_mouse_cfg_t cfg;
        portENTER_CRITICAL(&s_imu_mux);
        cfg = s_cfg;
        s_last_wx = wx;
        s_last_wy = wy;
        s_last_wz = wz;
        portEXIT_CRITICAL(&s_imu_mux);

        float raw_h = eval_axis_source(cfg.h_src, wx, wy, wz, grav_x, grav_y, grav_z);
        float raw_v = eval_axis_source(cfg.v_src, wx, wy, wz, grav_x, grav_y, grav_z);
        if (cfg.h_inv) raw_h = -raw_h;
        if (cfg.v_inv) raw_v = -raw_v;

        /* Adaptive One-Euro filtering (rock-solid aim, zero-lag flicks) */
        float fh = one_euro_apply(&s_euro_h, raw_h, dt_s);
        float fv = one_euro_apply(&s_euro_v, raw_v, dt_s);

        float nx = fh / 75.0f;
        float ny = fv / 75.0f;
        if (nx > 1.0f) nx = 1.0f;
        if (nx < -1.0f) nx = -1.0f;
        if (ny > 1.0f) ny = 1.0f;
        if (ny < -1.0f) ny = -1.0f;
        portENTER_CRITICAL(&s_imu_mux);
        s_reticle_nx = nx;
        s_reticle_ny = ny;
        portEXIT_CRITICAL(&s_imu_mux);

        if (s_air_paused) {
            s_rem_x = 0.0f;
            s_rem_y = 0.0f;
            continue;
        }

        /* 2D Radial deadzone with smooth quadratic knee (360-deg isotropic!) */
        float mag = sqrtf(fh * fh + fv * fv);
        if (mag <= AIR_RADIAL_DZ_DPS) {
            continue;
        }

        float eff_mag;
        if (mag < AIR_RADIAL_KNEE_DPS) {
            float kt = (mag - AIR_RADIAL_DZ_DPS) / (AIR_RADIAL_KNEE_DPS - AIR_RADIAL_DZ_DPS);
            eff_mag = (mag - AIR_RADIAL_DZ_DPS) * kt;
        } else {
            eff_mag = mag - AIR_RADIAL_DZ_DPS;
        }
        float scale = eff_mag / mag;
        float vx = fh * scale;
        float vy = fv * scale;

        /* Smoothstep ballistic curve scaled by user sensitivity (0.4x..3.5x) */
        float t = eff_mag / AIR_BALLISTIC_REF_DPS;
        if (t > 1.0f) t = 1.0f;
        float s_curve = t * t * (3.0f - 2.0f * t);
        float sens = (float)cfg.sens_x10 / 10.0f;
        float px_per_deg = (AIR_BASE_GAIN_MIN + (AIR_BASE_GAIN_MAX - AIR_BASE_GAIN_MIN) * s_curve) * sens;

        float px = vx * dt_s * px_per_deg;
        float py = vy * dt_s * px_per_deg;
        if (px > AIR_MAX_STEP_PX) px = AIR_MAX_STEP_PX;
        if (px < -AIR_MAX_STEP_PX) px = -AIR_MAX_STEP_PX;
        if (py > AIR_MAX_STEP_PX) py = AIR_MAX_STEP_PX;
        if (py < -AIR_MAX_STEP_PX) py = -AIR_MAX_STEP_PX;

        s_rem_x += px;
        s_rem_y += py;
        int16_t dx = (int16_t)s_rem_x;
        int16_t dy = (int16_t)s_rem_y;
        s_rem_x -= (float)dx;
        s_rem_y -= (float)dy;

        if (dx != 0 || dy != 0) {
            float step = sqrtf((float)(dx * dx + dy * dy));
            int spd = (int)lroundf((step / (dt_s * 1000.0f)) * 100.0f);
            if (spd < 10) spd = 10;
            if (spd > 255) spd = 255;
            uint8_t flags = (uint8_t)(TP_FLAG_TOUCH_ACTIVE | TP_FLAG_MANUAL_REQ |
                                      (s_air_dragging ? TP_FLAG_DRAGGING : 0));
            usb_composite_tp_push_frame(flags, 1, dx, dy, 0, 0, 0,
                                        TP_SCREEN_CENTER, TP_SCREEN_CENTER,
                                        (uint8_t)spd, 0);
        }
    }
}

bool qmi8658_imu_init(void)
{
    air_load_nvs();

    uint8_t rev = 0;
    if (probe_addr(QMI8658_ADDR_HIGH, &rev)) {
        s_addr = QMI8658_ADDR_HIGH;
    } else if (probe_addr(QMI8658_ADDR_LOW, &rev)) {
        s_addr = QMI8658_ADDR_LOW;
    } else {
        ESP_LOGW(TAG, "QMI8658 not found at 0x6B/0x6A");
        s_ready = false;
        return false;
    }

    /* CTRL1: address auto-increment, little-endian */
    bool ok = write_reg8(s_addr, QMI8658_REG_CTRL1, 0x40);
    /* CTRL7: disable sensors during configuration */
    ok = ok && write_reg8(s_addr, QMI8658_REG_CTRL7, 0x00);
    /* CTRL2: Accel +/-4g (aFS=001, aST=0), 250 Hz ODR (0x05) */
    ok = ok && write_reg8(s_addr, QMI8658_REG_CTRL2, 0x15);
    /* CTRL3: Gyro +/-512 dps (gFS=101, gST=0), 250 Hz ODR (0x05) */
    ok = ok && write_reg8(s_addr, QMI8658_REG_CTRL3, 0x55);
    /* CTRL5: enable hardware LPF for both accel & gyro */
    ok = ok && write_reg8(s_addr, QMI8658_REG_CTRL5, 0x11);
    /* CTRL7: enable accel (bit0) + gyro (bit1) */
    ok = ok && write_reg8(s_addr, QMI8658_REG_CTRL7, 0x03);

    vTaskDelay(pdMS_TO_TICKS(10));
    s_ready = ok;
    s_reset_req = true;

    if (s_ready) {
        if (s_air_task == NULL) {
            xTaskCreatePinnedToCore(imu_air_task, "imu_air_125hz", AIR_TASK_STACK,
                                    NULL, AIR_TASK_PRIO, &s_air_task, 1);
        }
        ESP_LOGI(TAG, "QMI8658 6-axis Mahony IMU ready at 0x%02X (rev=0x%02X, 125Hz task)",
                 s_addr, rev);
    } else {
        ESP_LOGW(TAG, "QMI8658 config write failed at 0x%02X", s_addr);
    }
    return s_ready;
}
