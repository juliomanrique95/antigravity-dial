#include "wifi_link.h"

#include <errno.h>
#include <stdio.h>
#include <string.h>

#include "esp_check.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "nvs.h"

#include "bat_adc.h"
#include "mic_i2s.h"
#include "usb_composite.h"
#include "usb_composite_itf.h"

static const char *TAG = "wifi_link";

#define NVS_NS_WIFI      "wifi_cfg"
#define CMD_KEY_COMBO    0x13
#define CMD_HELLO        0x14
#define AUDIO_SAMPLES    320 /* 20 ms @ 16 kHz */

static portMUX_TYPE s_addr_mux = portMUX_INITIALIZER_UNLOCKED;
static char s_ssid[33] = {0};
static char s_pass[65] = {0};
static char s_host_ip[32] = {0};
static char s_sta_ip[20] = {0};
static volatile bool s_has_creds = false;
static volatile bool s_sta_connected = false;
static volatile bool s_wifi_ready = false;
static volatile bool s_audio_streaming = false;
static volatile bool s_force_hello = false;
static volatile wifi_conn_state_t s_wifi_state = WIFI_ST_UNCONFIGURED;
static volatile uint8_t s_last_disc_reason = 0;
static volatile int64_t s_next_reconnect_us = 0;
static wifi_power_mode_t s_pwr_mode = WIFI_PWR_ACTIVE;

static int s_ctrl_sock = -1;
static struct sockaddr_in s_pc_addr = {0};
static volatile bool s_have_pc_addr = false;
static volatile int64_t s_last_pc_rx_us = 0;

static void wifi_nvs_load(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS_WIFI, NVS_READONLY, &h) != ESP_OK) {
        return;
    }
    size_t len = sizeof(s_ssid);
    if (nvs_get_str(h, "ssid", s_ssid, &len) != ESP_OK) {
        s_ssid[0] = '\0';
    }
    len = sizeof(s_pass);
    if (nvs_get_str(h, "pass", s_pass, &len) != ESP_OK) {
        s_pass[0] = '\0';
    }
    len = sizeof(s_host_ip);
    if (nvs_get_str(h, "host_ip", s_host_ip, &len) != ESP_OK) {
        s_host_ip[0] = '\0';
    }
    nvs_close(h);

    s_has_creds = (s_ssid[0] != '\0');
    if (s_has_creds) {
        s_wifi_state = WIFI_ST_CONNECTING;
        ESP_LOGI(TAG, "Loaded Wi-Fi config: ssid='%s' host='%s'", s_ssid, s_host_ip);
    } else {
        s_wifi_state = WIFI_ST_UNCONFIGURED;
        ESP_LOGI(TAG, "No Wi-Fi credentials stored yet");
    }
}

static void wifi_apply_sta_config(void)
{
    wifi_config_t cfg = {0};
    portENTER_CRITICAL(&s_addr_mux);
    strncpy((char *)cfg.sta.ssid, s_ssid, sizeof(cfg.sta.ssid) - 1);
    strncpy((char *)cfg.sta.password, s_pass, sizeof(cfg.sta.password) - 1);
    portEXIT_CRITICAL(&s_addr_mux);
    cfg.sta.threshold.authmode = (cfg.sta.password[0] != '\0') ? WIFI_AUTH_WPA_PSK : WIFI_AUTH_OPEN;
    cfg.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    cfg.sta.pmf_cfg.capable = true;
    cfg.sta.pmf_cfg.required = false;
    esp_wifi_set_config(WIFI_IF_STA, &cfg);
}

