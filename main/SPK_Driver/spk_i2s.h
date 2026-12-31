#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define WIFI_TTS_AUDIO_PORT  18767

esp_err_t spk_i2s_init(void);
bool spk_i2s_is_playing(void);
void spk_i2s_set_volume(uint8_t pct);
uint8_t spk_i2s_get_volume(void);
void spk_i2s_save_volume(void);

#ifdef __cplusplus
}
#endif
