#include "spk_i2s.h"

#include <errno.h>
#include <stdint.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/i2s_std.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "nvs.h"
#include "wifi_link.h"

static const char *TAG = "spk_i2s";

/* Waveshare ESP32-S3-Touch-LCD-1.46 onboard PCM5101A DAC pins (I2S_NUM_0; mic uses I2S_NUM_1) */
#define SPK_I2S_PORT         I2S_NUM_0
#define SPK_SAMPLE_RATE      16000
#define SPK_GPIO_DIN         GPIO_NUM_47
#define SPK_GPIO_WS          GPIO_NUM_38
#define SPK_GPIO_BCK         GPIO_NUM_48

#define SPK_DMA_DESC_NUM     6
#define SPK_DMA_FRAME_NUM    160   /* 10 ms @ 16 kHz */
#define SPK_FRAME_SAMPLES    320   /* 20 ms mono frame @ 16 kHz */
#define SPK_RING_SAMPLES     2560  /* 160 ms anti-jitter mono ring buffer */
#define SPK_PREFILL_SAMPLES  640   /* 40 ms (2 frames) before starting playback */
#define SPK_TIMEOUT_US       150000
#define SPK_I2S_WRITE_MS     100   /* i2s_channel_write expects milliseconds, NOT ticks */

#define SPK_MAGIC_0          0xA5
#define SPK_MAGIC_1          0x5B
#define SPK_HDR_LEN          6
#define SPK_RATE_CODE_16K    0
#define SPK_FLAG_START       0x01
#define SPK_FLAG_END         0x02
#define NVS_NS_SPK           "spk_cfg"

static i2s_chan_handle_t s_tx_handle = NULL;
static volatile bool s_playing = false;
static volatile uint8_t s_vol_pct = 80;

/* Static buffers keep DIRAM predictable and avoid runtime fragmentation */
static int16_t s_ring[SPK_RING_SAMPLES];
static size_t s_ring_head = 0;
static size_t s_ring_tail = 0;
static size_t s_ring_count = 0;

static int16_t s_stereo_buf[SPK_FRAME_SAMPLES * 2];
static uint8_t s_rx_pkt[SPK_HDR_LEN + SPK_FRAME_SAMPLES * sizeof(int16_t) + 64];

static void ring_reset(void)
{
    s_ring_head = 0;
    s_ring_tail = 0;
    s_ring_count = 0;
}

static void ring_push_pcm16(const int16_t *samples, size_t count)
{
    for (size_t i = 0; i < count; i++) {
        if (s_ring_count >= SPK_RING_SAMPLES) {
            /* Drop oldest sample on overflow to keep latency bounded */
            s_ring_tail = (s_ring_tail + 1) % SPK_RING_SAMPLES;
            s_ring_count--;
        }
        s_ring[s_ring_head] = samples[i];
        s_ring_head = (s_ring_head + 1) % SPK_RING_SAMPLES;
        s_ring_count++;
    }
}

static size_t ring_pop_stereo(int16_t *dst_stereo, size_t max_frames)
{
    uint8_t v = s_vol_pct;
    uint32_t g256 = (v == 0) ? 0U : (6U + (314U * (uint32_t)v * (uint32_t)v) / 10000U);
    size_t popped = 0;
    while (popped < max_frames && s_ring_count > 0) {
        int16_t raw = s_ring[s_ring_tail];
        s_ring_tail = (s_ring_tail + 1) % SPK_RING_SAMPLES;
        s_ring_count--;
        int32_t scaled = ((int32_t)raw * (int32_t)g256) >> 8;
        if (scaled > 32767) scaled = 32767;
        if (scaled < -32768) scaled = -32768;
        int16_t s = (int16_t)scaled;
        dst_stereo[popped * 2]     = s;
        dst_stereo[popped * 2 + 1] = s;
        popped++;
    }
    if (popped < max_frames) {
        memset(&dst_stereo[popped * 2], 0, (max_frames - popped) * 2 * sizeof(int16_t));
    }
    return popped;
}

static void write_silence_frames(int count)
{
    if (!s_tx_handle) {
        return;
    }
    memset(s_stereo_buf, 0, sizeof(s_stereo_buf));
    for (int i = 0; i < count; i++) {
        size_t written = 0;
        (void)i2s_channel_write(s_tx_handle, s_stereo_buf, sizeof(s_stereo_buf),
                                &written, SPK_I2S_WRITE_MS);
    }
}

