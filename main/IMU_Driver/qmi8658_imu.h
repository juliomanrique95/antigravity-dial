#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define AIR_SENS_X10_MIN    4    /* 0.4x */
#define AIR_SENS_X10_MAX    35   /* 3.5x */
#define AIR_SENS_X10_DEF    18   /* 1.8x */

typedef enum {
    AIR_SRC_YAW_G = 0,
    AIR_SRC_PITCH_X = 1,
    AIR_SRC_PITCH_Y = 2,
    AIR_SRC_GX = 3,
    AIR_SRC_GY = 4,
    AIR_SRC_GZ = 5,
    AIR_SRC_COUNT = 6,
} air_axis_src_t;

typedef struct {
    uint8_t h_src;
    bool h_inv;
    uint8_t v_src;
    bool v_inv;
    uint8_t sens_x10;
} air_mouse_cfg_t;

typedef struct {
    float ax_g;
    float ay_g;
    float az_g;
    float gx_dps;
    float gy_dps;
    float gz_dps;
} qmi8658_sample_t;

bool qmi8658_imu_init(void);
bool qmi8658_imu_is_ready(void);
void qmi8658_imu_reset_filter(void);
bool qmi8658_imu_read(qmi8658_sample_t *out);

/* Dedicated 125 Hz Air Mouse sensor-fusion task control */
void qmi8658_air_set_active(bool active);
void qmi8658_air_set_paused(bool paused, bool dragging);
void qmi8658_air_get_reticle(float *out_norm_x, float *out_norm_y);

const char *qmi8658_air_src_name(uint8_t src);
void qmi8658_air_get_cfg(air_mouse_cfg_t *out);
void qmi8658_air_set_cfg(const air_mouse_cfg_t *cfg);
void qmi8658_air_reset_defaults(void);
esp_err_t qmi8658_air_save_nvs(void);
void qmi8658_imu_zero_bias_now(void);
void qmi8658_imu_get_last_gyro(float *gx, float *gy, float *gz);

#ifdef __cplusplus
}
#endif
