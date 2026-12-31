#include "antigravity_ui.h"

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "driver/gpio.h"
#include "esp_log.h"
#include "lvgl.h"

#include "Display_SPD2010.h"
#include "PWR_Key.h"
#include "bat_adc.h"
#include "hid_shortcuts.h"
#include "mic_i2s.h"
#include "qmi8658_imu.h"
#include "spk_i2s.h"
#include "trackpad_ui.h"
#include "usb_composite.h"
#include "wifi_link.h"

#define BOOT_BTN_GPIO       GPIO_NUM_0

static const char *TAG = "agy_ui";

#define SCREEN_CENTER_X     206
#define SCREEN_CENTER_Y     206
#define REC_CENTER_Y        208
#define DIAL_INNER_RADIUS   152.0f
#define DIAL_DOT_RADIUS     196.0f

#define SCROLL_WHEEL_X      34
#define SCROLL_WHEEL_Y      138
#define SCROLL_WHEEL_W      68
#define SCROLL_WHEEL_H      140
#define SCROLL_THUMB_MIN_Y  28
#define SCROLL_THUMB_MID_Y  61
#define SCROLL_THUMB_MAX_Y  94
#define SCROLL_STEP_PX      18

#define EQ_BAR_COUNT        5
#define EQ_BAR_W            7
#define EQ_BAR_STEP         13

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* Colors (Dark modern circular console palette) */
#define COL_BG              lv_color_hex(0x0B0F19)
#define COL_RING_TRACK      lv_color_hex(0x1E293B)
#define COL_WAVE_TRACK      lv_color_hex(0x162033)
#define COL_WHEEL_BG        lv_color_hex(0x131B2E)
#define COL_WHEEL_GROOVE    lv_color_hex(0x273449)
#define COL_CYAN            lv_color_hex(0x38BDF8)
#define COL_CYAN_DARK       lv_color_hex(0x1E3A5F)
#define COL_RED             lv_color_hex(0xDC2626)
#define COL_RED_WAVE        lv_color_hex(0xEF4444)
#define COL_RED_LIGHT       lv_color_hex(0xFCA5A5)
#define COL_RED_DARK        lv_color_hex(0x7F1D1D)
#define COL_ORANGE          lv_color_hex(0xF97316)
#define COL_YELLOW          lv_color_hex(0xFACC15)
#define COL_AMBER           lv_color_hex(0xB45309)
#define COL_AMBER_BTN       lv_color_hex(0xD97706)
#define COL_AMBER_LIGHT     lv_color_hex(0xFCD34D)
#define COL_GREEN           lv_color_hex(0x059669)
#define COL_GREEN_LIGHT     lv_color_hex(0x34D399)
#define COL_SLATE           lv_color_hex(0x1E293B)
#define COL_SLATE_BORDER    lv_color_hex(0x334155)
#define COL_TEXT_MAIN       lv_color_hex(0xF8FAFC)
#define COL_TEXT_DIM        lv_color_hex(0x94A3B8)

typedef enum {
    REC_IDLE = 0,
    REC_ACTIVE,
    REC_PAUSED,
} rec_state_t;

/* UI State */
static rec_state_t s_rec_state = REC_IDLE;
static bool s_rec_long_fired = false;
static bool s_local_has_draft = false;
static uint32_t s_send_hide_grace = 0;
static bool s_prev_pc_has_draft = false;
static bool s_dial_win_mode = false; /* false: CHATS, true: MONITOR */
static bool s_mode_long_fired = false;
static bool s_stop_long_fired = false;
static bool s_tts_long_fired = false;
static uint8_t s_last_tts_state = TTS_STATE_IDLE;
static bool s_usb_long_fired = false;
static uint8_t s_cur_backlight = 85;

/* Relative rotary slide dial state (drag anywhere along rim) */
static bool s_dial_touch_active = false;
static bool s_dial_engaged = false;
static bool s_top_tap_candidate = false;
static float s_dial_last_deg = 0.0f;
static float s_dial_moved_deg = 0.0f;
static uint8_t s_slot_count = 6;
static uint8_t s_current_slot = 0;
static uint8_t s_dial_preview_slot = 0;
static float s_dial_drag_deg = 0.0f;
static uint32_t s_last_sync_seq = 0;

/* Left side scroll wheel state */
static bool s_scroll_dragging = false;
static bool s_scroll_moved = false;
static int16_t s_scroll_last_y = 0;
static int16_t s_scroll_accum_y = 0;
static int16_t s_scroll_thumb_y = SCROLL_THUMB_MID_Y;

/* Audio wave animation state */
static float s_wave_phase = 0.0f;
static float s_wave_outer_lvl = 0.0f;

/* Widgets */
static lv_obj_t *s_console_layer = NULL;
static lv_obj_t *s_dial_arc = NULL;
static lv_obj_t *s_slot_dots[DIAL_MAX_SLOTS] = {0};
static lv_obj_t *s_rec_wave_outer = NULL;
static lv_obj_t *s_rec_wave_arc = NULL;
static lv_obj_t *s_status_pill = NULL;
static lv_obj_t *s_status_lbl = NULL;
static lv_obj_t *s_btn_mode = NULL;
static lv_obj_t *s_lbl_mode = NULL;
static lv_obj_t *s_toast_lbl = NULL;
static lv_obj_t *s_scroll_wheel = NULL;
static lv_obj_t *s_scroll_thumb = NULL;
static lv_obj_t *s_btn_rec = NULL;
static lv_obj_t *s_lbl_rec_icon = NULL;
static lv_obj_t *s_lbl_rec_text = NULL;
static lv_obj_t *s_eq_bars[EQ_BAR_COUNT] = {0};
static lv_obj_t *s_btn_send = NULL;
static lv_obj_t *s_btn_tts = NULL;
static lv_obj_t *s_lbl_tts_icon = NULL;
static lv_obj_t *s_btn_stop = NULL;
static lv_obj_t *s_lbl_hint = NULL;

/* Wi-Fi settings & laptop pairing overlay */
static lv_obj_t *s_wifi_panel = NULL;
static lv_obj_t *s_wifi_lbl_state = NULL;
static lv_obj_t *s_wifi_lbl_ssid = NULL;
static lv_obj_t *s_wifi_lbl_pc = NULL;
static lv_obj_t *s_wifi_lbl_bat = NULL;
static lv_obj_t *s_wifi_lbl_msg = NULL;
static uint8_t s_wifi_ui_div = 0;

/* Expanded press-and-hold speaker volume ring overlay */
static lv_obj_t *s_vol_overlay = NULL;
static lv_obj_t *s_vol_arc = NULL;
static lv_obj_t *s_vol_center_btn = NULL;
static lv_obj_t *s_vol_icon_lbl = NULL;
static lv_obj_t *s_vol_pct_lbl = NULL;
static lv_timer_t *s_vol_auto_timer = NULL;
static bool s_vol_hold_active = false;
static bool s_vol_hold_moved = false;
static int16_t s_vol_last_x = 0;
static int16_t s_vol_last_y = 0;
static float s_vol_accum_f = 0.0f;
static uint8_t s_vol_prev_nonzero = 80;

static void update_wifi_panel(void);
static void open_wifi_panel(void);
static void update_volume_ui(void);
static void show_volume_overlay(bool pause_timer);
static void hide_volume_overlay(void);
static void apply_press_feedback(lv_obj_t *btn);

static lv_timer_t *s_toast_timer = NULL;
static lv_timer_t *s_refresh_timer = NULL;
static uint32_t s_send_flash_ticks = 0;

static void reboot_timer_cb(lv_timer_t *timer);

static void set_ui_backlight(uint8_t val)
{
    if (val != s_cur_backlight) {
        s_cur_backlight = val;
        Set_Backlight(val);
    }
}

static void toast_hide_cb(lv_timer_t *timer)
{
    (void)timer;
    if (s_toast_lbl) {
        lv_label_set_text(s_toast_lbl, "LISTO");
        lv_obj_set_style_text_color(s_toast_lbl, COL_TEXT_DIM, 0);
    }
    if (s_toast_timer) {
        lv_timer_pause(s_toast_timer);
    }
}

static void show_toast(const char *msg, lv_color_t color)
{
    if (!s_toast_lbl) {
        return;
    }
    lv_label_set_text(s_toast_lbl, msg);
    lv_obj_set_style_text_color(s_toast_lbl, color, 0);
    lv_obj_move_foreground(s_toast_lbl);
    if (s_toast_timer) {
        lv_timer_reset(s_toast_timer);
        lv_timer_resume(s_toast_timer);
    }
}

static void format_slot_title(uint8_t slot, char *out, size_t out_sz)
{
    char raw[DIAL_NAME_MAX] = {0};
    usb_composite_get_slot_name(slot, raw, sizeof(raw));
    snprintf(out, out_sz, "%u: %s", (unsigned)(slot + 1), raw);
}