static void ingest_packet(const uint8_t *buf, int len, int64_t *last_rx_us, bool *eos_pending)
{
    if (len < SPK_HDR_LEN) {
        return;
    }
    if (buf[0] != SPK_MAGIC_0 || buf[1] != SPK_MAGIC_1) {
        return;
    }
    uint8_t rate_code = buf[4];
    uint8_t flags = buf[5];
    if (rate_code != SPK_RATE_CODE_16K) {
        return;
    }

    int payload_bytes = len - SPK_HDR_LEN;
    if (payload_bytes < 0 || (payload_bytes % 2) != 0) {
        return;
    }
    size_t n_samples = (size_t)payload_bytes / sizeof(int16_t);
    if (n_samples > SPK_FRAME_SAMPLES) {
        n_samples = SPK_FRAME_SAMPLES;
    }

    if (flags & SPK_FLAG_START) {
        ring_reset();
        *eos_pending = false;
    }

    if (n_samples > 0) {
        const int16_t *pcm = (const int16_t *)(buf + SPK_HDR_LEN);
        ring_push_pcm16(pcm, n_samples);
    }

    *last_rx_us = esp_timer_get_time();
    if (flags & SPK_FLAG_END) {
        *eos_pending = true;
    }
}

static void drain_ready_packets(int sock, int64_t *last_rx_us, bool *eos_pending)
{
    /* Drain up to 8 queued datagrams without blocking so prefill lands immediately */
    for (int i = 0; i < 8; i++) {
        int len = recvfrom(sock, s_rx_pkt, sizeof(s_rx_pkt), MSG_DONTWAIT, NULL, NULL);
        if (len <= 0) {
            break;
        }
        ingest_packet(s_rx_pkt, len, last_rx_us, eos_pending);
    }
}

static void spk_udp_task(void *arg)
{
    (void)arg;
    int sock = -1;
    int64_t last_rx_us = 0;
    bool eos_pending = false;

    while (1) {
        if (!wifi_link_is_connected()) {
            if (sock >= 0) {
                close(sock);
                sock = -1;
            }
            if (s_playing || s_ring_count > 0) {
                ring_reset();
                eos_pending = false;
                s_playing = false;
                write_silence_frames(2);
            }
            vTaskDelay(pdMS_TO_TICKS(250));
            continue;
        }

        if (sock < 0) {
            int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
            if (s < 0) {
                vTaskDelay(pdMS_TO_TICKS(500));
                continue;
            }
            int reuse = 1;
            setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
            struct timeval tv = { .tv_sec = 0, .tv_usec = 20000 };
            setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

            struct sockaddr_in bind_addr = {0};
            bind_addr.sin_family = AF_INET;
            bind_addr.sin_port = htons(WIFI_TTS_AUDIO_PORT);
            bind_addr.sin_addr.s_addr = htonl(INADDR_ANY);
            if (bind(s, (struct sockaddr *)&bind_addr, sizeof(bind_addr)) < 0) {
                ESP_LOGW(TAG, "UDP bind port %d failed (errno=%d)", WIFI_TTS_AUDIO_PORT, errno);
                close(s);
                vTaskDelay(pdMS_TO_TICKS(500));
                continue;
            }
            sock = s;
            ESP_LOGI(TAG, "Speaker UDP listener ready on port %d", WIFI_TTS_AUDIO_PORT);
        }

        if (!s_playing) {
            /* Idle: wait briefly for first packet, then drain any burst prefill */
            int len = recvfrom(sock, s_rx_pkt, sizeof(s_rx_pkt), 0, NULL, NULL);
            if (len > 0) {
                ingest_packet(s_rx_pkt, len, &last_rx_us, &eos_pending);
                drain_ready_packets(sock, &last_rx_us, &eos_pending);
            }

            if (s_ring_count >= SPK_PREFILL_SAMPLES || (eos_pending && s_ring_count > 0)) {
                s_playing = true;
            } else if (eos_pending && s_ring_count == 0) {
                eos_pending = false;
                write_silence_frames(2);
            } else if (s_ring_count > 0 && (esp_timer_get_time() - last_rx_us) > SPK_TIMEOUT_US) {
                ring_reset();
                eos_pending = false;
                write_silence_frames(2);
            }
            continue;
        }

        /* Active playback: drain newly arrived UDP packets and write one 20 ms stereo frame */
        drain_ready_packets(sock, &last_rx_us, &eos_pending);

        int64_t now_us = esp_timer_get_time();
        if (last_rx_us > 0 && (now_us - last_rx_us) > SPK_TIMEOUT_US) {
            ring_reset();
            eos_pending = false;
            s_playing = false;
            write_silence_frames(2);
            continue;
        }

        if (s_ring_count == 0) {
            eos_pending = false;
            s_playing = false;
            write_silence_frames(2);
            continue;
        }

        (void)ring_pop_stereo(s_stereo_buf, SPK_FRAME_SAMPLES);
        size_t written = 0;
        esp_err_t ret = i2s_channel_write(s_tx_handle, s_stereo_buf, sizeof(s_stereo_buf),
                                          &written, SPK_I2S_WRITE_MS);
        if (ret != ESP_OK && ret != ESP_ERR_TIMEOUT) {
            ESP_LOGW(TAG, "i2s_channel_write err: %s", esp_err_to_name(ret));
        }

        if (eos_pending && s_ring_count == 0) {
            eos_pending = false;
            s_playing = false;
            write_silence_frames(2);
        }
    }
}

