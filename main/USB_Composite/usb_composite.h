#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define DIAL_MAX_SLOTS  8
#define DIAL_NAME_MAX   24

/* Trackpad Inteligente (Magnetic-Snap) HID Vendor protocol: 0x20..0x2F */
#define CMD_TP_MODE             0x20
#define CMD_TP_FRAME            0x21
#define CMD_TP_GESTURE          0x22
#define CMD_TP_FEEDBACK         0x28

#define TP_FLAG_TOUCH_ACTIVE    (1U << 0)
#define TP_FLAG_DRAGGING        (1U << 1)
#define TP_FLAG_TWO_FINGER      (1U << 2)
#define TP_FLAG_FIRST_FRAME     (1U << 3)
#define TP_FLAG_LAST_FRAME      (1U << 4)
#define TP_FLAG_MANUAL_REQ      (1U << 5)

#define TP_GESTURE_TAP_LEFT     1
#define TP_GESTURE_TAP_RIGHT    2
#define TP_GESTURE_DOUBLE_TAP   3
#define TP_GESTURE_DRAG_START   4
#define TP_GESTURE_DRAG_END     5
#define TP_GESTURE_RELEASE_ALL  6

#define TP_CMODE_IDLE           0
#define TP_CMODE_MAGNETIC       1
#define TP_CMODE_MANUAL         2
#define TP_CMODE_DRAG           3
#define TP_CMODE_PINCH          4
#define TP_CMODE_SCROLL         5

/* Lector de Voz TTS HID Vendor protocol: 0x30..0x3F */
#define CMD_TTS_TOGGLE          0x30
#define CMD_TTS_STOP            0x31
#define CMD_TTS_PAUSE           0x32
#define CMD_TTS_SET_OUTPUT      0x33
#define CMD_TTS_SET_VOICE       0x34
#define CMD_TTS_STATE           0x38

#define TTS_STATE_IDLE          0
#define TTS_STATE_LOADING       1
#define TTS_STATE_PLAYING       2
#define TTS_STATE_PAUSED        3
#define TTS_STATE_ERROR         4

#define TTS_OUT_PC              0
#define TTS_OUT_ESP32           1
#define TTS_OUT_BOTH            2

typedef struct {
    uint8_t cursor_mode;
    uint8_t flags;
    uint8_t angle_deg_u8;
    uint8_t target_type;
    uint8_t pulse_seq;
    char label[DIAL_NAME_MAX];
} tp_feedback_t;

esp_err_t usb_composite_init(void);
bool usb_composite_send_combo(uint8_t modifier, uint8_t keycode);
bool usb_composite_send_combo_delayed(uint8_t modifier, uint8_t keycode, uint16_t pre_delay_ms);
bool usb_composite_send_select_slot(uint8_t slot, uint8_t mode);
bool usb_composite_send_switch_project(uint8_t dir);
bool usb_composite_send_stop_agent(void);
bool usb_composite_send_pair_request(void);
bool usb_composite_send_tts_cmd(uint8_t cmd, uint8_t arg);
uint8_t usb_composite_get_tts_state(void);
uint8_t usb_composite_get_tts_output_mode(void);
uint8_t usb_composite_get_tts_voice_idx(void);

/* Trackpad coalesced transport (separate from s_hid_queue) */
void usb_composite_tp_set_mode(bool active, uint8_t submode, uint8_t flags);
void usb_composite_tp_push_frame(uint8_t flags, uint8_t n_fingers,
                                 int16_t dx, int16_t dy,
                                 int8_t sx, int8_t sy, int16_t pinch,
                                 uint16_t x0, uint16_t y0,
                                 uint8_t speed_u8, uint8_t angle_q8);
void usb_composite_tp_push_gesture(uint8_t gesture_id, uint8_t arg0, uint8_t arg1);
bool usb_composite_tp_get_feedback(tp_feedback_t *out, uint32_t *last_seq);

bool usb_composite_is_mounted(void);
bool usb_composite_is_bridge_online(void);
bool usb_composite_is_mic_muted(void);
void usb_composite_set_mic_muted(bool muted);
void usb_composite_reboot_to_bootloader(void);

/* Persistent dial slot memory & PC sync state */
uint32_t usb_composite_get_sync_seq(void);
uint8_t usb_composite_get_slot_count(void);
uint8_t usb_composite_get_active_slot(void);
void usb_composite_set_local_slot(uint8_t slot);
void usb_composite_get_slot_name(uint8_t slot, char *out, size_t out_sz);
void usb_composite_get_section_name(char *out, size_t out_sz);
bool usb_composite_is_agent_working(void);
bool usb_composite_has_draft_text(void);

#ifdef __cplusplus
}
#endif
