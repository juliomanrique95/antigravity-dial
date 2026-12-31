#pragma once

#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t bat_adc_init(void);
uint32_t bat_adc_get_voltage_mv(void);
uint8_t bat_adc_get_percent(void);

#ifdef __cplusplus
}
#endif
