#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define WIFI_CTRL_PORT   18765
#define WIFI_AUDIO_PORT  18766

typedef enum {
    WIFI_PWR_ACTIVE = 0, /* Full speed, WIFI_PS_NONE (on USB or moving in hand) */
    WIFI_PWR_LIGHT  = 1, /* Table idle 20s+, WIFI_PS_MIN_MODEM */
    WIFI_PWR_DEEP   = 2, /* Table idle 60s+, WIFI_PS_MAX_MODEM */
} wifi_power_mode_t;

typedef enum {
    WIFI_ST_UNCONFIGURED = 0,
    WIFI_ST_CONNECTING   = 1,
    WIFI_ST_CONNECTED    = 2,
    WIFI_ST_NO_AP        = 3,
    WIFI_ST_AUTH_FAIL    = 4,
} wifi_conn_state_t;

typedef struct {
    wifi_conn_state_t state;
    uint8_t last_reason;
    bool pc_online;
    char ssid[33];
    char sta_ip[20];
    char host_ip[32];
} wifi_status_t;

esp_err_t wifi_link_init(void);
esp_err_t wifi_link_save_credentials(const char *ssid, const char *pass, const char *host_ip);
esp_err_t wifi_link_update_host_ip(const char *host_ip);
void wifi_link_force_reconnect(void);
void wifi_link_get_status(wifi_status_t *out);
void wifi_link_set_power_mode(wifi_power_mode_t mode);

bool wifi_link_has_credentials(void);
bool wifi_link_is_connected(void);
bool wifi_link_is_pc_online(void);

bool wifi_link_send_ctrl(const uint8_t *pkt, size_t len);
bool wifi_link_send_key_combo(uint8_t mod, uint8_t keycode, uint16_t pre_delay_ms);
void wifi_link_set_audio_streaming(bool enable);

#ifdef __cplusplus
}
#endif