static void wifi_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        if (s_has_creds) {
            s_wifi_state = WIFI_ST_CONNECTING;
            esp_wifi_connect();
        }
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        wifi_event_sta_disconnected_t *ev = (wifi_event_sta_disconnected_t *)data;
        uint8_t reason = ev ? ev->reason : 0;
        s_last_disc_reason = reason;
        s_sta_connected = false;
        portENTER_CRITICAL(&s_addr_mux);
        s_sta_ip[0] = '\0';
        portEXIT_CRITICAL(&s_addr_mux);

        if (!s_has_creds) {
            s_wifi_state = WIFI_ST_UNCONFIGURED;
            s_next_reconnect_us = 0;
        } else {
            if (reason == WIFI_REASON_NO_AP_FOUND) {
                s_wifi_state = WIFI_ST_NO_AP;
            } else if (reason == WIFI_REASON_AUTH_FAIL ||
                       reason == WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT ||
                       reason == WIFI_REASON_HANDSHAKE_TIMEOUT ||
                       reason == WIFI_REASON_MIC_FAILURE) {
                s_wifi_state = WIFI_ST_AUTH_FAIL;
            } else {
                s_wifi_state = WIFI_ST_CONNECTING;
            }
            /* 3s backoff prevents tight reconnect loops blocking CPU/radio */
            s_next_reconnect_us = esp_timer_get_time() + 3000000;
            ESP_LOGW(TAG, "Wi-Fi disconnected (reason=%u), retry in 3s", (unsigned)reason);
        }
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *ev = (ip_event_got_ip_t *)data;
        char ip_buf[20];
        snprintf(ip_buf, sizeof(ip_buf), IPSTR, IP2STR(&ev->ip_info.ip));
        portENTER_CRITICAL(&s_addr_mux);
        strncpy(s_sta_ip, ip_buf, sizeof(s_sta_ip) - 1);
        s_sta_ip[sizeof(s_sta_ip) - 1] = '\0';
        portEXIT_CRITICAL(&s_addr_mux);

        s_sta_connected = true;
        s_wifi_state = WIFI_ST_CONNECTED;
        s_last_disc_reason = 0;
        s_next_reconnect_us = 0;
        s_force_hello = true;
        ESP_LOGI(TAG, "Wi-Fi connected, IP: %s", ip_buf);
    }
}

static void send_hello_packet(int sock)
{
    uint8_t hello[3];
    hello[0] = CMD_HELLO;
    hello[1] = bat_adc_get_percent();
    hello[2] = (usb_composite_is_mounted() ? 0x01 : 0) | (s_audio_streaming ? 0x02 : 0);

    char host_copy[32];
    portENTER_CRITICAL(&s_addr_mux);
    strncpy(host_copy, s_host_ip, sizeof(host_copy) - 1);
    host_copy[sizeof(host_copy) - 1] = '\0';
    portEXIT_CRITICAL(&s_addr_mux);

    struct sockaddr_in dst = {0};
    dst.sin_family = AF_INET;
    dst.sin_port = htons(WIFI_CTRL_PORT);

    if (host_copy[0] != '\0' && inet_aton(host_copy, &dst.sin_addr) != 0) {
        sendto(sock, hello, sizeof(hello), 0, (struct sockaddr *)&dst, sizeof(dst));
    }

    int64_t now = esp_timer_get_time();
    if (!s_have_pc_addr || (now - s_last_pc_rx_us) > 6000000) {
        dst.sin_addr.s_addr = htonl(INADDR_BROADCAST);
        sendto(sock, hello, sizeof(hello), 0, (struct sockaddr *)&dst, sizeof(dst));
    }
}

