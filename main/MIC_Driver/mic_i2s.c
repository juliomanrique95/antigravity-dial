#include "mic_i2s.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/i2s_std.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

#define MIC_I2S_PORT        I2S_NUM_1
#define MIC_SAMPLE_RATE     16000
#define MIC_GPIO_WS         GPIO_NUM_2
#define MIC_GPIO_BCLK       GPIO_NUM_15
#define MIC_GPIO_DIN        GPIO_NUM_39

#define MIC_DMA_DESC_NUM    6
#define MIC_DMA_FRAME_NUM   160  /* 10 ms at 16 kHz */
#define MIC_MAX_CHUNK       512

static const char *TAG = "mic_i2s";

static i2s_chan_handle_t s_rx_handle = NULL;
static SemaphoreHandle_t s_mic_mutex = NULL;
static int32_t *s_raw_buf = NULL;
static size_t s_raw_buf_samples = 0;

/* 1st-order DC-blocking HPF state */
static int32_t s_prev_x = 0;
static float s_prev_y = 0.0f;

/* Smoothed voice level (0..100) for LVGL VU ring */
static volatile uint8_t s_mic_level_pct = 0;
static float s_env = 0.0f;

esp_err_t mic_i2s_init(void)
{
    if (s_mic_mutex == NULL) {
        s_mic_mutex = xSemaphoreCreateMutex();
    }
    if (s_rx_handle != NULL) {
        return ESP_OK;
    }

    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(MIC_I2S_PORT, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num = MIC_DMA_DESC_NUM;
    chan_cfg.dma_frame_num = MIC_DMA_FRAME_NUM;
    chan_cfg.auto_clear = true;

    esp_err_t ret = i2s_new_channel(&chan_cfg, NULL, &s_rx_handle);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "i2s_new_channel failed: %s", esp_err_to_name(ret));
        return ret;
    }

    i2s_std_config_t std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(MIC_SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = MIC_GPIO_BCLK,
            .ws   = MIC_GPIO_WS,
            .dout = I2S_GPIO_UNUSED,
            .din  = MIC_GPIO_DIN,
            .invert_flags = {
                .mclk_inv = false,
                .bclk_inv = false,
                .ws_inv   = false,
            },
        },
    };
    /* Waveshare ESP32-S3-Touch-LCD-1.46 MSM261S4030H0R mic is wired to RIGHT slot */
    std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_RIGHT;

    ret = i2s_channel_init_std_mode(s_rx_handle, &std_cfg);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "i2s_channel_init_std_mode failed: %s", esp_err_to_name(ret));
        i2s_del_channel(s_rx_handle);
        s_rx_handle = NULL;
        return ret;
    }

    ret = i2s_channel_enable(s_rx_handle);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "i2s_channel_enable failed: %s", esp_err_to_name(ret));
        i2s_del_channel(s_rx_handle);
        s_rx_handle = NULL;
        return ret;
    }

    s_raw_buf_samples = MIC_MAX_CHUNK;
    s_raw_buf = heap_caps_malloc(s_raw_buf_samples * sizeof(int32_t), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    if (!s_raw_buf) {
        ESP_LOGE(TAG, "Failed to allocate I2S staging buffer");
        i2s_channel_disable(s_rx_handle);
        i2s_del_channel(s_rx_handle);
        s_rx_handle = NULL;
        return ESP_ERR_NO_MEM;
    }

    ESP_LOGI(TAG, "I2S mic initialized (WS=%d, BCLK=%d, DIN=%d, 16kHz 32b->16b mono RIGHT)",
             MIC_GPIO_WS, MIC_GPIO_BCLK, MIC_GPIO_DIN);
    return ESP_OK;
}

esp_err_t mic_i2s_read_pcm16(int16_t *dst, size_t num_samples, size_t *samples_out, bool muted)
{
    if (!s_rx_handle || !dst || !samples_out) {
        return ESP_ERR_INVALID_STATE;
    }

    if (s_mic_mutex != NULL && xSemaphoreTake(s_mic_mutex, pdMS_TO_TICKS(60)) != pdTRUE) {
        memset(dst, 0, num_samples * sizeof(int16_t));
        *samples_out = num_samples;
        return ESP_OK;
    }

    size_t remaining = num_samples;
    size_t total_out = 0;
    int32_t peak = 0;

    while (remaining > 0) {
        size_t chunk = (remaining > s_raw_buf_samples) ? s_raw_buf_samples : remaining;
        size_t bytes_read = 0;
        esp_err_t ret = i2s_channel_read(s_rx_handle, s_raw_buf, chunk * sizeof(int32_t),
                                         &bytes_read, 100);
        if (ret != ESP_OK && ret != ESP_ERR_TIMEOUT) {
            ESP_LOGW(TAG, "i2s_channel_read err: %s", esp_err_to_name(ret));
            if (s_mic_mutex != NULL) {
                xSemaphoreGive(s_mic_mutex);
            }
            return ret;
        }

        size_t n = bytes_read / sizeof(int32_t);
        if (n == 0) {
            /* Fill remainder with silence on timeout to keep UAC stream steady */
            memset(dst + total_out, 0, remaining * sizeof(int16_t));
            total_out += remaining;
            break;
        }

        for (size_t i = 0; i < n; ++i) {
            /* Calibrated shift for MSM261S4030H0R on Waveshare 1.46 */
            int32_t x = s_raw_buf[i] >> 14;
            float y = (float)(x - s_prev_x) + 0.995f * s_prev_y;
            s_prev_x = x;
            s_prev_y = y;

            int32_t s = (int32_t)y;
            if (s > 32767) {
                s = 32767;
            } else if (s < -32768) {
                s = -32768;
            }

            int32_t abs_s = (s < 0) ? -s : s;
            if (abs_s > peak) {
                peak = abs_s;
            }

            dst[total_out + i] = muted ? 0 : (int16_t)s;
        }

        total_out += n;
        remaining -= n;
    }

    if (muted) {
        s_env *= 0.72f;
    } else {
        float norm = (float)peak / 9000.0f; /* Responsive curve for normal speech */
        if (norm > 1.0f) {
            norm = 1.0f;
        }
        float inst = sqrtf(norm);
        if (inst > s_env) {
            s_env = 0.75f * inst + 0.25f * s_env;
        } else {
            s_env = 0.82f * s_env + 0.18f * inst;
        }
    }

    int pct = (int)(s_env * 100.0f);
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    s_mic_level_pct = (uint8_t)pct;

    *samples_out = total_out;
    if (s_mic_mutex != NULL) {
        xSemaphoreGive(s_mic_mutex);
    }
    return ESP_OK;
}

uint8_t mic_i2s_get_level_pct(void)
{
    return s_mic_level_pct;
}