static void update_dial_visuals(void)
{
    if (s_slot_count < 1) s_slot_count = 1;
    if (s_slot_count > DIAL_MAX_SLOTS) s_slot_count = DIAL_MAX_SLOTS;
    if (s_current_slot >= s_slot_count) s_current_slot = 0;
    if (s_dial_preview_slot >= s_slot_count) s_dial_preview_slot = s_current_slot;

    uint8_t shown = s_dial_engaged ? s_dial_preview_slot : s_current_slot;
    float sector_deg = 360.0f / (float)s_slot_count;
    float arc_span = sector_deg * 0.72f;
    if (arc_span > 52.0f) arc_span = 52.0f;
    if (arc_span < 22.0f) arc_span = 22.0f;

    /* Slot 0 is centered at 12 o'clock (LVGL angle 270 deg), clockwise */
    float center_lvgl_deg = s_dial_engaged
        ? (270.0f + s_dial_drag_deg)
        : (270.0f + (float)s_current_slot * sector_deg);
    float rot_deg = center_lvgl_deg - arc_span * 0.5f;
    while (rot_deg >= 360.0f) rot_deg -= 360.0f;
    while (rot_deg < 0.0f) rot_deg += 360.0f;

    if (s_dial_arc) {
        lv_arc_set_angles(s_dial_arc, 0, (uint16_t)arc_span);
        lv_arc_set_rotation(s_dial_arc, (uint16_t)rot_deg);
        lv_color_t arc_col = s_dial_engaged ? COL_TEXT_MAIN : (s_dial_win_mode ? COL_AMBER_LIGHT : COL_CYAN);
        lv_obj_set_style_arc_color(s_dial_arc, arc_col, LV_PART_INDICATOR);
    }

    /* Update fixed perimeter dot markers for every slot */
    for (uint8_t i = 0; i < DIAL_MAX_SLOTS; i++) {
        if (!s_slot_dots[i]) continue;
        if (i >= s_slot_count) {
            lv_obj_add_flag(s_slot_dots[i], LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        lv_obj_clear_flag(s_slot_dots[i], LV_OBJ_FLAG_HIDDEN);

        float rad = (((float)i * sector_deg) - 90.0f) * ((float)M_PI / 180.0f);
        int16_t dot_sz = (i == shown) ? (s_dial_engaged ? 10 : 9) : 5;
        int16_t dx = (int16_t)(SCREEN_CENTER_X + DIAL_DOT_RADIUS * cosf(rad)) - dot_sz / 2;
        int16_t dy = (int16_t)(SCREEN_CENTER_Y + DIAL_DOT_RADIUS * sinf(rad)) - dot_sz / 2;
        lv_obj_set_size(s_slot_dots[i], dot_sz, dot_sz);
        lv_obj_set_pos(s_slot_dots[i], dx, dy);
        lv_obj_set_style_radius(s_slot_dots[i], LV_RADIUS_CIRCLE, 0);
        lv_color_t dot_col = lv_color_hex(0x475569);
        if (i == shown) {
            dot_col = s_dial_engaged ? COL_TEXT_MAIN : (s_dial_win_mode ? COL_AMBER_LIGHT : COL_CYAN);
        }
        lv_obj_set_style_bg_color(s_slot_dots[i], dot_col, 0);
    }

    /* Update top chat-title pill with beginning of active (or previewed) chat name */
    if (s_lbl_mode && s_btn_mode) {
        char title[DIAL_NAME_MAX + 8];
        format_slot_title(shown, title, sizeof(title));
        lv_label_set_text(s_lbl_mode, title);
        lv_obj_set_style_text_color(s_lbl_mode, s_dial_win_mode ? COL_AMBER_LIGHT : COL_CYAN, 0);
        lv_obj_set_style_border_color(s_btn_mode, s_dial_win_mode ? COL_AMBER_BTN : COL_SLATE_BORDER, 0);
    }

    if (s_lbl_hint) {
        if (s_dial_win_mode) {
            lv_label_set_text(s_lbl_hint, "MODO: MONITOR");
        } else {
            char sec[DIAL_NAME_MAX] = {0};
            usb_composite_get_section_name(sec, sizeof(sec));
            lv_label_set_text(s_lbl_hint, sec);
        }
    }
}

static void select_chat_slot(uint8_t target, bool send_to_pc)
{
    if (s_slot_count < 1) return;
    target %= s_slot_count;

    uint8_t prev = s_current_slot;
    s_current_slot = target;
    usb_composite_set_local_slot(target);
    update_dial_visuals();

    char title[DIAL_NAME_MAX + 8];
    format_slot_title(target, title, sizeof(title));
    show_toast(title, s_dial_win_mode ? COL_AMBER_LIGHT : COL_CYAN);

    if (!send_to_pc) {
        return;
    }

    if (usb_composite_is_bridge_online()) {
        usb_composite_send_select_slot(target, s_dial_win_mode ? 1 : 0);
        ESP_LOGI(TAG, "Select slot %u via PC bridge (%s)", target, title);
    } else if (target != prev) {
        /* Fallback when PC bridge is offline: send exact shortest-path keyboard steps */
        int diff = (int)target - (int)prev;
        int half = (int)s_slot_count / 2;
        if (diff > half) diff -= (int)s_slot_count;
        if (diff < -half) diff += (int)s_slot_count;

        int steps = (diff < 0) ? -diff : diff;
        if (steps > 4) steps = 4; /* Guard against flooding HID queue */
        for (int i = 0; i < steps; i++) {
            if (diff > 0) {
                if (s_dial_win_mode) {
                    usb_composite_send_combo_delayed(AGY_KEY_WIN_NEXT_MOD, AGY_KEY_WIN_NEXT_CODE, i * 60);
                } else {
                    usb_composite_send_combo_delayed(AGY_KEY_CHAT_NEXT_MOD, AGY_KEY_CHAT_NEXT_CODE, i * 60);
                }
            } else {
                if (s_dial_win_mode) {
                    usb_composite_send_combo_delayed(AGY_KEY_WIN_PREV_MOD, AGY_KEY_WIN_PREV_CODE, i * 60);
                } else {
                    usb_composite_send_combo_delayed(AGY_KEY_CHAT_PREV_MOD, AGY_KEY_CHAT_PREV_CODE, i * 60);
                }
            }
        }
        ESP_LOGI(TAG, "Select slot %u via HID fallback (diff=%d)", target, diff);
    }
}

static void set_eq_bars_visible(bool visible)
{
    for (int i = 0; i < EQ_BAR_COUNT; i++) {
        if (!s_eq_bars[i]) continue;
        if (visible) {
            lv_obj_clear_flag(s_eq_bars[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(s_eq_bars[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
}

static void update_visual_states(void)
{
    if (s_rec_state == REC_ACTIVE) {
        lv_obj_set_style_bg_color(s_btn_rec, COL_RED, 0);
        lv_obj_set_style_border_color(s_btn_rec, COL_RED_LIGHT, 0);
        lv_obj_set_style_border_width(s_btn_rec, 3, 0);
        lv_obj_add_flag(s_lbl_rec_icon, LV_OBJ_FLAG_HIDDEN);
        set_eq_bars_visible(true);
        lv_label_set_text(s_lbl_rec_text, "GRABANDO");
    } else if (s_rec_state == REC_PAUSED) {
        lv_obj_set_style_bg_color(s_btn_rec, COL_AMBER, 0);
        lv_obj_set_style_border_color(s_btn_rec, COL_AMBER_LIGHT, 0);
        lv_obj_set_style_border_width(s_btn_rec, 3, 0);
        set_eq_bars_visible(false);
        lv_obj_clear_flag(s_lbl_rec_icon, LV_OBJ_FLAG_HIDDEN);
        lv_label_set_text(s_lbl_rec_icon, LV_SYMBOL_PAUSE);
        lv_label_set_text(s_lbl_rec_text, "EN PAUSA");
    } else {
        lv_obj_set_style_bg_color(s_btn_rec, COL_CYAN_DARK, 0);
        lv_obj_set_style_border_color(s_btn_rec, COL_CYAN, 0);
        lv_obj_set_style_border_width(s_btn_rec, 3, 0);
        set_eq_bars_visible(false);
        lv_obj_clear_flag(s_lbl_rec_icon, LV_OBJ_FLAG_HIDDEN);
        lv_label_set_text(s_lbl_rec_icon, LV_SYMBOL_AUDIO);
        lv_label_set_text(s_lbl_rec_text, "GRABAR");
    }
    wifi_link_set_audio_streaming(s_rec_state == REC_ACTIVE);
}

static void update_contextual_buttons(void)
{
    static int8_t last_show_stop = -1;
    static int8_t last_show_send = -1;

    bool show_stop = usb_composite_is_agent_working();
    bool pc_has_text = (s_send_hide_grace == 0) && usb_composite_has_draft_text();
    bool show_send = (s_rec_state == REC_ACTIVE) || (s_rec_state == REC_PAUSED) || s_local_has_draft || pc_has_text;

    if (s_btn_stop && (int8_t)show_stop != last_show_stop) {
        last_show_stop = (int8_t)show_stop;
        if (show_stop) {
            lv_obj_clear_flag(s_btn_stop, LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(s_btn_stop, LV_OBJ_FLAG_HIDDEN);
        }
    }

    if (s_btn_send && (int8_t)show_send != last_show_send) {
        last_show_send = (int8_t)show_send;
        if (show_send) {
            lv_obj_clear_flag(s_btn_send, LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(s_btn_send, LV_OBJ_FLAG_HIDDEN);
        }
    }
}

static void update_tts_button_visuals(uint8_t st, bool show_feedback_toast)
{
    if (!s_btn_tts || !s_lbl_tts_icon) {
        return;
    }
    if (st == TTS_STATE_LOADING) {
        lv_obj_set_style_bg_color(s_btn_tts, COL_SLATE, 0);
        lv_obj_set_style_border_color(s_btn_tts, COL_AMBER_LIGHT, 0);
        lv_label_set_text(s_lbl_tts_icon, LV_SYMBOL_VOLUME_MAX);
        lv_obj_set_style_text_color(s_lbl_tts_icon, COL_AMBER_LIGHT, 0);
        if (show_feedback_toast) {
            show_toast("RESUMIENDO...", COL_AMBER_LIGHT);
        }
    } else if (st == TTS_STATE_PLAYING) {
        lv_obj_set_style_bg_color(s_btn_tts, COL_CYAN_DARK, 0);
        lv_obj_set_style_border_color(s_btn_tts, COL_CYAN, 0);
        lv_label_set_text(s_lbl_tts_icon, LV_SYMBOL_STOP);
        lv_obj_set_style_text_color(s_lbl_tts_icon, COL_TEXT_MAIN, 0);
        if (show_feedback_toast) {
            show_toast("LEYENDO...", COL_CYAN);
        }
    } else if (st == TTS_STATE_PAUSED) {
        lv_obj_set_style_bg_color(s_btn_tts, COL_AMBER, 0);
        lv_obj_set_style_border_color(s_btn_tts, COL_AMBER_LIGHT, 0);
        lv_label_set_text(s_lbl_tts_icon, LV_SYMBOL_PLAY);
        lv_obj_set_style_text_color(s_lbl_tts_icon, COL_TEXT_MAIN, 0);
        if (show_feedback_toast) {
            show_toast("LECTURA EN PAUSA", COL_AMBER_LIGHT);
        }
    } else if (st == TTS_STATE_ERROR) {
        lv_obj_set_style_bg_color(s_btn_tts, COL_SLATE, 0);
        lv_obj_set_style_border_color(s_btn_tts, COL_RED_LIGHT, 0);
        lv_label_set_text(s_lbl_tts_icon, LV_SYMBOL_VOLUME_MAX);
        lv_obj_set_style_text_color(s_lbl_tts_icon, COL_RED_LIGHT, 0);
        if (show_feedback_toast) {
            show_toast("SIN RESPUESTA", COL_RED_LIGHT);
        }
    } else {
        lv_obj_set_style_bg_color(s_btn_tts, COL_SLATE, 0);
        lv_obj_set_style_border_color(s_btn_tts, COL_SLATE_BORDER, 0);
        lv_label_set_text(s_lbl_tts_icon, LV_SYMBOL_VOLUME_MAX);
        lv_obj_set_style_text_color(s_lbl_tts_icon, COL_CYAN, 0);
    }
}

static void refresh_timer_cb(lv_timer_t *timer)
{
    (void)timer;
    static int8_t last_conn_state = -1;
    static int16_t last_bat_pct = -1;
    static const float bar_weights[EQ_BAR_COUNT] = { 0.55f, 0.85f, 1.00f, 0.80f, 0.50f };
    static const float bar_phases[EQ_BAR_COUNT]  = { 0.0f,  1.2f,  2.3f,  3.5f,  4.7f  };

    /* Sync slot names, active position, and section name pushed from PC bridge */
    uint32_t seq = usb_composite_get_sync_seq();
    if (seq != s_last_sync_seq) {
        s_last_sync_seq = seq;
        s_slot_count = usb_composite_get_slot_count();
        if (!s_dial_engaged) {
            s_current_slot = usb_composite_get_active_slot();
        }
        update_dial_visuals();
    }

    /* Update contextual visibility of PARAR and ENVIAR */
    trackpad_ui_sync_mic_state(s_rec_state == REC_ACTIVE, s_rec_state == REC_PAUSED);
    if (s_send_hide_grace > 0) {
        s_send_hide_grace--;
    }
    bool cur_pc_draft = usb_composite_has_draft_text();
    if (s_rec_state == REC_IDLE && s_prev_pc_has_draft && !cur_pc_draft) {
        s_local_has_draft = false;
    }
    s_prev_pc_has_draft = cur_pc_draft;
    update_contextual_buttons();

    uint8_t tts_st = usb_composite_get_tts_state();
    if (tts_st != s_last_tts_state) {
        s_last_tts_state = tts_st;
        update_tts_button_visuals(tts_st, true);
    }

    /* Update live Wi-Fi settings panel while visible */
    if (s_wifi_panel && !lv_obj_has_flag(s_wifi_panel, LV_OBJ_FLAG_HIDDEN)) {
        s_wifi_ui_div++;
        if (s_wifi_ui_div >= 5) {
            s_wifi_ui_div = 0;
            update_wifi_panel();
        }
    }

    /* Update USB/Wi-Fi + battery status pill only when state changes */
    if (pwr_key_is_shutting_down()) {
        return;
    }
    if (pwr_key_consume_wake_event()) {
        lv_disp_trig_activity(NULL);
        set_ui_backlight(85);
    }

    bool usb_mounted = usb_composite_is_mounted();
    bool wifi_conn = wifi_link_is_connected();
    bool pc_online = usb_composite_is_bridge_online();
    if (!s_usb_long_fired && s_status_lbl && s_status_pill) {
        uint8_t bat = bat_adc_get_percent();
        int8_t conn_state = 4; /* OFF */
        if (usb_mounted && pc_online) conn_state = 0;      /* USB + SYNC */
        else if (usb_mounted) conn_state = 1;              /* USB only */
        else if (wifi_conn && pc_online) conn_state = 2;   /* Wi-Fi + SYNC */
        else if (wifi_conn) conn_state = 3;                /* Wi-Fi searching PC */

        if (conn_state != last_conn_state || (int16_t)bat != last_bat_pct) {
            last_conn_state = conn_state;
            last_bat_pct = (int16_t)bat;
            char st_buf[32];
            if (conn_state == 0) {
                snprintf(st_buf, sizeof(st_buf), LV_SYMBOL_USB " SYNC - %u%%", (unsigned)bat);
                lv_obj_set_style_text_color(s_status_lbl, COL_GREEN_LIGHT, 0);
                lv_obj_set_style_border_color(s_status_pill, COL_GREEN, 0);
            } else if (conn_state == 1) {
                snprintf(st_buf, sizeof(st_buf), LV_SYMBOL_USB " USB - %u%%", (unsigned)bat);
                lv_obj_set_style_text_color(s_status_lbl, COL_CYAN, 0);
                lv_obj_set_style_border_color(s_status_pill, COL_CYAN, 0);
            } else if (conn_state == 2) {
                snprintf(st_buf, sizeof(st_buf), LV_SYMBOL_WIFI " WIFI - %u%%", (unsigned)bat);
                lv_obj_set_style_text_color(s_status_lbl, COL_GREEN_LIGHT, 0);
                lv_obj_set_style_border_color(s_status_pill, COL_GREEN, 0);
            } else if (conn_state == 3) {
                snprintf(st_buf, sizeof(st_buf), LV_SYMBOL_WIFI " BUSC - %u%%", (unsigned)bat);
                lv_obj_set_style_text_color(s_status_lbl, COL_AMBER_LIGHT, 0);
                lv_obj_set_style_border_color(s_status_pill, COL_AMBER_BTN, 0);
            } else {
                snprintf(st_buf, sizeof(st_buf), LV_SYMBOL_WARNING " OFF - %u%%", (unsigned)bat);
                lv_obj_set_style_text_color(s_status_lbl, COL_RED_LIGHT, 0);
                lv_obj_set_style_border_color(s_status_pill, COL_RED, 0);
            }
            lv_label_set_text(s_status_lbl, st_buf);
        }
    }

    /* Motion-aware Wi-Fi & screen power saving:
     * Full Wi-Fi + bright screen on USB, while recording, or whenever moved in hand.
     * Power saving kicks in only after resting still on a table. */
    static uint8_t imu_div = 0;
    static bool imu_have_prev = false;
    static qmi8658_sample_t imu_prev = {0};

    if (!usb_mounted && qmi8658_imu_is_ready()) {
        imu_div++;
        if (imu_div >= 5) { /* every 250ms */
            imu_div = 0;
            qmi8658_sample_t imu_cur = {0};
            if (qmi8658_imu_read(&imu_cur)) {
                if (imu_have_prev) {
                    float d_acc = fabsf(imu_cur.ax_g - imu_prev.ax_g)
                                + fabsf(imu_cur.ay_g - imu_prev.ay_g)
                                + fabsf(imu_cur.az_g - imu_prev.az_g);
                    float d_gyro = fabsf(imu_cur.gx_dps - imu_prev.gx_dps)
                                 + fabsf(imu_cur.gy_dps - imu_prev.gy_dps)
                                 + fabsf(imu_cur.gz_dps - imu_prev.gz_dps);
                    if (d_acc > 0.06f || d_gyro > 12.0f) {
                        lv_disp_trig_activity(NULL);
                    }
                }
                imu_prev = imu_cur;
                imu_have_prev = true;
            }
        }
    } else {
        imu_have_prev = false;
        imu_div = 0;
    }

    bool vol_open = (s_vol_overlay && !lv_obj_has_flag(s_vol_overlay, LV_OBJ_FLAG_HIDDEN));
    if (usb_mounted || s_rec_state == REC_ACTIVE || vol_open ||
        s_last_tts_state == TTS_STATE_LOADING || s_last_tts_state == TTS_STATE_PLAYING) {
        set_ui_backlight(85);
        wifi_link_set_power_mode(WIFI_PWR_ACTIVE);
    } else {
        uint32_t idle_ms = lv_disp_get_inactive_time(NULL);
        if (idle_ms >= 60000) {
            set_ui_backlight(0);
            wifi_link_set_power_mode(WIFI_PWR_DEEP);
        } else if (idle_ms >= 20000) {
            set_ui_backlight(18);
            wifi_link_set_power_mode(WIFI_PWR_LIGHT);
        } else {
            set_ui_backlight(85);
            wifi_link_set_power_mode(WIFI_PWR_ACTIVE);
        }
    }

    /* Dual 360° audio wave rings + inner equalizer bars */
    if (s_rec_wave_arc && s_rec_wave_outer) {
        uint8_t raw_lvl = mic_i2s_get_level_pct();
        if (s_rec_state == REC_ACTIVE) {
            s_wave_phase += 0.42f;
            float ripple = 5.0f * sinf(s_wave_phase);
            int primary = (int)raw_lvl + (raw_lvl > 8 ? (int)ripple : 0);
            if (primary < 8) primary = 8;
            if (primary > 100) primary = 100;

            float target_outer = (float)primary * 0.90f + 8.0f * (0.5f + 0.5f * sinf(s_wave_phase * 0.7f));
            if (target_outer > s_wave_outer_lvl) {
                s_wave_outer_lvl = 0.70f * target_outer + 0.30f * s_wave_outer_lvl;
            } else {
                s_wave_outer_lvl = 0.80f * s_wave_outer_lvl + 0.20f * target_outer;
            }
            int outer = (int)s_wave_outer_lvl;
            if (outer < 0) outer = 0;
            if (outer > 100) outer = 100;

            lv_color_t wave_col = (primary > 72) ? COL_YELLOW : (primary > 42 ? COL_ORANGE : COL_RED_WAVE);
            lv_obj_set_style_arc_color(s_rec_wave_arc, wave_col, LV_PART_INDICATOR);
            lv_obj_set_style_arc_opa(s_rec_wave_arc, LV_OPA_COVER, LV_PART_INDICATOR);
            lv_arc_set_value(s_rec_wave_arc, primary);

            lv_obj_set_style_arc_color(s_rec_wave_outer, wave_col, LV_PART_INDICATOR);
            lv_obj_set_style_arc_opa(s_rec_wave_outer, LV_OPA_50, LV_PART_INDICATOR);
            lv_arc_set_value(s_rec_wave_outer, outer);

            /* Animate 5 vertical equalizer bars inside GRABAR button */
            float base_norm = (float)raw_lvl / 100.0f;
            if (base_norm < 0.16f) base_norm = 0.16f;
            for (int i = 0; i < EQ_BAR_COUNT; i++) {
                if (!s_eq_bars[i]) continue;
                float osc = 0.72f + 0.28f * sinf(s_wave_phase * 1.35f + bar_phases[i]);
                int h = 8 + (int)(26.0f * base_norm * bar_weights[i] * osc);
                if (h < 8) h = 8;
                if (h > 34) h = 34;
                lv_obj_set_height(s_eq_bars[i], h);
                lv_obj_align(s_eq_bars[i], LV_ALIGN_CENTER, (i - 2) * EQ_BAR_STEP, -14);
                lv_obj_set_style_bg_color(s_eq_bars[i], h > 27 ? lv_color_hex(0xFEF08A) : COL_TEXT_MAIN, 0);
            }
        } else if (s_rec_state == REC_PAUSED) {
            s_wave_outer_lvl = 0.0f;
            lv_obj_set_style_arc_color(s_rec_wave_arc, COL_AMBER_LIGHT, LV_PART_INDICATOR);
            lv_obj_set_style_arc_opa(s_rec_wave_arc, LV_OPA_90, LV_PART_INDICATOR);
            lv_arc_set_value(s_rec_wave_arc, 25);

            lv_obj_set_style_arc_opa(s_rec_wave_outer, LV_OPA_20, LV_PART_INDICATOR);
            lv_arc_set_value(s_rec_wave_outer, 0);
        } else {
            int idle_val = (raw_lvl > 15) ? (raw_lvl / 2) : 0;
            s_wave_outer_lvl *= 0.7f;
            lv_obj_set_style_arc_color(s_rec_wave_arc, COL_CYAN, LV_PART_INDICATOR);
            lv_obj_set_style_arc_opa(s_rec_wave_arc, LV_OPA_50, LV_PART_INDICATOR);
            lv_arc_set_value(s_rec_wave_arc, idle_val);

            lv_obj_set_style_arc_opa(s_rec_wave_outer, LV_OPA_TRANSP, LV_PART_INDICATOR);
            lv_arc_set_value(s_rec_wave_outer, 0);
        }
    }

    /* Restore send button brightness after flash pulse */
    if (s_send_flash_ticks > 0) {
        s_send_flash_ticks--;
        if (s_send_flash_ticks == 0 && s_btn_send) {
            lv_obj_set_style_bg_color(s_btn_send, COL_GREEN, 0);
            lv_obj_set_style_border_color(s_btn_send, COL_GREEN_LIGHT, 0);
        }
    }
}

static void on_scroll_wheel_event(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    lv_indev_t *indev = lv_indev_get_act();
    if (!indev) {
        return;
    }

    lv_point_t pt;
    lv_indev_get_point(indev, &pt);

    if (code == LV_EVENT_PRESSED) {
        s_scroll_dragging = true;
        s_scroll_moved = false;
        s_scroll_last_y = pt.y;
        s_scroll_accum_y = 0;
        lv_obj_set_style_border_color(s_scroll_wheel, COL_CYAN, 0);
    } else if (code == LV_EVENT_PRESSING && s_scroll_dragging) {
        int16_t dy = pt.y - s_scroll_last_y;
        s_scroll_last_y = pt.y;
        s_scroll_accum_y += dy;

        s_scroll_thumb_y += dy;
        if (s_scroll_thumb_y < SCROLL_THUMB_MIN_Y) s_scroll_thumb_y = SCROLL_THUMB_MIN_Y;
        if (s_scroll_thumb_y > SCROLL_THUMB_MAX_Y) s_scroll_thumb_y = SCROLL_THUMB_MAX_Y;
        lv_obj_set_y(s_scroll_thumb, s_scroll_thumb_y);

        while (s_scroll_accum_y <= -SCROLL_STEP_PX) {
            s_scroll_accum_y += SCROLL_STEP_PX;
            s_scroll_moved = true;
            usb_composite_send_combo(AGY_KEY_SCROLL_UP_MOD, AGY_KEY_SCROLL_UP_CODE);
            show_toast("SUBIR CHAT " LV_SYMBOL_UP, COL_CYAN);
            ESP_LOGI(TAG, "Scroll wheel UP -> PageUp");
        }
        while (s_scroll_accum_y >= SCROLL_STEP_PX) {
            s_scroll_accum_y -= SCROLL_STEP_PX;
            s_scroll_moved = true;
            usb_composite_send_combo(AGY_KEY_SCROLL_DN_MOD, AGY_KEY_SCROLL_DN_CODE);
            show_toast("BAJAR CHAT " LV_SYMBOL_DOWN, COL_CYAN);
            ESP_LOGI(TAG, "Scroll wheel DOWN -> PageDown");
        }
    } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
        s_scroll_dragging = false;
        s_scroll_thumb_y = SCROLL_THUMB_MID_Y;
        lv_obj_set_y(s_scroll_thumb, s_scroll_thumb_y);
        lv_obj_set_style_border_color(s_scroll_wheel, COL_SLATE_BORDER, 0);

        if (code == LV_EVENT_RELEASED && !s_scroll_moved) {
            if (pt.y < (SCROLL_WHEEL_Y + SCROLL_WHEEL_H / 2)) {
                usb_composite_send_combo(AGY_KEY_SCROLL_UP_MOD, AGY_KEY_SCROLL_UP_CODE);
                show_toast("SUBIR CHAT " LV_SYMBOL_UP, COL_CYAN);
                ESP_LOGI(TAG, "Scroll tap UP -> PageUp");
            } else {
                usb_composite_send_combo(AGY_KEY_SCROLL_DN_MOD, AGY_KEY_SCROLL_DN_CODE);
                show_toast("BAJAR CHAT " LV_SYMBOL_DOWN, COL_CYAN);
                ESP_LOGI(TAG, "Scroll tap DOWN -> PageDown");
            }
        }
    }
}

static float wrap360(float deg)
{
    while (deg < 0.0f) deg += 360.0f;
    while (deg >= 360.0f) deg -= 360.0f;
    return deg;
}

static float point_to_clock_deg(float dx, float dy)
{
    /* Clockwise degrees where 0 deg = 12 o'clock (top) */
    return wrap360(atan2f(dy, dx) * (180.0f / (float)M_PI) + 90.0f);
}

static uint8_t deg_to_slot(float deg)
{
    float d = wrap360(deg);
    float sector = 360.0f / (float)s_slot_count;
    int idx = (int)floorf((d + sector * 0.5f) / sector);
    idx %= (int)s_slot_count;
    if (idx < 0) idx += (int)s_slot_count;
    return (uint8_t)idx;
}

static void on_dial_event(lv_event_t *e)
{
    if (trackpad_ui_is_capturing_touch()) {
        s_dial_touch_active = false;
        s_dial_engaged = false;
        s_top_tap_candidate = false;
        update_dial_visuals();
        return;
    }
    lv_event_code_t code = lv_event_get_code(e);
    lv_indev_t *indev = lv_indev_get_act();
    if (!indev) {
        return;
    }

    lv_point_t pt;
    lv_indev_get_point(indev, &pt);
    float dx = (float)pt.x - SCREEN_CENTER_X;
    float dy = (float)pt.y - SCREEN_CENTER_Y;
    float r = sqrtf(dx * dx + dy * dy);

    if (code == LV_EVENT_PRESSED) {
        s_top_tap_candidate = (pt.y <= 60 && pt.x >= 96 && pt.x <= 316);
        if (r >= DIAL_INNER_RADIUS) {
            s_dial_touch_active = true;
            s_dial_engaged = false;
            s_dial_last_deg = point_to_clock_deg(dx, dy);
            s_dial_moved_deg = 0.0f;
            s_dial_drag_deg = (float)s_current_slot * (360.0f / (float)s_slot_count);
            s_dial_preview_slot = s_current_slot;
        } else {
            s_dial_touch_active = false;
            s_dial_engaged = false;
        }
    } else if (code == LV_EVENT_PRESSING && s_dial_touch_active) {
        if (s_top_tap_candidate && pt.y > 72) {
            s_top_tap_candidate = false;
        }
        float cur_deg = point_to_clock_deg(dx, dy);
        float delta = cur_deg - s_dial_last_deg;
        while (delta > 180.0f) delta -= 360.0f;
        while (delta <= -180.0f) delta += 360.0f;
        s_dial_last_deg = cur_deg;
        s_dial_moved_deg += fabsf(delta);

        if (!s_dial_engaged && s_dial_moved_deg >= 14.0f) {
            s_dial_engaged = true;
        }
        if (s_dial_engaged) {
            s_top_tap_candidate = false;
            s_dial_drag_deg = wrap360(s_dial_drag_deg + delta);
            uint8_t hovered = deg_to_slot(s_dial_drag_deg);
            if (hovered != s_dial_preview_slot) {
                s_dial_preview_slot = hovered;
                char title[DIAL_NAME_MAX + 8];
                format_slot_title(hovered, title, sizeof(title));
                show_toast(title, s_dial_win_mode ? COL_AMBER_LIGHT : COL_CYAN);
            }
            update_dial_visuals();
        }
    } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
        if (s_dial_engaged) {
            s_dial_engaged = false;
            s_dial_touch_active = false;
            s_top_tap_candidate = false;
            if (s_dial_preview_slot != s_current_slot) {
                s_local_has_draft = false;
                select_chat_slot(s_dial_preview_slot, true);
            } else {
                update_dial_visuals();
            }
        } else {
            bool open_wifi = (code == LV_EVENT_RELEASED) && s_top_tap_candidate && (pt.y <= 64);
            s_dial_touch_active = false;
            s_top_tap_candidate = false;
            if (open_wifi) {
                open_wifi_panel();
            }
        }
    }
}

static void on_rec_event(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        s_rec_long_fired = false;
    } else if (code == LV_EVENT_LONG_PRESSED) {
        if (s_rec_state == REC_PAUSED) {
            s_rec_long_fired = true;
            s_rec_state = REC_IDLE;
            s_local_has_draft = false;
            s_send_hide_grace = 30; /* 1.5s grace while PC clears input box */
            usb_composite_set_mic_muted(false);
            usb_composite_send_combo(AGY_KEY_SELECT_ALL_MOD, AGY_KEY_SELECT_ALL_CODE);
            usb_composite_send_combo_delayed(AGY_KEY_BACKSPACE_MOD, AGY_KEY_BACKSPACE_CODE, 70);
            show_toast("TEXTO BORRADO", COL_AMBER_LIGHT);
            ESP_LOGI(TAG, "PAUSED long-press -> Ctrl+A + Backspace");
            update_visual_states();
            update_contextual_buttons();
        }
    } else if (code == LV_EVENT_CLICKED) {
        if (s_rec_long_fired) {
            return;
        }
        if (s_rec_state == REC_IDLE || s_rec_state == REC_PAUSED) {
            s_rec_state = REC_ACTIVE;
            s_local_has_draft = true;
            s_send_hide_grace = 0;
            usb_composite_set_mic_muted(false);
            usb_composite_send_combo(AGY_KEY_RECORD_MOD, AGY_KEY_RECORD_CODE);
            show_toast("GRABANDO", COL_RED_LIGHT);
            ESP_LOGI(TAG, "GRABAR -> Ctrl+M (REC_ACTIVE)");
        } else {
            s_rec_state = REC_PAUSED;
            usb_composite_set_mic_muted(true);
            usb_composite_send_combo(AGY_KEY_RECORD_MOD, AGY_KEY_RECORD_CODE);
            show_toast("PAUSA (MANTEN=BORRAR)", COL_AMBER_LIGHT);
            ESP_LOGI(TAG, "GRABAR -> Ctrl+M (REC_PAUSED)");
        }
        update_visual_states();
        update_contextual_buttons();
    }
}

static void on_send_clicked(lv_event_t *e)
{
    (void)e;
    if (s_rec_state == REC_ACTIVE) {
        /* Finish active dictation first (Ctrl+M), then submit (Enter) after 450ms */
        usb_composite_send_combo(AGY_KEY_RECORD_MOD, AGY_KEY_RECORD_CODE);
        usb_composite_send_combo_delayed(AGY_KEY_SEND_MOD, AGY_KEY_SEND_CODE, 450);
        show_toast("FIN + ENVIADO", COL_GREEN_LIGHT);
        ESP_LOGI(TAG, "ENVIAR (from active) -> Ctrl+M + 450ms + Enter");
    } else {
        usb_composite_send_combo(AGY_KEY_SEND_MOD, AGY_KEY_SEND_CODE);
        show_toast("ENVIADO", COL_GREEN_LIGHT);
        ESP_LOGI(TAG, "ENVIAR -> Enter");
    }

    s_rec_state = REC_IDLE;
    s_local_has_draft = false;
    s_send_hide_grace = 30; /* 1.5s grace while PC clears composer */
    usb_composite_set_mic_muted(false);
    update_visual_states();
    update_contextual_buttons();

    if (s_btn_send) {
        lv_obj_set_style_bg_color(s_btn_send, COL_GREEN_LIGHT, 0);
        lv_obj_set_style_border_color(s_btn_send, COL_TEXT_MAIN, 0);
        s_send_flash_ticks = 4;
    }
}

static void on_stop_event(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        s_stop_long_fired = false;
    } else if (code == LV_EVENT_LONG_PRESSED) {
        s_stop_long_fired = true;
        s_rec_state = REC_IDLE;
        usb_composite_set_mic_muted(false);
        usb_composite_send_combo(AGY_KEY_FORCE_STOP_MOD, AGY_KEY_FORCE_STOP_CODE);
        update_visual_states();
        show_toast("Ctrl+C - PARO", COL_RED_LIGHT);
        ESP_LOGI(TAG, "PARAR long-press -> Ctrl+C");
    } else if (code == LV_EVENT_CLICKED) {
        if (!s_stop_long_fired) {
            if (s_rec_state == REC_ACTIVE) {
                s_rec_state = REC_IDLE;
                usb_composite_set_mic_muted(false);
                update_visual_states();
            }
            if (usb_composite_is_bridge_online()) {
                usb_composite_send_stop_agent();
                ESP_LOGI(TAG, "PARAR tap -> vendor STOP_AGENT");
            } else {
                usb_composite_send_combo(AGY_KEY_STOP_MOD, AGY_KEY_STOP_CODE);
                ESP_LOGI(TAG, "PARAR tap -> Ctrl+D");
            }
            show_toast("DETENIENDO...", COL_RED_LIGHT);
        }
    }
}

static void vol_auto_hide_cb(lv_timer_t *timer)
{
    (void)timer;
    hide_volume_overlay();
}

static void update_volume_ui(void)
{
    uint8_t pct = spk_i2s_get_volume();
    if (pct > 0) {
        s_vol_prev_nonzero = pct;
    }

    lv_color_t col = (pct == 0) ? COL_TEXT_DIM : (pct <= 40 ? COL_AMBER_LIGHT : COL_CYAN);
    const char *icon = (pct == 0) ? LV_SYMBOL_MUTE : (pct <= 50 ? LV_SYMBOL_VOLUME_MID : LV_SYMBOL_VOLUME_MAX);

    if (s_vol_arc) {
        lv_arc_set_value(s_vol_arc, pct);
        lv_obj_set_style_arc_color(s_vol_arc, col, LV_PART_INDICATOR);
        lv_obj_set_style_border_color(s_vol_arc, col, LV_PART_KNOB);
    }
    if (s_vol_center_btn) {
        lv_obj_set_style_border_color(s_vol_center_btn, col, 0);
    }
    if (s_vol_icon_lbl) {
        lv_label_set_text(s_vol_icon_lbl, icon);
        lv_obj_set_style_text_color(s_vol_icon_lbl, col, 0);
    }
    if (s_vol_pct_lbl) {
        if (pct == 0) {
            lv_label_set_text(s_vol_pct_lbl, "MUDO");
        } else {
            char buf[16];
            snprintf(buf, sizeof(buf), "%u%%", (unsigned)pct);
            lv_label_set_text(s_vol_pct_lbl, buf);
        }
        lv_obj_set_style_text_color(s_vol_pct_lbl, (pct == 0) ? COL_TEXT_DIM : COL_TEXT_MAIN, 0);
    }
}

static void arm_vol_auto_timer(uint32_t period_ms)
{
    if (!s_vol_auto_timer) {
        return;
    }
    lv_timer_set_period(s_vol_auto_timer, period_ms);
    lv_timer_reset(s_vol_auto_timer);
    lv_timer_resume(s_vol_auto_timer);
}

static void show_volume_overlay(bool pause_timer)
{
    if (!s_vol_overlay) {
        return;
    }
    lv_disp_trig_activity(NULL);
    update_volume_ui();
    lv_obj_clear_flag(s_vol_overlay, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(s_vol_overlay);
    if (pause_timer && s_vol_auto_timer) {
        lv_timer_pause(s_vol_auto_timer);
    } else {
        arm_vol_auto_timer(3500);
    }
}

static void hide_volume_overlay(void)
{
    if (s_vol_auto_timer) {
        lv_timer_pause(s_vol_auto_timer);
    }
    if (s_vol_overlay) {
        lv_obj_add_flag(s_vol_overlay, LV_OBJ_FLAG_HIDDEN);
    }
    spk_i2s_save_volume();
}

static void on_vol_scrim_clicked(lv_event_t *e)
{
    if (lv_event_get_target(e) == s_vol_overlay) {
        hide_volume_overlay();
    }
}

static void on_vol_arc_changed(lv_event_t *e)
{
    (void)e;
    if (!s_vol_arc) {
        return;
    }
    int16_t val = lv_arc_get_value(s_vol_arc);
    if (val < 0) val = 0;
    if (val > 100) val = 100;
    spk_i2s_set_volume((uint8_t)val);
    update_volume_ui();
    arm_vol_auto_timer(3000);
}

static void on_vol_arc_released(lv_event_t *e)
{
    (void)e;
    spk_i2s_save_volume();
    arm_vol_auto_timer(3000);
}

static void on_vol_center_clicked(lv_event_t *e)
{
    (void)e;
    uint8_t cur = spk_i2s_get_volume();
    if (cur > 0) {
        s_vol_prev_nonzero = cur;
        spk_i2s_set_volume(0);
    } else {
        spk_i2s_set_volume(s_vol_prev_nonzero > 0 ? s_vol_prev_nonzero : 80);
    }
    spk_i2s_save_volume();
    update_volume_ui();
    arm_vol_auto_timer(3000);
}

static void on_vol_voice_clicked(lv_event_t *e)
{
    (void)e;
    if (usb_composite_is_bridge_online()) {
        usb_composite_send_tts_cmd(CMD_TTS_SET_VOICE, 0xFF);
        show_toast("CAMBIANDO VOZ", COL_CYAN);
    } else {
        show_toast("SIN PUENTE PC", COL_AMBER_LIGHT);
    }
    arm_vol_auto_timer(3000);
}

static void create_volume_overlay(lv_obj_t *parent)
{
    s_vol_overlay = lv_obj_create(parent);
    lv_obj_set_size(s_vol_overlay, 412, 412);
    lv_obj_set_pos(s_vol_overlay, 0, 0);
    lv_obj_set_style_bg_color(s_vol_overlay, COL_BG, 0);
    lv_obj_set_style_bg_opa(s_vol_overlay, LV_OPA_90, 0);
    lv_obj_set_style_border_width(s_vol_overlay, 0, 0);
    lv_obj_set_style_radius(s_vol_overlay, 0, 0);
    lv_obj_set_style_pad_all(s_vol_overlay, 0, 0);
    lv_obj_clear_flag(s_vol_overlay, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_vol_overlay, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_event_cb(s_vol_overlay, on_vol_scrim_clicked, LV_EVENT_CLICKED, NULL);

    /* Interactive 284x284 rotary volume ring around the enlarged speaker */
    s_vol_arc = lv_arc_create(s_vol_overlay);
    lv_obj_set_size(s_vol_arc, 284, 284);
    lv_obj_center(s_vol_arc);
    lv_arc_set_rotation(s_vol_arc, 135);
    lv_arc_set_bg_angles(s_vol_arc, 0, 270);
    lv_arc_set_range(s_vol_arc, 0, 100);
    lv_arc_set_value(s_vol_arc, spk_i2s_get_volume());
    lv_obj_set_style_arc_color(s_vol_arc, COL_RING_TRACK, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_vol_arc, 22, LV_PART_MAIN);
    lv_obj_set_style_arc_rounded(s_vol_arc, true, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_vol_arc, COL_CYAN, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(s_vol_arc, 22, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(s_vol_arc, true, LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(s_vol_arc, COL_TEXT_MAIN, LV_PART_KNOB);
    lv_obj_set_style_border_width(s_vol_arc, 3, LV_PART_KNOB);
    lv_obj_set_style_border_color(s_vol_arc, COL_CYAN, LV_PART_KNOB);
    lv_obj_set_style_pad_all(s_vol_arc, 6, LV_PART_KNOB);
    lv_obj_add_event_cb(s_vol_arc, on_vol_arc_changed, LV_EVENT_VALUE_CHANGED, NULL);
    lv_obj_add_event_cb(s_vol_arc, on_vol_arc_released, LV_EVENT_RELEASED, NULL);

    /* Enlarged center speaker button (tap to toggle mute) */
    s_vol_center_btn = lv_btn_create(s_vol_overlay);
    lv_obj_set_size(s_vol_center_btn, 124, 124);
    lv_obj_center(s_vol_center_btn);
    lv_obj_set_style_radius(s_vol_center_btn, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_vol_center_btn, COL_SLATE, 0);
    lv_obj_set_style_border_width(s_vol_center_btn, 3, 0);
    lv_obj_set_style_border_color(s_vol_center_btn, COL_CYAN, 0);
    lv_obj_set_style_shadow_width(s_vol_center_btn, 0, 0);
    lv_obj_set_style_pad_all(s_vol_center_btn, 0, 0);
    apply_press_feedback(s_vol_center_btn);
    lv_obj_add_event_cb(s_vol_center_btn, on_vol_center_clicked, LV_EVENT_CLICKED, NULL);

    s_vol_icon_lbl = lv_label_create(s_vol_center_btn);
    lv_label_set_text(s_vol_icon_lbl, LV_SYMBOL_VOLUME_MAX);
    lv_obj_set_style_text_font(s_vol_icon_lbl, &lv_font_montserrat_24, 0);
    lv_obj_set_style_text_color(s_vol_icon_lbl, COL_CYAN, 0);
    lv_obj_clear_flag(s_vol_icon_lbl, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_vol_icon_lbl, LV_ALIGN_CENTER, 0, -18);

    s_vol_pct_lbl = lv_label_create(s_vol_center_btn);
    lv_label_set_text(s_vol_pct_lbl, "80%");
    lv_obj_set_style_text_font(s_vol_pct_lbl, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(s_vol_pct_lbl, COL_TEXT_MAIN, 0);
    lv_obj_clear_flag(s_vol_pct_lbl, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_vol_pct_lbl, LV_ALIGN_CENTER, 0, 14);

    lv_obj_t *lbl_cap = lv_label_create(s_vol_center_btn);
    lv_label_set_text(lbl_cap, "VOLUMEN");
    lv_obj_set_style_text_font(lbl_cap, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_cap, COL_TEXT_DIM, 0);
    lv_obj_clear_flag(lbl_cap, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(lbl_cap, LV_ALIGN_CENTER, 0, 38);

    /* Bottom voice cycle pill */
    lv_obj_t *btn_voice = lv_btn_create(s_vol_overlay);
    lv_obj_set_size(btn_voice, 110, 34);
    lv_obj_align(btn_voice, LV_ALIGN_BOTTOM_MID, 0, -24);
    lv_obj_set_style_radius(btn_voice, 17, 0);
    lv_obj_set_style_bg_color(btn_voice, COL_SLATE, 0);
    lv_obj_set_style_border_width(btn_voice, 2, 0);
    lv_obj_set_style_border_color(btn_voice, COL_SLATE_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_voice, 0, 0);
    apply_press_feedback(btn_voice);
    lv_obj_add_event_cb(btn_voice, on_vol_voice_clicked, LV_EVENT_CLICKED, NULL);

    lv_obj_t *lbl_voice = lv_label_create(btn_voice);
    lv_label_set_text(lbl_voice, "VOZ");
    lv_obj_set_style_text_font(lbl_voice, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_voice, COL_CYAN, 0);
    lv_obj_clear_flag(lbl_voice, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_voice);

    s_vol_auto_timer = lv_timer_create(vol_auto_hide_cb, 3000, NULL);
    lv_timer_pause(s_vol_auto_timer);
    update_volume_ui();
}

static void on_tts_event(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        s_tts_long_fired = false;
        s_vol_hold_active = false;
        s_vol_hold_moved = false;
        s_vol_accum_f = 0.0f;
    } else if (code == LV_EVENT_LONG_PRESSED) {
        s_tts_long_fired = true;
        s_vol_hold_active = true;
        s_vol_hold_moved = false;
        s_vol_accum_f = 0.0f;
        lv_indev_t *indev = lv_indev_get_act();
        if (indev) {
            lv_point_t pt;
            lv_indev_get_point(indev, &pt);
            s_vol_last_x = pt.x;
            s_vol_last_y = pt.y;
        }
        show_volume_overlay(true);
        ESP_LOGI(TAG, "TTS hold -> expanded volume ring (%u%%)", (unsigned)spk_i2s_get_volume());
    } else if (code == LV_EVENT_PRESSING && s_vol_hold_active) {
        lv_indev_t *indev = lv_indev_get_act();
        if (indev) {
            lv_point_t pt;
            lv_indev_get_point(indev, &pt);
            int16_t dx = pt.x - s_vol_last_x;
            int16_t dy = pt.y - s_vol_last_y;
            s_vol_last_x = pt.x;
            s_vol_last_y = pt.y;
            if (dx != 0 || dy != 0) {
                s_vol_accum_f += ((float)dx - (float)dy) * 0.45f;
                int step = (int)s_vol_accum_f;
                if (step != 0) {
                    s_vol_accum_f -= (float)step;
                    int next = (int)spk_i2s_get_volume() + step;
                    if (next < 0) next = 0;
                    if (next > 100) next = 100;
                    spk_i2s_set_volume((uint8_t)next);
                    s_vol_hold_moved = true;
                    update_volume_ui();
                }
            }
        }
    } else if ((code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) && s_vol_hold_active) {
        s_vol_hold_active = false;
        if (s_vol_hold_moved) {
            spk_i2s_save_volume();
            arm_vol_auto_timer(1400);
        } else {
            arm_vol_auto_timer(3500);
        }
    } else if (code == LV_EVENT_CLICKED && !s_tts_long_fired) {
        if (!usb_composite_is_bridge_online()) {
            show_toast("SIN PUENTE PC", COL_AMBER_LIGHT);
            return;
        }
        bool busy = (s_last_tts_state == TTS_STATE_LOADING ||
                     s_last_tts_state == TTS_STATE_PLAYING ||
                     s_last_tts_state == TTS_STATE_PAUSED);
        usb_composite_send_tts_cmd(CMD_TTS_TOGGLE, 0);
        show_toast(busy ? "DETENIENDO VOZ" : "RESUMIENDO...", busy ? COL_TEXT_DIM : COL_AMBER_LIGHT);
        ESP_LOGI(TAG, "TTS tap -> TOGGLE (was=%u)", (unsigned)s_last_tts_state);
    }
}

static void on_mode_event(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        s_mode_long_fired = false;
    } else if (code == LV_EVENT_LONG_PRESSED) {
        s_mode_long_fired = true;
        s_dial_win_mode = !s_dial_win_mode;
        update_dial_visuals();
        show_toast(s_dial_win_mode ? "MODO: MONITOR" : "MODO: CHATS",
                   s_dial_win_mode ? COL_AMBER_LIGHT : COL_CYAN);
        ESP_LOGI(TAG, "Dial mode -> %s", s_dial_win_mode ? "MONITOR" : "CHATS");
    } else if (code == LV_EVENT_CLICKED && !s_mode_long_fired) {
        /* Short tap re-focuses the current slot immediately */
        select_chat_slot(s_current_slot, true);
    }
}

static void on_chat_prev_clicked(lv_event_t *e)
{
    (void)e;
    s_local_has_draft = false;
    usb_composite_send_switch_project(0);
    show_toast("PROY. ANTERIOR", COL_CYAN);
    ESP_LOGI(TAG, "Arrow LEFT -> previous project");
}

static void on_chat_next_clicked(lv_event_t *e)
{
    (void)e;
    s_local_has_draft = false;
    usb_composite_send_switch_project(1);
    show_toast("SIG. PROYECTO", COL_CYAN);
    ESP_LOGI(TAG, "Arrow RIGHT -> next project");
}

static void reboot_timer_cb(lv_timer_t *timer)
{
    (void)timer;
    usb_composite_reboot_to_bootloader();
}

static void update_wifi_panel(void)
{
    if (!s_wifi_panel) {
        return;
    }
    wifi_status_t st;
    wifi_link_get_status(&st);
    uint8_t bat = bat_adc_get_percent();
    uint32_t mv = bat_adc_get_voltage_mv();
    bool usb = usb_composite_is_mounted();

    char buf[64];
    if (st.state == WIFI_ST_CONNECTED) {
        snprintf(buf, sizeof(buf), "WIFI OK - %s", st.sta_ip[0] ? st.sta_ip : "IP...");
        lv_obj_set_style_text_color(s_wifi_lbl_state, COL_GREEN_LIGHT, 0);
    } else if (st.state == WIFI_ST_CONNECTING) {
        snprintf(buf, sizeof(buf), "CONECTANDO...");
        lv_obj_set_style_text_color(s_wifi_lbl_state, COL_AMBER_LIGHT, 0);
    } else if (st.state == WIFI_ST_NO_AP) {
        snprintf(buf, sizeof(buf), "RED NO VISTA (2.4G?)");
        lv_obj_set_style_text_color(s_wifi_lbl_state, COL_RED_LIGHT, 0);
    } else if (st.state == WIFI_ST_AUTH_FAIL) {
        snprintf(buf, sizeof(buf), "CLAVE INVALIDA");
        lv_obj_set_style_text_color(s_wifi_lbl_state, COL_RED_LIGHT, 0);
    } else {
        snprintf(buf, sizeof(buf), "SIN RED GUARDADA");
        lv_obj_set_style_text_color(s_wifi_lbl_state, COL_TEXT_DIM, 0);
    }
    lv_label_set_text(s_wifi_lbl_state, buf);

    snprintf(buf, sizeof(buf), "Red: %s", st.ssid[0] ? st.ssid : "(sin configurar)");
    lv_label_set_text(s_wifi_lbl_ssid, buf);

    if (st.pc_online) {
        snprintf(buf, sizeof(buf), "PC: ENLAZADO (%s)", st.host_ip[0] ? st.host_ip : "OK");
        lv_obj_set_style_text_color(s_wifi_lbl_pc, COL_GREEN_LIGHT, 0);
    } else {
        snprintf(buf, sizeof(buf), "PC: BUSCANDO (%s)", st.host_ip[0] ? st.host_ip : "AUTO");
        lv_obj_set_style_text_color(s_wifi_lbl_pc, COL_AMBER_LIGHT, 0);
    }
    lv_label_set_text(s_wifi_lbl_pc, buf);

    snprintf(buf, sizeof(buf), "Bat: %u%% (%lu.%02luV) - %s",
             (unsigned)bat,
             (unsigned long)(mv / 1000),
             (unsigned long)((mv % 1000) / 10),
             usb ? "USB" : "BAT");
    lv_label_set_text(s_wifi_lbl_bat, buf);
}

static void on_wifi_pair_clicked(lv_event_t *e)
{
    (void)e;
    if (usb_composite_is_mounted()) {
        usb_composite_send_pair_request();
        lv_label_set_text(s_wifi_lbl_msg, "ABRIENDO EN LAPTOP...");
        lv_obj_set_style_text_color(s_wifi_lbl_msg, COL_CYAN, 0);
    } else {
        lv_label_set_text(s_wifi_lbl_msg, "CONECTA USB PARA EMPAREJAR");
        lv_obj_set_style_text_color(s_wifi_lbl_msg, COL_AMBER_LIGHT, 0);
    }
}

static void on_wifi_reconnect_clicked(lv_event_t *e)
{
    (void)e;
    wifi_link_force_reconnect();
    lv_label_set_text(s_wifi_lbl_msg, "RECONECTANDO...");
    lv_obj_set_style_text_color(s_wifi_lbl_msg, COL_AMBER_LIGHT, 0);
}

static void on_wifi_flash_clicked(lv_event_t *e)
{
    (void)e;
    if (s_usb_long_fired) {
        return;
    }
    s_usb_long_fired = true;
    lv_label_set_text(s_wifi_lbl_msg, "REINICIANDO A MODO FLASH...");
    lv_obj_set_style_text_color(s_wifi_lbl_msg, COL_AMBER_LIGHT, 0);
    lv_timer_t *t = lv_timer_create(reboot_timer_cb, 350, NULL);
    lv_timer_set_repeat_count(t, 1);
}

static void on_wifi_close_clicked(lv_event_t *e)
{
    (void)e;
    if (s_wifi_panel) {
        lv_obj_add_flag(s_wifi_panel, LV_OBJ_FLAG_HIDDEN);
    }
}

static void open_wifi_panel(void)
{
    if (s_wifi_panel) {
        if (s_wifi_lbl_msg) {
            lv_label_set_text(s_wifi_lbl_msg, "");
        }
        s_wifi_ui_div = 0;
        update_wifi_panel();
        lv_obj_clear_flag(s_wifi_panel, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(s_wifi_panel);
    }
}

static void on_status_pill_event(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    static uint32_t press_start = 0;

    if (s_usb_long_fired) {
        return;
    }

    if (code == LV_EVENT_PRESSED) {
        press_start = lv_tick_get();
    } else if (code == LV_EVENT_PRESSING) {
        if (lv_tick_elaps(press_start) >= 3000) {
            s_usb_long_fired = true;
            lv_label_set_text(s_status_lbl, LV_SYMBOL_REFRESH " MODO FLASH...");
            lv_obj_set_style_text_color(s_status_lbl, COL_AMBER_LIGHT, 0);
            lv_obj_set_style_border_color(s_status_pill, COL_AMBER_BTN, 0);
            show_toast("REINICIANDO A COM15...", COL_AMBER_LIGHT);
            lv_timer_t *t = lv_timer_create(reboot_timer_cb, 450, NULL);
            lv_timer_set_repeat_count(t, 1);
        }
    } else if (code == LV_EVENT_CLICKED) {
        open_wifi_panel();
    }
}

static void create_wifi_panel(lv_obj_t *parent)
{
    s_wifi_panel = lv_obj_create(parent);
    lv_obj_set_size(s_wifi_panel, 412, 412);
    lv_obj_set_pos(s_wifi_panel, 0, 0);
    lv_obj_set_style_bg_color(s_wifi_panel, COL_BG, 0);
    lv_obj_set_style_bg_opa(s_wifi_panel, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(s_wifi_panel, 0, 0);
    lv_obj_set_style_radius(s_wifi_panel, 0, 0);
    lv_obj_set_style_pad_all(s_wifi_panel, 0, 0);
    lv_obj_clear_flag(s_wifi_panel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_wifi_panel, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);

    /* Outer subtle border ring */
    lv_obj_t *ring = lv_obj_create(s_wifi_panel);
    lv_obj_set_size(ring, 404, 404);
    lv_obj_center(ring);
    lv_obj_set_style_radius(ring, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(ring, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(ring, 4, 0);
    lv_obj_set_style_border_color(ring, COL_CYAN_DARK, 0);
    lv_obj_clear_flag(ring, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *hdr = lv_label_create(s_wifi_panel);
    lv_label_set_text(hdr, LV_SYMBOL_WIFI "  AJUSTES WIFI");
    lv_obj_set_style_text_font(hdr, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(hdr, COL_CYAN, 0);
    lv_obj_align(hdr, LV_ALIGN_TOP_MID, 0, 32);

    /* Diagnostics card */
    lv_obj_t *card = lv_obj_create(s_wifi_panel);
    lv_obj_set_size(card, 300, 122);
    lv_obj_set_pos(card, 56, 62);
    lv_obj_set_style_radius(card, 18, 0);
    lv_obj_set_style_bg_color(card, COL_WHEEL_BG, 0);
    lv_obj_set_style_border_width(card, 1, 0);
    lv_obj_set_style_border_color(card, COL_SLATE_BORDER, 0);
    lv_obj_set_style_pad_all(card, 10, 0);
    lv_obj_clear_flag(card, LV_OBJ_FLAG_SCROLLABLE);

    s_wifi_lbl_state = lv_label_create(card);
    lv_obj_set_width(s_wifi_lbl_state, 276);
    lv_label_set_long_mode(s_wifi_lbl_state, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_font(s_wifi_lbl_state, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_align(s_wifi_lbl_state, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(s_wifi_lbl_state, LV_ALIGN_TOP_MID, 0, 0);

    s_wifi_lbl_ssid = lv_label_create(card);
    lv_obj_set_width(s_wifi_lbl_ssid, 276);
    lv_label_set_long_mode(s_wifi_lbl_ssid, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_font(s_wifi_lbl_ssid, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_wifi_lbl_ssid, COL_TEXT_MAIN, 0);
    lv_obj_set_style_text_align(s_wifi_lbl_ssid, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(s_wifi_lbl_ssid, LV_ALIGN_TOP_MID, 0, 28);

    s_wifi_lbl_pc = lv_label_create(card);
    lv_obj_set_width(s_wifi_lbl_pc, 276);
    lv_label_set_long_mode(s_wifi_lbl_pc, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_font(s_wifi_lbl_pc, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_align(s_wifi_lbl_pc, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(s_wifi_lbl_pc, LV_ALIGN_TOP_MID, 0, 52);

    s_wifi_lbl_bat = lv_label_create(card);
    lv_obj_set_width(s_wifi_lbl_bat, 276);
    lv_obj_set_style_text_font(s_wifi_lbl_bat, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_wifi_lbl_bat, COL_TEXT_DIM, 0);
    lv_obj_set_style_text_align(s_wifi_lbl_bat, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(s_wifi_lbl_bat, LV_ALIGN_TOP_MID, 0, 76);

    /* Action hint line */
    s_wifi_lbl_msg = lv_label_create(s_wifi_panel);
    lv_label_set_text(s_wifi_lbl_msg, "");
    lv_obj_set_width(s_wifi_lbl_msg, 280);
    lv_label_set_long_mode(s_wifi_lbl_msg, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_font(s_wifi_lbl_msg, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_align(s_wifi_lbl_msg, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(s_wifi_lbl_msg, LV_ALIGN_TOP_MID, 0, 184);

    /* Primary pairing button */
    lv_obj_t *btn_pair = lv_btn_create(s_wifi_panel);
    lv_obj_set_size(btn_pair, 240, 48);
    lv_obj_set_pos(btn_pair, 86, 206);
    lv_obj_set_style_radius(btn_pair, 24, 0);
    lv_obj_set_style_bg_color(btn_pair, COL_CYAN_DARK, 0);
    lv_obj_set_style_border_width(btn_pair, 2, 0);
    lv_obj_set_style_border_color(btn_pair, COL_CYAN, 0);
    lv_obj_set_style_shadow_width(btn_pair, 0, 0);
    apply_press_feedback(btn_pair);
    lv_obj_add_event_cb(btn_pair, on_wifi_pair_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_pair = lv_label_create(btn_pair);
    lv_label_set_text(lbl_pair, LV_SYMBOL_USB "  EMPAREJAR LAPTOP");
    lv_obj_set_style_text_font(lbl_pair, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_pair, COL_TEXT_MAIN, 0);
    lv_obj_center(lbl_pair);

    /* Secondary row: RECONECTAR / MODO FLASH */
    lv_obj_t *btn_recn = lv_btn_create(s_wifi_panel);
    lv_obj_set_size(btn_recn, 132, 42);
    lv_obj_set_pos(btn_recn, 68, 266);
    lv_obj_set_style_radius(btn_recn, 21, 0);
    lv_obj_set_style_bg_color(btn_recn, COL_SLATE, 0);
    lv_obj_set_style_border_width(btn_recn, 2, 0);
    lv_obj_set_style_border_color(btn_recn, COL_SLATE_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_recn, 0, 0);
    apply_press_feedback(btn_recn);
    lv_obj_add_event_cb(btn_recn, on_wifi_reconnect_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_recn = lv_label_create(btn_recn);
    lv_label_set_text(lbl_recn, "RECONECTAR");
    lv_obj_set_style_text_font(lbl_recn, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_recn, COL_CYAN, 0);
    lv_obj_center(lbl_recn);

    lv_obj_t *btn_flash = lv_btn_create(s_wifi_panel);
    lv_obj_set_size(btn_flash, 132, 42);
    lv_obj_set_pos(btn_flash, 212, 266);
    lv_obj_set_style_radius(btn_flash, 21, 0);
    lv_obj_set_style_bg_color(btn_flash, COL_SLATE, 0);
    lv_obj_set_style_border_width(btn_flash, 2, 0);
    lv_obj_set_style_border_color(btn_flash, COL_AMBER_BTN, 0);
    lv_obj_set_style_shadow_width(btn_flash, 0, 0);
    apply_press_feedback(btn_flash);
    lv_obj_add_event_cb(btn_flash, on_wifi_flash_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_flash = lv_label_create(btn_flash);
    lv_label_set_text(lbl_flash, "MODO FLASH");
    lv_obj_set_style_text_font(lbl_flash, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_flash, COL_AMBER_LIGHT, 0);
    lv_obj_center(lbl_flash);

    /* Close button */
    lv_obj_t *btn_close = lv_btn_create(s_wifi_panel);
    lv_obj_set_size(btn_close, 156, 44);
    lv_obj_set_pos(btn_close, 128, 324);
    lv_obj_set_style_radius(btn_close, 22, 0);
    lv_obj_set_style_bg_color(btn_close, COL_SLATE, 0);
    lv_obj_set_style_border_width(btn_close, 2, 0);
    lv_obj_set_style_border_color(btn_close, COL_TEXT_DIM, 0);
    lv_obj_set_style_shadow_width(btn_close, 0, 0);
    apply_press_feedback(btn_close);
    lv_obj_add_event_cb(btn_close, on_wifi_close_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_close = lv_label_create(btn_close);
    lv_label_set_text(lbl_close, "CERRAR");
    lv_obj_set_style_text_font(lbl_close, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_close, COL_TEXT_MAIN, 0);
    lv_obj_center(lbl_close);
}

static void apply_press_feedback(lv_obj_t *btn)
{
    lv_obj_set_style_border_color(btn, COL_TEXT_MAIN, LV_STATE_PRESSED);
    lv_obj_set_style_bg_opa(btn, LV_OPA_80, LV_STATE_PRESSED);
}

void antigravity_ui_init(void)
{
    s_slot_count = usb_composite_get_slot_count();
    s_current_slot = usb_composite_get_active_slot();
    s_last_sync_seq = usb_composite_get_sync_seq();

    lv_obj_t *scr = lv_scr_act();
    lv_obj_clean(scr);
    lv_obj_set_style_bg_color(scr, COL_BG, 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
    lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

    /* Root container for the voice console so trackpad swipe can slide it smoothly */
    s_console_layer = lv_obj_create(scr);
    lv_obj_set_size(s_console_layer, 412, 412);
    lv_obj_set_pos(s_console_layer, 0, 0);
    lv_obj_set_style_bg_color(s_console_layer, COL_BG, 0);
    lv_obj_set_style_bg_opa(s_console_layer, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(s_console_layer, 0, 0);
    lv_obj_set_style_radius(s_console_layer, 0, 0);
    lv_obj_set_style_pad_all(s_console_layer, 0, 0);
    lv_obj_clear_flag(s_console_layer, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_console_layer, LV_OBJ_FLAG_CLICKABLE);

    /* Attach outer-rim absolute-position dial touch listener to console layer */
    lv_obj_add_event_cb(s_console_layer, on_dial_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_console_layer, on_dial_event, LV_EVENT_PRESSING, NULL);
    lv_obj_add_event_cb(s_console_layer, on_dial_event, LV_EVENT_RELEASED, NULL);
    lv_obj_add_event_cb(s_console_layer, on_dial_event, LV_EVENT_PRESS_LOST, NULL);

    /* Outer rotary chat/monitor dial ring (404 px, width 12 px) */
    s_dial_arc = lv_arc_create(s_console_layer);
    lv_obj_set_size(s_dial_arc, 404, 404);
    lv_obj_center(s_dial_arc);
    lv_arc_set_rotation(s_dial_arc, 248);
    lv_arc_set_bg_angles(s_dial_arc, 0, 360);
    lv_arc_set_angles(s_dial_arc, 0, 44);
    lv_obj_remove_style(s_dial_arc, NULL, LV_PART_KNOB);
    lv_obj_clear_flag(s_dial_arc, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_arc_color(s_dial_arc, COL_RING_TRACK, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_dial_arc, 12, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_dial_arc, COL_CYAN, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(s_dial_arc, 12, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(s_dial_arc, true, LV_PART_INDICATOR);

    /* Fixed perimeter dot markers showing each chat's permanent dial seat */
    for (uint8_t i = 0; i < DIAL_MAX_SLOTS; i++) {
        lv_obj_t *dot = lv_obj_create(s_console_layer);
        lv_obj_set_size(dot, 5, 5);
        lv_obj_set_style_border_width(dot, 0, 0);
        lv_obj_set_style_pad_all(dot, 0, 0);
        lv_obj_clear_flag(dot, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
        s_slot_dots[i] = dot;
    }

    /* Top USB status pill (y = 26..56, long-press 3s -> ROM USB download mode) */
    s_status_pill = lv_btn_create(s_console_layer);
    lv_obj_set_size(s_status_pill, 156, 30);
    lv_obj_align(s_status_pill, LV_ALIGN_TOP_MID, 0, 26);
    lv_obj_set_style_radius(s_status_pill, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_status_pill, COL_SLATE, 0);
    lv_obj_set_style_border_width(s_status_pill, 1, 0);
    lv_obj_set_style_border_color(s_status_pill, COL_SLATE_BORDER, 0);
    lv_obj_set_style_shadow_width(s_status_pill, 0, 0);
    lv_obj_set_style_pad_all(s_status_pill, 0, 0);
    lv_obj_set_ext_click_area(s_status_pill, 6);
    apply_press_feedback(s_status_pill);
    lv_obj_add_event_cb(s_status_pill, on_status_pill_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_status_pill, on_status_pill_event, LV_EVENT_PRESSING, NULL);
    lv_obj_add_event_cb(s_status_pill, on_status_pill_event, LV_EVENT_CLICKED, NULL);

    s_status_lbl = lv_label_create(s_status_pill);
    lv_label_set_text(s_status_lbl, LV_SYMBOL_USB " USB ...");
    lv_obj_set_style_text_font(s_status_lbl, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_status_lbl, COL_TEXT_DIM, 0);
    lv_obj_center(s_status_lbl);

    /* Chat navigation + wide live chat-title pill (y = 62..96) */
    lv_obj_t *btn_prev = lv_btn_create(s_console_layer);
    lv_obj_set_size(btn_prev, 38, 34);
    lv_obj_set_pos(btn_prev, 80, 62);
    lv_obj_set_style_radius(btn_prev, 17, 0);
    lv_obj_set_style_bg_color(btn_prev, COL_SLATE, 0);
    lv_obj_set_style_border_width(btn_prev, 2, 0);
    lv_obj_set_style_border_color(btn_prev, COL_SLATE_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_prev, 0, 0);
    apply_press_feedback(btn_prev);
    lv_obj_add_event_cb(btn_prev, on_chat_prev_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_prev = lv_label_create(btn_prev);
    lv_label_set_text(lbl_prev, LV_SYMBOL_LEFT);
    lv_obj_set_style_text_color(lbl_prev, COL_CYAN, 0);
    lv_obj_center(lbl_prev);

    s_btn_mode = lv_btn_create(s_console_layer);
    lv_obj_set_size(s_btn_mode, 164, 34);
    lv_obj_set_pos(s_btn_mode, 124, 62);
    lv_obj_set_style_radius(s_btn_mode, 17, 0);
    lv_obj_set_style_bg_color(s_btn_mode, COL_SLATE, 0);
    lv_obj_set_style_border_width(s_btn_mode, 1, 0);
    lv_obj_set_style_border_color(s_btn_mode, COL_SLATE_BORDER, 0);
    lv_obj_set_style_shadow_width(s_btn_mode, 0, 0);
    lv_obj_set_style_pad_hor(s_btn_mode, 8, 0);
    lv_obj_set_style_pad_ver(s_btn_mode, 0, 0);
    apply_press_feedback(s_btn_mode);
    lv_obj_add_event_cb(s_btn_mode, on_mode_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_mode, on_mode_event, LV_EVENT_LONG_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_mode, on_mode_event, LV_EVENT_CLICKED, NULL);

    s_lbl_mode = lv_label_create(s_btn_mode);
    lv_obj_set_width(s_lbl_mode, 146);
    lv_label_set_long_mode(s_lbl_mode, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(s_lbl_mode, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(s_lbl_mode, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_mode, COL_CYAN, 0);
    lv_obj_center(s_lbl_mode);

    lv_obj_t *btn_next = lv_btn_create(s_console_layer);
    lv_obj_set_size(btn_next, 38, 34);
    lv_obj_set_pos(btn_next, 294, 62);
    lv_obj_set_style_radius(btn_next, 17, 0);
    lv_obj_set_style_bg_color(btn_next, COL_SLATE, 0);
    lv_obj_set_style_border_width(btn_next, 2, 0);
    lv_obj_set_style_border_color(btn_next, COL_SLATE_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_next, 0, 0);
    apply_press_feedback(btn_next);
    lv_obj_add_event_cb(btn_next, on_chat_next_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_next = lv_label_create(btn_next);
    lv_label_set_text(lbl_next, LV_SYMBOL_RIGHT);
    lv_obj_set_style_text_color(lbl_next, COL_CYAN, 0);
    lv_obj_center(lbl_next);

    /* Status / action toast label (y = 100..116, clear gap above 125..291 wave ring) */
    s_toast_lbl = lv_label_create(s_console_layer);
    lv_label_set_text(s_toast_lbl, "LISTO");
    lv_obj_set_style_text_font(s_toast_lbl, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_toast_lbl, COL_TEXT_DIM, 0);
    lv_obj_set_width(s_toast_lbl, 240);
    lv_label_set_long_mode(s_toast_lbl, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(s_toast_lbl, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(s_toast_lbl, LV_ALIGN_TOP_MID, 0, 100);

    /* Outer 360° audio wave halo wrapped around GRABAR (166x166 at center 206, 208 -> y=125..291) */
    s_rec_wave_outer = lv_arc_create(s_console_layer);
    lv_obj_set_size(s_rec_wave_outer, 166, 166);
    lv_obj_set_pos(s_rec_wave_outer, SCREEN_CENTER_X - 83, REC_CENTER_Y - 83);
    lv_arc_set_rotation(s_rec_wave_outer, 270);
    lv_arc_set_bg_angles(s_rec_wave_outer, 0, 360);
    lv_arc_set_range(s_rec_wave_outer, 0, 100);
    lv_arc_set_value(s_rec_wave_outer, 0);
    lv_obj_remove_style(s_rec_wave_outer, NULL, LV_PART_KNOB);
    lv_obj_clear_flag(s_rec_wave_outer, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_arc_opa(s_rec_wave_outer, LV_OPA_TRANSP, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_rec_wave_outer, 4, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_rec_wave_outer, COL_RED_WAVE, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(s_rec_wave_outer, LV_OPA_TRANSP, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(s_rec_wave_outer, 4, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(s_rec_wave_outer, true, LV_PART_INDICATOR);

    /* Primary 360° audio wave ring wrapped around GRABAR (148x148 at center 206, 208 -> y=134..282) */
    s_rec_wave_arc = lv_arc_create(s_console_layer);
    lv_obj_set_size(s_rec_wave_arc, 148, 148);
    lv_obj_set_pos(s_rec_wave_arc, SCREEN_CENTER_X - 74, REC_CENTER_Y - 74);
    lv_arc_set_rotation(s_rec_wave_arc, 270);
    lv_arc_set_bg_angles(s_rec_wave_arc, 0, 360);
    lv_arc_set_range(s_rec_wave_arc, 0, 100);
    lv_arc_set_value(s_rec_wave_arc, 0);
    lv_obj_remove_style(s_rec_wave_arc, NULL, LV_PART_KNOB);
    lv_obj_clear_flag(s_rec_wave_arc, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_arc_color(s_rec_wave_arc, COL_WAVE_TRACK, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_rec_wave_arc, 8, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_rec_wave_arc, COL_CYAN, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(s_rec_wave_arc, 8, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(s_rec_wave_arc, true, LV_PART_INDICATOR);

    /* LEFT: SIDE CHAT SCROLL WHEEL ("Ruletita lateral", 68x140 at x=34..102, y=138..278) */
    s_scroll_wheel = lv_obj_create(s_console_layer);
    lv_obj_set_size(s_scroll_wheel, SCROLL_WHEEL_W, SCROLL_WHEEL_H);
    lv_obj_set_pos(s_scroll_wheel, SCROLL_WHEEL_X, SCROLL_WHEEL_Y);
    lv_obj_set_style_radius(s_scroll_wheel, 34, 0);
    lv_obj_set_style_bg_color(s_scroll_wheel, COL_WHEEL_BG, 0);
    lv_obj_set_style_border_width(s_scroll_wheel, 2, 0);
    lv_obj_set_style_border_color(s_scroll_wheel, COL_SLATE_BORDER, 0);
    lv_obj_set_style_pad_all(s_scroll_wheel, 0, 0);
    lv_obj_clear_flag(s_scroll_wheel, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_scroll_wheel, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(s_scroll_wheel, on_scroll_wheel_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_scroll_wheel, on_scroll_wheel_event, LV_EVENT_PRESSING, NULL);
    lv_obj_add_event_cb(s_scroll_wheel, on_scroll_wheel_event, LV_EVENT_RELEASED, NULL);
    lv_obj_add_event_cb(s_scroll_wheel, on_scroll_wheel_event, LV_EVENT_PRESS_LOST, NULL);

    lv_obj_t *lbl_up = lv_label_create(s_scroll_wheel);
    lv_label_set_text(lbl_up, LV_SYMBOL_UP);
    lv_obj_set_style_text_font(lbl_up, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_up, COL_CYAN, 0);
    lv_obj_clear_flag(lbl_up, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(lbl_up, LV_ALIGN_TOP_MID, 0, 8);

    lv_obj_t *lbl_dn = lv_label_create(s_scroll_wheel);
    lv_label_set_text(lbl_dn, LV_SYMBOL_DOWN);
    lv_obj_set_style_text_font(lbl_dn, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_dn, COL_CYAN, 0);
    lv_obj_clear_flag(lbl_dn, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(lbl_dn, LV_ALIGN_BOTTOM_MID, 0, -8);

    for (int i = 0; i < 5; i++) {
        lv_obj_t *groove = lv_obj_create(s_scroll_wheel);
        lv_obj_set_size(groove, 32, 2);
        lv_obj_set_style_radius(groove, 1, 0);
        lv_obj_set_style_bg_color(groove, COL_WHEEL_GROOVE, 0);
        lv_obj_set_style_border_width(groove, 0, 0);
        lv_obj_set_style_pad_all(groove, 0, 0);
        lv_obj_clear_flag(groove, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_align(groove, LV_ALIGN_TOP_MID, 0, 36 + i * 16);
    }

    s_scroll_thumb = lv_obj_create(s_scroll_wheel);
    lv_obj_set_size(s_scroll_thumb, 40, 18);
    lv_obj_set_pos(s_scroll_thumb, (SCROLL_WHEEL_W - 40) / 2, SCROLL_THUMB_MID_Y);
    lv_obj_set_style_radius(s_scroll_thumb, 9, 0);
    lv_obj_set_style_bg_color(s_scroll_thumb, COL_CYAN, 0);
    lv_obj_set_style_bg_opa(s_scroll_thumb, LV_OPA_80, 0);
    lv_obj_set_style_border_width(s_scroll_thumb, 0, 0);
    lv_obj_clear_flag(s_scroll_thumb, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);

    /* CENTER: INTERACTIVE GRABAR / PAUSA BUTTON (120x120 at center 206, 208) */
    s_btn_rec = lv_btn_create(s_console_layer);
    lv_obj_set_size(s_btn_rec, 120, 120);
    lv_obj_set_pos(s_btn_rec, SCREEN_CENTER_X - 60, REC_CENTER_Y - 60);
    lv_obj_set_style_radius(s_btn_rec, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_pad_all(s_btn_rec, 0, 0);
    lv_obj_set_style_shadow_width(s_btn_rec, 0, 0);
    apply_press_feedback(s_btn_rec);
    lv_obj_add_event_cb(s_btn_rec, on_rec_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_rec, on_rec_event, LV_EVENT_LONG_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_rec, on_rec_event, LV_EVENT_CLICKED, NULL);

    s_lbl_rec_icon = lv_label_create(s_btn_rec);
    lv_obj_set_style_text_font(s_lbl_rec_icon, &lv_font_montserrat_24, 0);
    lv_obj_set_style_text_color(s_lbl_rec_icon, COL_TEXT_MAIN, 0);
    lv_obj_clear_flag(s_lbl_rec_icon, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_rec_icon, LV_ALIGN_CENTER, 0, -14);

    for (int i = 0; i < EQ_BAR_COUNT; i++) {
        lv_obj_t *bar = lv_obj_create(s_btn_rec);
        lv_obj_set_size(bar, EQ_BAR_W, 12);
        lv_obj_set_style_radius(bar, 3, 0);
        lv_obj_set_style_bg_color(bar, COL_TEXT_MAIN, 0);
        lv_obj_set_style_border_width(bar, 0, 0);
        lv_obj_set_style_pad_all(bar, 0, 0);
        lv_obj_clear_flag(bar, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_align(bar, LV_ALIGN_CENTER, (i - 2) * EQ_BAR_STEP, -14);
        lv_obj_add_flag(bar, LV_OBJ_FLAG_HIDDEN);
        s_eq_bars[i] = bar;
    }

    s_lbl_rec_text = lv_label_create(s_btn_rec);
    lv_obj_set_style_text_font(s_lbl_rec_text, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_rec_text, COL_TEXT_MAIN, 0);
    lv_obj_clear_flag(s_lbl_rec_text, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_rec_text, LV_ALIGN_CENTER, 0, 19);

    /* RIGHT: ENVIAR (84x84 at x=296..380, y=166..250) */
    s_btn_send = lv_btn_create(s_console_layer);
    lv_obj_set_size(s_btn_send, 84, 84);
    lv_obj_set_pos(s_btn_send, 296, 166);
    lv_obj_set_style_radius(s_btn_send, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_btn_send, COL_GREEN, 0);
    lv_obj_set_style_border_color(s_btn_send, COL_GREEN_LIGHT, 0);
    lv_obj_set_style_border_width(s_btn_send, 2, 0);
    lv_obj_set_style_pad_all(s_btn_send, 0, 0);
    lv_obj_set_style_shadow_width(s_btn_send, 0, 0);
    apply_press_feedback(s_btn_send);
    lv_obj_add_event_cb(s_btn_send, on_send_clicked, LV_EVENT_CLICKED, NULL);

    lv_obj_t *lbl_send_icon = lv_label_create(s_btn_send);
    lv_label_set_text(lbl_send_icon, LV_SYMBOL_OK);
    lv_obj_set_style_text_font(lbl_send_icon, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(lbl_send_icon, COL_TEXT_MAIN, 0);
    lv_obj_align(lbl_send_icon, LV_ALIGN_CENTER, 0, -10);

    lv_obj_t *lbl_send_text = lv_label_create(s_btn_send);
    lv_label_set_text(lbl_send_text, "ENVIAR");
    lv_obj_set_style_text_font(lbl_send_text, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_send_text, COL_TEXT_MAIN, 0);
    lv_obj_align(lbl_send_text, LV_ALIGN_CENTER, 0, 14);

    /* BOTTOM-RIGHT: Dedicated TTS Voice Reader button (56x56 at x=292..348, y=274..330) */
    s_btn_tts = lv_btn_create(s_console_layer);
    lv_obj_set_size(s_btn_tts, 56, 56);
    lv_obj_set_pos(s_btn_tts, 292, 274);
    lv_obj_set_style_radius(s_btn_tts, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_btn_tts, COL_SLATE, 0);
    lv_obj_set_style_border_color(s_btn_tts, COL_SLATE_BORDER, 0);
    lv_obj_set_style_border_width(s_btn_tts, 2, 0);
    lv_obj_set_style_pad_all(s_btn_tts, 0, 0);
    lv_obj_set_style_shadow_width(s_btn_tts, 0, 0);
    apply_press_feedback(s_btn_tts);
    lv_obj_add_event_cb(s_btn_tts, on_tts_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_tts, on_tts_event, LV_EVENT_LONG_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_tts, on_tts_event, LV_EVENT_PRESSING, NULL);
    lv_obj_add_event_cb(s_btn_tts, on_tts_event, LV_EVENT_RELEASED, NULL);
    lv_obj_add_event_cb(s_btn_tts, on_tts_event, LV_EVENT_PRESS_LOST, NULL);
    lv_obj_add_event_cb(s_btn_tts, on_tts_event, LV_EVENT_CLICKED, NULL);

    s_lbl_tts_icon = lv_label_create(s_btn_tts);
    lv_label_set_text(s_lbl_tts_icon, LV_SYMBOL_VOLUME_MAX);
    lv_obj_set_style_text_font(s_lbl_tts_icon, &lv_font_montserrat_24, 0);
    lv_obj_set_style_text_color(s_lbl_tts_icon, COL_CYAN, 0);
    lv_obj_clear_flag(s_lbl_tts_icon, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(s_lbl_tts_icon);

    /* BOTTOM: PARAR (154x48 at y=298..346) */
    s_btn_stop = lv_btn_create(s_console_layer);
    lv_obj_set_size(s_btn_stop, 154, 48);
    lv_obj_set_pos(s_btn_stop, SCREEN_CENTER_X - 77, 298);
    lv_obj_set_style_radius(s_btn_stop, 24, 0);
    lv_obj_set_style_bg_color(s_btn_stop, COL_RED_DARK, 0);
    lv_obj_set_style_border_color(s_btn_stop, lv_color_hex(0xF87171), 0);
    lv_obj_set_style_border_width(s_btn_stop, 2, 0);
    lv_obj_set_style_shadow_width(s_btn_stop, 0, 0);
    apply_press_feedback(s_btn_stop);
    lv_obj_add_event_cb(s_btn_stop, on_stop_event, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_stop, on_stop_event, LV_EVENT_LONG_PRESSED, NULL);
    lv_obj_add_event_cb(s_btn_stop, on_stop_event, LV_EVENT_CLICKED, NULL);

    lv_obj_t *lbl_stop = lv_label_create(s_btn_stop);
    lv_label_set_text(lbl_stop, LV_SYMBOL_STOP "  PARAR");
    lv_obj_set_style_text_font(lbl_stop, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(lbl_stop, COL_TEXT_MAIN, 0);
    lv_obj_center(lbl_stop);

    /* Bottom active project / folder label (y = 356) */
    s_lbl_hint = lv_label_create(s_console_layer);
    lv_obj_set_width(s_lbl_hint, 200);
    lv_label_set_long_mode(s_lbl_hint, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(s_lbl_hint, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(s_lbl_hint, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_hint, COL_TEXT_DIM, 0);
    lv_obj_align(s_lbl_hint, LV_ALIGN_TOP_MID, 0, 356);

    lv_obj_move_foreground(s_toast_lbl);
    update_dial_visuals();
    update_visual_states();
    update_contextual_buttons();
    s_last_tts_state = usb_composite_get_tts_state();
    update_tts_button_visuals(s_last_tts_state, false);

    trackpad_ui_init(scr, s_console_layer);
    create_wifi_panel(scr);
    create_volume_overlay(scr);

    s_toast_timer = lv_timer_create(toast_hide_cb, 1400, NULL);
    lv_timer_pause(s_toast_timer);

    s_refresh_timer = lv_timer_create(refresh_timer_cb, 50, NULL);
}