static void wifi_ctrl_task(void *arg)
{
    (void)arg;
    uint8_t rx_buf[128];
    int64_t last_hello_us = 0;

    while (1) {
        if (!s_sta_connected) {
            if (s_ctrl_sock >= 0) {
                close(s_ctrl_sock);
                s_ctrl_sock = -1;
            }
            if (s_has_creds && s_next_reconnect_us != 0 &&
                esp_timer_get_time() >= s_next_reconnect_us) {
                s_next_reconnect_us = 0;
                s_wifi_state = WIFI_ST_CONNECTING;
                esp_wifi_connect();
            }
            vTaskDelay(pdMS_TO_TICKS(250));
            continue;
        }

        if (s_ctrl_sock < 0) {
            int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
            if (sock < 0) {
                vTaskDelay(pdMS_TO_TICKS(500));
                continue;
            }
            int bcast = 1;
            setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &bcast, sizeof(bcast));
            int reuse = 1;
            setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
            struct timeval tv = { .tv_sec = 0, .tv_usec = 200000 };
            setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

            struct sockaddr_in bind_addr = {0};
            bind_addr.sin_family = AF_INET;
            bind_addr.sin_port = htons(WIFI_CTRL_PORT);
            bind_addr.sin_addr.s_addr = htonl(INADDR_ANY);
            if (bind(sock, (struct sockaddr *)&bind_addr, sizeof(bind_addr)) < 0) {
                close(sock);
                vTaskDelay(pdMS_TO_TICKS(500));
                continue;
            }
            s_ctrl_sock = sock;
            last_hello_us = 0;
            ESP_LOGI(TAG, "UDP ctrl socket bound on port %d", WIFI_CTRL_PORT);
        }

        int64_t now = esp_timer_get_time();
        if (s_force_hello || last_hello_us == 0 || (now - last_hello_us) >= 2000000) {
            s_force_hello = false;
            last_hello_us = now;
            send_hello_packet(s_ctrl_sock);
        }

        struct sockaddr_in src = {0};
        socklen_t srclen = sizeof(src);
        int len = recvfrom(s_ctrl_sock, rx_buf, sizeof(rx_buf), 0, (struct sockaddr *)&src, &srclen);
        if (len > 0) {
            portENTER_CRITICAL(&s_addr_mux);
            s_pc_addr = src;
            s_pc_addr.sin_port = htons(WIFI_CTRL_PORT);
            s_have_pc_addr = true;
            s_last_pc_rx_us = esp_timer_get_time();
            portEXIT_CRITICAL(&s_addr_mux);

            usb_composite_on_vendor_rx(rx_buf, (uint16_t)len);
        } else if (len < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
            vTaskDelay(pdMS_TO_TICKS(50));
        }
    }
}

static void wifi_audio_task(void *arg)
{
    (void)arg;
    int sock = -1;
    static uint8_t pkt[4 + AUDIO_SAMPLES * sizeof(int16_t)];
    uint16_t seq = 0;

    while (1) {
        if (!s_audio_streaming || usb_composite_is_mounted() || !wifi_link_is_pc_online()) {
            vTaskDelay(pdMS_TO_TICKS(30));
            continue;
        }

        if (sock < 0) {
            sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
            if (sock < 0) {
                vTaskDelay(pdMS_TO_TICKS(200));
                continue;
            }
        }

        int16_t *pcm = (int16_t *)&pkt[4];
        size_t samples_out = 0;
        bool muted = usb_composite_is_mic_muted();
        esp_err_t ret = mic_i2s_read_pcm16(pcm, AUDIO_SAMPLES, &samples_out, muted);
        if (ret == ESP_OK && samples_out > 0) {
            pkt[0] = 0xA5;
            pkt[1] = 0x5A;
            pkt[2] = (uint8_t)(seq & 0xFF);
            pkt[3] = (uint8_t)((seq >> 8) & 0xFF);
            seq++;

            struct sockaddr_in dst;
            portENTER_CRITICAL(&s_addr_mux);
            dst = s_pc_addr;
            portEXIT_CRITICAL(&s_addr_mux);
            dst.sin_port = htons(WIFI_AUDIO_PORT);

            int sent = sendto(sock, pkt, 4 + samples_out * sizeof(int16_t), 0, (struct sockaddr *)&dst, sizeof(dst));
            if (sent < 0) {
                vTaskDelay(pdMS_TO_TICKS(10));
            }
        } else {
            vTaskDelay(pdMS_TO_TICKS(10));
        }
    }
}

