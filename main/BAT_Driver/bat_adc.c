#include "bat_adc.h"

#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_log.h"
#include "esp_timer.h"

static const char *TAG = "bat_adc";

/* Waveshare ESP32-S3-Touch-LCD-1.46: GPIO 8 = ADC1_CH7, 200k/100k divider (x3) */
#define BAT_ADC_UNIT        ADC_UNIT_1
#define BAT_ADC_CHANNEL     ADC_CHANNEL_7
#define BAT_DIVIDER_RATIO   3.0f
#define BAT_SAMPLES         16
#define BAT_MIN_MV          3300.0f
#define BAT_MAX_MV          4180.0f

static adc_oneshot_unit_handle_t s_adc_handle = NULL;
static adc_cali_handle_t s_cali_handle = NULL;
static bool s_has_cali = false;
static float s_ema_mv = 0.0f;
static uint32_t s_last_mv = 0;
static uint8_t s_last_pct = 100;
static int64_t s_last_sample_us = 0;

static void bat_adc_sample_if_due(bool force)
{
    if (!s_adc_handle) {
        return;
    }
    int64_t now = esp_timer_get_time();
    if (!force && s_last_sample_us != 0 && (now - s_last_sample_us) < 1000000) {
        return;
    }
    s_last_sample_us = now;

    uint32_t sum_mv = 0;
    int valid = 0;
    for (int i = 0; i < BAT_SAMPLES; i++) {
        int raw = 0;
        if (adc_oneshot_read(s_adc_handle, BAT_ADC_CHANNEL, &raw) != ESP_OK) {
            continue;
        }
        int mv = 0;
        if (s_has_cali && adc_cali_raw_to_voltage(s_cali_handle, raw, &mv) == ESP_OK) {
            sum_mv += (uint32_t)mv;
            valid++;
        } else {
            /* Approximate 12-bit 12dB range fallback (~3100mV full scale) */
            sum_mv += (uint32_t)((raw * 3100) / 4095);
            valid++;
        }
    }

    if (valid == 0) {
        return;
    }

    float pin_mv = (float)sum_mv / (float)valid;
    float bat_mv = pin_mv * BAT_DIVIDER_RATIO;

    if (s_ema_mv <= 1.0f) {
        s_ema_mv = bat_mv;
    } else {
        s_ema_mv = 0.25f * bat_mv + 0.75f * s_ema_mv;
    }

    s_last_mv = (uint32_t)(s_ema_mv + 0.5f);

    float pct_f = (s_ema_mv - BAT_MIN_MV) * 100.0f / (BAT_MAX_MV - BAT_MIN_MV);
    if (pct_f < 0.0f) pct_f = 0.0f;
    if (pct_f > 100.0f) pct_f = 100.0f;
    s_last_pct = (uint8_t)(pct_f + 0.5f);
}

esp_err_t bat_adc_init(void)
{
    adc_oneshot_unit_init_cfg_t unit_cfg = {
        .unit_id = BAT_ADC_UNIT,
        .ulp_mode = ADC_ULP_MODE_DISABLE,
    };
    esp_err_t err = adc_oneshot_new_unit(&unit_cfg, &s_adc_handle);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "adc_oneshot_new_unit failed: %s", esp_err_to_name(err));
        return err;
    }

    adc_oneshot_chan_cfg_t chan_cfg = {
        .atten = ADC_ATTEN_DB_12,
        .bitwidth = ADC_BITWIDTH_DEFAULT,
    };
    err = adc_oneshot_config_channel(s_adc_handle, BAT_ADC_CHANNEL, &chan_cfg);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "adc_oneshot_config_channel failed: %s", esp_err_to_name(err));
        return err;
    }

#if ADC_CALI_SCHEME_CURVE_FITTING_SUPPORTED
    adc_cali_curve_fitting_config_t cali_cfg = {
        .unit_id = BAT_ADC_UNIT,
        .chan = BAT_ADC_CHANNEL,
        .atten = ADC_ATTEN_DB_12,
        .bitwidth = ADC_BITWIDTH_DEFAULT,
    };
    if (adc_cali_create_scheme_curve_fitting(&cali_cfg, &s_cali_handle) == ESP_OK) {
        s_has_cali = true;
    }
#elif ADC_CALI_SCHEME_LINE_FITTING_SUPPORTED
    adc_cali_line_fitting_config_t cali_cfg = {
        .unit_id = BAT_ADC_UNIT,
        .atten = ADC_ATTEN_DB_12,
        .bitwidth = ADC_BITWIDTH_DEFAULT,
    };
    if (adc_cali_create_scheme_line_fitting(&cali_cfg, &s_cali_handle) == ESP_OK) {
        s_has_cali = true;
    }
#endif

    bat_adc_sample_if_due(true);
    ESP_LOGI(TAG, "Battery ADC ready (GPIO 8): %lu mV (%u%%, cali=%d)",
             (unsigned long)s_last_mv, (unsigned)s_last_pct, (int)s_has_cali);
    return ESP_OK;
}

uint32_t bat_adc_get_voltage_mv(void)
{
    bat_adc_sample_if_due(false);
    return s_last_mv;
}

uint8_t bat_adc_get_percent(void)
{
    bat_adc_sample_if_due(false);
    return s_last_pct;
}
