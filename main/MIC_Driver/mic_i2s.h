#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t mic_i2s_init(void);
esp_err_t mic_i2s_read_pcm16(int16_t *dst, size_t num_samples, size_t *samples_out, bool muted);
uint8_t mic_i2s_get_level_pct(void);

#ifdef __cplusplus
}
#endif