esp_err_t wifi_link_init(void)
{
    wifi_nvs_load();

    esp_err_t err = esp_netif_init();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        return err;
    }
    err = esp_event_loop_create_default();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        return err;
    }
    esp_netif_create_default_wifi_sta();

    wifi_init_config_t init_cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_RETURN_ON_ERROR(esp_wifi_init(&init_cfg), TAG, "esp_wifi_init failed");

    ESP_RETURN_ON_ERROR(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event_handler, NULL), TAG, "register WIFI_EVENT failed");
    ESP_RETURN_ON_ERROR(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event_handler, NULL), TAG, "register IP_EVENT failed");

    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "esp_wifi_set_mode failed");
    ESP_RETURN_ON_ERROR(esp_wifi_set_ps(WIFI_PS_NONE), TAG, "esp_wifi_set_ps failed");
    s_pwr_mode = WIFI_PWR_ACTIVE;

    if (s_has_creds) {
        wifi_apply_sta_config();
    }

    ESP_RETURN_ON_ERROR(esp_wifi_start(), TAG, "esp_wifi_start failed");
    esp_wifi_set_max_tx_power(56); /* 14 dBm cap reduces LiPo TX calibration brownout dips */
    s_wifi_ready = true;

    xTaskCreatePinnedToCore(wifi_ctrl_task, "wifi_ctrl", 4096, NULL, 4, NULL, 0);
    xTaskCreatePinnedToCore(wifi_audio_task, "wifi_audio", 4096, NULL, 3, NULL, 1);

    ESP_LOGI(TAG, "Hybrid Wi-Fi link initialized (ctrl=%d audio=%d)", WIFI_CTRL_PORT, WIFI_AUDIO_PORT);
    return ESP_OK;
}

esp_err_t wifi_link_save_credentials(const char *ssid, const char *pass, const char *host_ip)
{
    if (!ssid || ssid[0] == '\0') {
        return ESP_ERR_INVALID_ARG;
    }

    portENTER_CRITICAL(&s_addr_mux);
    strncpy(s_ssid, ssid, sizeof(s_ssid) - 1);
    s_ssid[sizeof(s_ssid) - 1] = '\0';
    strncpy(s_pass, pass ? pass : "", sizeof(s_pass) - 1);
    s_pass[sizeof(s_pass) - 1] = '\0';
    strncpy(s_host_ip, host_ip ? host_ip : "", sizeof(s_host_ip) - 1);
    s_host_ip[sizeof(s_host_ip) - 1] = '\0';
    s_sta_ip[0] = '\0';
    s_has_creds = true;
    s_have_pc_addr = false;
    s_last_pc_rx_us = 0;
    portEXIT_CRITICAL(&s_addr_mux);

    s_wifi_state = WIFI_ST_CONNECTING;
    s_last_disc_reason = 0;
    s_next_reconnect_us = 0;

    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS_WIFI, NVS_READWRITE, &h);
    if (err == ESP_OK) {
        nvs_set_str(h, "ssid", s_ssid);
        nvs_set_str(h, "pass", s_pass);
        nvs_set_str(h, "host_ip", s_host_ip);
        nvs_commit(h);
        nvs_close(h);
    }

    ESP_LOGI(TAG, "Saved Wi-Fi credentials to NVS: ssid='%s' host='%s'", s_ssid, s_host_ip);
    if (s_wifi_ready) {
        esp_wifi_disconnect();
        wifi_apply_sta_config();
        esp_wifi_connect();
    }
    return err;
}