esp_err_t spk_i2s_init(void)
{
    if (s_tx_handle != NULL) {
        return ESP_OK;
    }

    nvs_handle_t h;
    if (nvs_open(NVS_NS_SPK, NVS_READONLY, &h) == ESP_OK) {
        uint8_t saved = 80;
        if (nvs_get_u8(h, "vol", &saved) == ESP_OK) {
            if (saved > 100) saved = 100;
            s_vol_pct = saved;
        }
        nvs_close(h);
    }

    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(SPK_I2S_PORT, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num = SPK_DMA_DESC_NUM;
    chan_cfg.dma_frame_num = SPK_DMA_FRAME_NUM;
    chan_cfg.auto_clear = true;

    esp_err_t ret = i2s_new_channel(&chan_cfg, &s_tx_handle, NULL);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "i2s_new_channel(I2S0 TX) failed: %s", esp_err_to_name(ret));
        return ret;
    }

    i2s_std_config_t std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SPK_SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = SPK_GPIO_BCK,
            .ws   = SPK_GPIO_WS,
            .dout = SPK_GPIO_DIN,
            .din  = I2S_GPIO_UNUSED,
            .invert_flags = {
                .mclk_inv = false,
                .bclk_inv = false,
                .ws_inv   = false,
            },
        },
    };

    ret = i2s_channel_init_std_mode(s_tx_handle, &std_cfg);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "i2s_channel_init_std_mode failed: %s", esp_err_to_name(ret));
        i2s_del_channel(s_tx_handle);
        s_tx_handle = NULL;
        return ret;
    }

    ret = i2s_channel_enable(s_tx_handle);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "i2s_channel_enable failed: %s", esp_err_to_name(ret));
        i2s_del_channel(s_tx_handle);
        s_tx_handle = NULL;
        return ret;
    }

    ring_reset();
    write_silence_frames(2);

    BaseType_t ok = xTaskCreatePinnedToCore(spk_udp_task, "spk_udp", 4096, NULL, 3, NULL, 1);
    if (ok != pdPASS) {
        ESP_LOGE(TAG, "Failed to create spk_udp task");
        i2s_channel_disable(s_tx_handle);
        i2s_del_channel(s_tx_handle);
        s_tx_handle = NULL;
        return ESP_ERR_NO_MEM;
    }

    ESP_LOGI(TAG, "I2S0 speaker ready (PCM5101A BCK=%d WS=%d DIN=%d, 16kHz 16b stereo, UDP %d)",
             SPK_GPIO_BCK, SPK_GPIO_WS, SPK_GPIO_DIN, WIFI_TTS_AUDIO_PORT);
    return ESP_OK;
}

bool spk_i2s_is_playing(void)
{
    return s_playing;
}

void spk_i2s_set_volume(uint8_t pct)
{
    if (pct > 100) {
        pct = 100;
    }
    s_vol_pct = pct;
}

uint8_t spk_i2s_get_volume(void)
{
    return s_vol_pct;
}

void spk_i2s_save_volume(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS_SPK, NVS_READWRITE, &h) == ESP_OK) {
        nvs_set_u8(h, "vol", s_vol_pct);
        nvs_commit(h);
        nvs_close(h);
        ESP_LOGI(TAG, "Saved speaker volume: %u%%", (unsigned)s_vol_pct);
    }
}