esp_err_t wifi_link_update_host_ip(const char *host_ip)
{
    if (!host_ip || host_ip[0] == '\0') {
        return ESP_ERR_INVALID_ARG;
    }

    bool changed = false;
    portENTER_CRITICAL(&s_addr_mux);
    if (strncmp(s_host_ip, host_ip, sizeof(s_host_ip) - 1) != 0) {
        strncpy(s_host_ip, host_ip, sizeof(s_host_ip) - 1);
        s_host_ip[sizeof(s_host_ip) - 1] = '\0';
        changed = true;
    }
    portEXIT_CRITICAL(&s_addr_mux);

    if (!changed) {
        return ESP_OK;
    }

    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS_WIFI, NVS_READWRITE, &h);
    if (err == ESP_OK) {
        nvs_set_str(h, "host_ip", host_ip);
        nvs_commit(h);
        nvs_close(h);
    }
    s_force_hello = true;
    ESP_LOGI(TAG, "Updated host IP from PC: %s", host_ip);
    return err;
}

void wifi_link_force_reconnect(void)
{
    if (!s_wifi_ready || !s_has_creds) {
        return;
    }
    s_sta_connected = false;
    s_wifi_state = WIFI_ST_CONNECTING;
    s_last_disc_reason = 0;
    s_next_reconnect_us = 0;
    s_force_hello = true;
    esp_wifi_disconnect();
    wifi_apply_sta_config();
    esp_wifi_connect();
    ESP_LOGI(TAG, "Manual Wi-Fi reconnect requested");
}

void wifi_link_get_status(wifi_status_t *out)
{
    if (!out) {
        return;
    }
    memset(out, 0, sizeof(*out));
    portENTER_CRITICAL(&s_addr_mux);
    strncpy(out->ssid, s_ssid, sizeof(out->ssid) - 1);
    strncpy(out->sta_ip, s_sta_ip, sizeof(out->sta_ip) - 1);
    strncpy(out->host_ip, s_host_ip, sizeof(out->host_ip) - 1);
    portEXIT_CRITICAL(&s_addr_mux);
    out->state = s_wifi_state;
    out->last_reason = s_last_disc_reason;
    out->pc_online = wifi_link_is_pc_online();
}

bool wifi_link_has_credentials(void)
{
    return s_has_creds;
}

bool wifi_link_is_connected(void)
{
    return s_sta_connected;
}

bool wifi_link_is_pc_online(void)
{
    if (!s_sta_connected || !s_have_pc_addr || s_last_pc_rx_us == 0) {
        return false;
    }
    return (esp_timer_get_time() - s_last_pc_rx_us) < 12000000;
}

bool wifi_link_send_ctrl(const uint8_t *pkt, size_t len)
{
    if (!pkt || len == 0 || s_ctrl_sock < 0 || !wifi_link_is_pc_online()) {
        return false;
    }
    struct sockaddr_in dst;
    portENTER_CRITICAL(&s_addr_mux);
    dst = s_pc_addr;
    portEXIT_CRITICAL(&s_addr_mux);
    dst.sin_port = htons(WIFI_CTRL_PORT);

    int sent = sendto(s_ctrl_sock, pkt, len, 0, (struct sockaddr *)&dst, sizeof(dst));
    return sent == (int)len;
}

bool wifi_link_send_key_combo(uint8_t mod, uint8_t keycode, uint16_t pre_delay_ms)
{
    if (pre_delay_ms > 0) {
        vTaskDelay(pdMS_TO_TICKS(pre_delay_ms));
    }
    uint8_t pkt[3] = { CMD_KEY_COMBO, mod, keycode };
    return wifi_link_send_ctrl(pkt, sizeof(pkt));
}

void wifi_link_set_audio_streaming(bool enable)
{
    s_audio_streaming = enable;
}

void wifi_link_set_power_mode(wifi_power_mode_t mode)
{
    if (!s_wifi_ready || mode == s_pwr_mode) {
        return;
    }
    wifi_ps_type_t ps = WIFI_PS_NONE;
    if (mode == WIFI_PWR_LIGHT) {
        ps = WIFI_PS_MIN_MODEM;
    } else if (mode == WIFI_PWR_DEEP) {
        ps = WIFI_PS_MAX_MODEM;
    }
    if (esp_wifi_set_ps(ps) == ESP_OK) {
        s_pwr_mode = mode;
    }
}
