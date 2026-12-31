#include "trackpad_ui.h"

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "esp_log.h"
#include "esp_timer.h"

#include "LVGL_Driver.h"
#include "Touch_SPD2010.h"
#include "qmi8658_imu.h"
#include "usb_composite.h"

static const char *TAG = "trackpad_ui";

/* Hardware orientation: 1 = USB-C port at bottom (y=411, 6 o'clock) */
#define USB_EDGE_AT_BOTTOM      1

#define TP_SCR_W                412
#define TP_SCR_H                412
#define TP_CENTER_X             206
#define TP_CENTER_Y             206

#define EDGE_SWIPE_HALF_W       95
#define EDGE_BOTTOM_Y_MIN       354
#define EDGE_TOP_Y_MAX          96
#define EDGE_TOP_HALF_W         125
#define EDGE_ENGAGE_DY          18
#define EDGE_OPEN_DIST          220.0f
#define EDGE_CLOSE_DY           100

#define RESTORE_BTN_W           156
#define RESTORE_BTN_H           44
#define RESTORE_BTN_Y           28

#define MODE_BTN_W              148
#define MODE_BTN_H              36
#define MODE_BTN_Y              348
#define MODE_HIT_HALF_W         128
#define MODE_HIT_MIN_Y          336

#define TP_POLL_MS              15
#define TP_ANIM_MS              180
#define TP_SETTLE_2TO1_US       45000
#define TP_TAP_MAX_US           200000
#define TP_TAP_MAX_MOVE_PX      12.0f
#define TP_DBL_TAP_WINDOW_US    280000
#define TP_DRAG_HOLD_US         150000
#define TP_DRAG_MOVE_PX         8.0f
#define TP_2F_TAP_MAX_US        260000
#define TP_2F_TAP_CENTROID_PX   16.0f
#define TP_2F_TAP_PINCH_PX      18.0f

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* Palette (consistent with antigravity_ui.c) */
#define TP_COL_BG               lv_color_hex(0x0B0F19)
#define TP_COL_TRACK            lv_color_hex(0x162033)
#define TP_COL_SURFACE          lv_color_hex(0x131B2E)
#define TP_COL_BORDER           lv_color_hex(0x334155)
#define TP_COL_CYAN             lv_color_hex(0x38BDF8)
#define TP_COL_AMBER            lv_color_hex(0xFCD34D)
#define TP_COL_GREEN            lv_color_hex(0x34D399)
#define TP_COL_VIOLET           lv_color_hex(0xA78BFA)
#define TP_COL_TEAL             lv_color_hex(0x2DD4BF)
#define TP_COL_RED              lv_color_hex(0xEF4444)
#define TP_COL_TEXT             lv_color_hex(0xF8FAFC)
#define TP_COL_DIM              lv_color_hex(0x94A3B8)

#define AIR_TAP_FREEZE_US       90000
#define AIR_TAP_MAX_US          220000
#define AIR_TAP_MAX_MOVE_PX     18.0f
#define AIR_RETICLE_RADIUS_PX   55.0f

typedef enum {
    TP_SUBMODE_AUTO = 0,
    TP_SUBMODE_MANUAL = 1,
    TP_SUBMODE_AIR = 2,
} tp_submode_t;

typedef enum {
    TP_VIEW_CONSOLE = 0,
    TP_VIEW_SWIPING_OPEN,
    TP_VIEW_ANIMATING_OPEN,
    TP_VIEW_OPEN,
    TP_VIEW_ANIMATING_CLOSE,
} tp_view_state_t;

static tp_view_state_t s_view = TP_VIEW_CONSOLE;
static bool s_capturing = false;
static tp_submode_t s_submode = TP_SUBMODE_AUTO;
static bool s_mic_rec = false;
static bool s_mic_paused = false;
static uint8_t s_pulse_tick = 0;

/* Air Mouse state */
static bool s_air_clutch_paused = false;
static int64_t s_air_freeze_until_us = 0;
static bool s_air_touch_2f = false;
static bool s_air_tune_open = false;
static uint8_t s_tune_gyro_tick = 0;
static uint8_t s_tune_flash_ticks = 0;

/* Air Mouse circular sensitivity dial state */
static bool s_tune_dial_active = false;
static float s_tune_dial_last_deg = 0.0f;
static float s_tune_dial_accum_deg = 0.0f;

/* Edge swipe state */
static bool s_edge_armed = false;
static bool s_edge_ignore_until_lift = false;
static int16_t s_edge_start_x = 0;
static int16_t s_edge_start_y = 0;
static int16_t s_edge_last_y = 0;
static int64_t s_edge_last_us = 0;
static float s_edge_vel_y = 0.0f; /* positive = moving upward */

/* Active trackpad touch state */
static uint32_t s_last_tp_seq = 0;
static uint8_t s_prev_count = 0;
static bool s_ignore_stroke = false;
static bool s_top_zone_touch = false;
static bool s_bottom_mode_touch = false;
static bool s_air_tune_touch = false;
static int64_t s_last_mode_toggle_us = 0;
static int64_t s_last_tune_open_us = 0;
static int16_t s_top_start_x = 0;
static int16_t s_top_start_y = 0;

static uint8_t s_id0 = 0xFF;
static int16_t s_prev_x0 = 0;
static int16_t s_prev_y0 = 0;
static int16_t s_down_x0 = 0;
static int16_t s_down_y0 = 0;
static int64_t s_down_us = 0;
static int64_t s_last_move_us = 0;
static float s_travel_1f = 0.0f;
static bool s_had_2f_this_stroke = false;

static int64_t s_last_tap_up_us = 0;
static bool s_drag_armed = false;
static bool s_is_dragging = false;
static int64_t s_settle_until_us = 0;

/* 2-finger state */
static uint8_t s_2f_id_a = 0xFF;
static uint8_t s_2f_id_b = 0xFF;
static float s_2f_prev_cx = 0.0f;
static float s_2f_prev_cy = 0.0f;
static float s_2f_prev_dist = 0.0f;
static float s_2f_travel_c = 0.0f;
static float s_2f_travel_p = 0.0f;

/* Feedback tracking */
static uint32_t s_last_fb_seq = 0;
static uint8_t s_cur_cmode = TP_CMODE_IDLE;

/* Widgets */
static lv_obj_t *s_console_layer = NULL;
static lv_obj_t *s_trackpad_layer = NULL;
static lv_obj_t *s_halo_arc = NULL;
static lv_obj_t *s_btn_restore = NULL;
static lv_obj_t *s_mic_dot = NULL;
static lv_obj_t *s_lbl_cmode = NULL;
static lv_obj_t *s_lbl_target = NULL;
static lv_obj_t *s_lbl_hint = NULL;
static lv_obj_t *s_btn_tp_mode = NULL;
static lv_obj_t *s_lbl_tp_mode = NULL;
static lv_obj_t *s_btn_air_tune = NULL;
static lv_obj_t *s_air_reticle = NULL;
static lv_obj_t *s_finger_dots[2] = {NULL, NULL};
static lv_timer_t *s_tp_timer = NULL;

/* Air Mouse tuner overlay widgets */
static lv_obj_t *s_air_tune_layer = NULL;
static lv_obj_t *s_tune_arc = NULL;
static lv_obj_t *s_lbl_h_src = NULL;
static lv_obj_t *s_lbl_v_src = NULL;
static lv_obj_t *s_lbl_gyro_live = NULL;
static lv_obj_t *s_lbl_sens = NULL;
static lv_obj_t *s_lbl_tune_sum = NULL;
static lv_obj_t *s_lbl_zero_btn = NULL;

static uint8_t submode_to_pc_arg(tp_submode_t m)
{
    return (m == TP_SUBMODE_AUTO) ? 0 : 1;
}

static void cycle_tp_mode(int64_t now_us);
static void open_air_tune_panel(int64_t now_us);

static void apply_slide_progress(float p)
{
    if (p < 0.0f) p = 0.0f;
    if (p > 1.0f) p = 1.0f;

    int16_t console_y = -(int16_t)(p * 240.0f);
    int16_t pad_y = (int16_t)((1.0f - p) * (float)TP_SCR_H);

    if (s_console_layer) {
        lv_obj_set_y(s_console_layer, console_y);
    }
    if (s_trackpad_layer) {
        lv_obj_set_y(s_trackpad_layer, pad_y);
    }
}

static void slide_anim_exec_cb(void *var, int32_t val)
{
    (void)var;
    apply_slide_progress((float)val / 1000.0f);
}

static void open_anim_ready_cb(lv_anim_t *a)
{
    (void)a;
    s_view = TP_VIEW_OPEN;
    s_capturing = true;
    apply_slide_progress(1.0f);
    if (s_console_layer) {
        lv_obj_add_flag(s_console_layer, LV_OBJ_FLAG_HIDDEN);
    }
    LVGL_Set_Touch_Period_Ms(12);
    qmi8658_air_set_active(s_submode == TP_SUBMODE_AIR);
    usb_composite_tp_set_mode(true, submode_to_pc_arg(s_submode), 0);
    ESP_LOGI(TAG, "Trackpad OPEN (submode=%d)", (int)s_submode);
}

static void close_anim_ready_cb(lv_anim_t *a)
{
    (void)a;
    s_view = TP_VIEW_CONSOLE;
    s_capturing = false;
    apply_slide_progress(0.0f);
    if (s_trackpad_layer) {
        lv_obj_add_flag(s_trackpad_layer, LV_OBJ_FLAG_HIDDEN);
    }
    if (s_console_layer) {
        lv_obj_clear_flag(s_console_layer, LV_OBJ_FLAG_HIDDEN);
    }
    LVGL_Set_Touch_Period_Ms(30);
    ESP_LOGI(TAG, "Trackpad CLOSED -> console restored");
}

static void start_slide_anim(float from_p, float to_p, lv_anim_ready_cb_t done_cb)
{
    lv_anim_del(s_trackpad_layer, slide_anim_exec_cb);
    if (fabsf(to_p - from_p) < 0.02f) {
        apply_slide_progress(to_p);
        if (done_cb) {
            done_cb(NULL);
        }
        return;
    }
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, s_trackpad_layer);
    lv_anim_set_exec_cb(&a, slide_anim_exec_cb);
    lv_anim_set_values(&a, (int32_t)(from_p * 1000.0f), (int32_t)(to_p * 1000.0f));
    lv_anim_set_time(&a, TP_ANIM_MS);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
    lv_anim_set_ready_cb(&a, done_cb);
    lv_anim_start(&a);
}

static void reset_touch_tracking(void)
{
    s_prev_count = 0;
    s_ignore_stroke = false;
    s_top_zone_touch = false;
    s_bottom_mode_touch = false;
    s_air_tune_touch = false;
    if (s_btn_tp_mode) {
        lv_obj_clear_state(s_btn_tp_mode, LV_STATE_PRESSED);
    }
    if (s_btn_air_tune) {
        lv_obj_clear_state(s_btn_air_tune, LV_STATE_PRESSED);
    }
    s_id0 = 0xFF;
    s_2f_id_a = 0xFF;
    s_2f_id_b = 0xFF;
    s_had_2f_this_stroke = false;
    s_travel_1f = 0.0f;
    s_2f_travel_c = 0.0f;
    s_2f_travel_p = 0.0f;
    s_drag_armed = false;
    s_is_dragging = false;
    s_settle_until_us = 0;
    s_air_clutch_paused = false;
    s_air_freeze_until_us = 0;
    s_air_touch_2f = false;
    for (int i = 0; i < 2; i++) {
        if (s_finger_dots[i]) {
            lv_obj_add_flag(s_finger_dots[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
}

static void update_mode_pill_ui(void)
{
    if (!s_lbl_tp_mode || !s_btn_tp_mode) {
        return;
    }
    if (s_submode == TP_SUBMODE_AIR) {
        lv_label_set_text(s_lbl_tp_mode, "AIR MOUSE");
        lv_obj_set_style_text_color(s_lbl_tp_mode, TP_COL_TEAL, 0);
        lv_obj_set_style_border_color(s_btn_tp_mode, TP_COL_TEAL, 0);
        if (s_air_reticle) lv_obj_clear_flag(s_air_reticle, LV_OBJ_FLAG_HIDDEN);
        if (s_btn_air_tune) lv_obj_clear_flag(s_btn_air_tune, LV_OBJ_FLAG_HIDDEN);
        if (s_lbl_hint) lv_label_set_text(s_lbl_hint, "Tap: Clic | Manten: Pausa");
    } else if (s_submode == TP_SUBMODE_MANUAL) {
        lv_label_set_text(s_lbl_tp_mode, "SOLO MANUAL");
        lv_obj_set_style_text_color(s_lbl_tp_mode, TP_COL_AMBER, 0);
        lv_obj_set_style_border_color(s_btn_tp_mode, TP_COL_AMBER, 0);
        if (s_air_reticle) lv_obj_add_flag(s_air_reticle, LV_OBJ_FLAG_HIDDEN);
        if (s_btn_air_tune) lv_obj_add_flag(s_btn_air_tune, LV_OBJ_FLAG_HIDDEN);
        if (s_lbl_hint) lv_label_set_text(s_lbl_hint, "1D: Mover/Tap | 2D: Scroll/Zoom");
    } else {
        lv_label_set_text(s_lbl_tp_mode, "AUTO IMAN");
        lv_obj_set_style_text_color(s_lbl_tp_mode, TP_COL_CYAN, 0);
        lv_obj_set_style_border_color(s_btn_tp_mode, TP_COL_BORDER, 0);
        if (s_air_reticle) lv_obj_add_flag(s_air_reticle, LV_OBJ_FLAG_HIDDEN);
        if (s_btn_air_tune) lv_obj_add_flag(s_btn_air_tune, LV_OBJ_FLAG_HIDDEN);
        if (s_lbl_hint) lv_label_set_text(s_lbl_hint, "1D: Mover/Tap | 2D: Scroll/Zoom");
    }
}

static void apply_cursor_mode_visual(uint8_t cmode, uint8_t angle_deg_u8, const char *label)
{
    if (s_submode == TP_SUBMODE_AIR) {
        lv_color_t col = s_is_dragging ? TP_COL_GREEN : (s_air_clutch_paused ? TP_COL_AMBER : TP_COL_TEAL);
        const char *title = s_is_dragging ? "ARRASTRE" : (s_air_clutch_paused ? "PAUSA" : "AIR MOUSE");
        const char *sub = s_is_dragging ? "Suelta para fijar" : (s_air_clutch_paused ? "CLUTCH (acomoda mano)" : "Apunta como Magic Remote");
        if (s_lbl_cmode) {
            lv_label_set_text(s_lbl_cmode, title);
            lv_obj_set_style_text_color(s_lbl_cmode, col, 0);
        }
        if (s_lbl_target) {
            lv_label_set_text(s_lbl_target, sub);
            lv_obj_set_style_text_color(s_lbl_target, TP_COL_DIM, 0);
        }
        if (s_halo_arc) {
            lv_obj_set_style_arc_color(s_halo_arc, col, LV_PART_INDICATOR);
            lv_arc_set_angles(s_halo_arc, 0, 360);
            lv_arc_set_rotation(s_halo_arc, 270);
        }
        return;
    }

    s_cur_cmode = cmode;
    lv_color_t col = TP_COL_CYAN;
    const char *title = "IMAN";
    bool directional = false;

    switch (cmode) {
    case TP_CMODE_MANUAL:
        col = TP_COL_AMBER;
        title = "MANUAL";
        break;
    case TP_CMODE_DRAG:
        col = TP_COL_GREEN;
        title = "ARRASTRE";
        break;
    case TP_CMODE_PINCH:
        col = TP_COL_VIOLET;
        title = "ZOOM";
        break;
    case TP_CMODE_SCROLL:
        col = TP_COL_VIOLET;
        title = "SCROLL";
        break;
    case TP_CMODE_MAGNETIC:
        col = TP_COL_CYAN;
        title = "IMAN";
        directional = true;
        break;
    case TP_CMODE_IDLE:
    default:
        col = (s_submode == TP_SUBMODE_MANUAL) ? TP_COL_AMBER : TP_COL_CYAN;
        title = (s_submode == TP_SUBMODE_MANUAL) ? "MANUAL" : "IMAN";
        break;
    }

    if (s_lbl_cmode) {
        lv_label_set_text(s_lbl_cmode, title);
        lv_obj_set_style_text_color(s_lbl_cmode, col, 0);
    }
    if (s_lbl_target) {
        if (label && label[0] != '\0') {
            lv_label_set_text(s_lbl_target, label);
            lv_obj_set_style_text_color(s_lbl_target, TP_COL_TEXT, 0);
        } else if (cmode == TP_CMODE_MANUAL) {
            lv_label_set_text(s_lbl_target, "Flechita libre");
            lv_obj_set_style_text_color(s_lbl_target, TP_COL_DIM, 0);
        } else {
            lv_label_set_text(s_lbl_target, "Listo");
            lv_obj_set_style_text_color(s_lbl_target, TP_COL_DIM, 0);
        }
    }
    if (s_halo_arc) {
        lv_obj_set_style_arc_color(s_halo_arc, col, LV_PART_INDICATOR);
        if (directional) {
            float deg = ((float)angle_deg_u8 * 360.0f) / 255.0f;
            /* Screen angle (0=right, 90=down) aligns with LVGL arc angle */
            int16_t rot = (int16_t)(deg - 24.0f);
            while (rot < 0) rot += 360;
            while (rot >= 360) rot -= 360;
            lv_arc_set_angles(s_halo_arc, 0, 48);
            lv_arc_set_rotation(s_halo_arc, (uint16_t)rot);
        } else {
            lv_arc_set_angles(s_halo_arc, 0, 360);
            lv_arc_set_rotation(s_halo_arc, 270);
        }
    }
    for (int i = 0; i < 2; i++) {
        if (s_finger_dots[i]) {
            lv_obj_set_style_bg_color(s_finger_dots[i], col, 0);
        }
    }
}

static uint8_t calc_angle_q8(float dx, float dy)
{
    float rad = atan2f(dy, dx);
    float norm = (rad + (float)M_PI) / (2.0f * (float)M_PI);
    int v = (int)lroundf(norm * 255.0f);
    if (v < 0) v = 0;
    if (v > 255) v = 255;
    return (uint8_t)v;
}

static bool is_in_usb_edge(int16_t x, int16_t y)
{
#if USB_EDGE_AT_BOTTOM
    return (y >= EDGE_BOTTOM_Y_MIN) && (abs((int)x - TP_CENTER_X) <= EDGE_SWIPE_HALF_W);
#else
    return (y <= EDGE_TOP_Y_MAX) && (abs((int)x - TP_CENTER_X) <= EDGE_SWIPE_HALF_W);
#endif
}

static bool is_in_top_restore_zone(int16_t x, int16_t y)
{
    return (y <= EDGE_TOP_Y_MAX) && (abs((int)x - TP_CENTER_X) <= EDGE_TOP_HALF_W);
}

static bool is_in_mode_btn(int16_t x, int16_t y)
{
    return (y >= MODE_HIT_MIN_Y) && (abs((int)x - TP_CENTER_X) <= MODE_HIT_HALF_W);
}

static void update_finger_dots(const tp_multi_frame_t *f)
{
    for (int i = 0; i < 2; i++) {
        if (!s_finger_dots[i]) continue;
        if (i < f->count && !s_ignore_stroke) {
            lv_obj_set_pos(s_finger_dots[i], (int16_t)f->pts[i].x - 14, (int16_t)f->pts[i].y - 14);
            lv_obj_clear_flag(s_finger_dots[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(s_finger_dots[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
}

static bool is_in_air_tune_btn(int16_t x, int16_t y)
{
    return (s_submode == TP_SUBMODE_AIR) && (y >= 290) && (y <= 335) &&
           (abs((int)x - TP_CENTER_X) <= 100);
}

static void refresh_tune_ui(void)
{
    air_mouse_cfg_t cfg;
    qmi8658_air_get_cfg(&cfg);
    char buf[40];

    if (s_lbl_h_src) {
        snprintf(buf, sizeof(buf), "H: %s%s", cfg.h_inv ? "-" : "+", qmi8658_air_src_name(cfg.h_src));
        lv_label_set_text(s_lbl_h_src, buf);
    }
    if (s_lbl_v_src) {
        snprintf(buf, sizeof(buf), "V: %s%s", cfg.v_inv ? "-" : "+", qmi8658_air_src_name(cfg.v_src));
        lv_label_set_text(s_lbl_v_src, buf);
    }
    if (s_lbl_sens) {
        snprintf(buf, sizeof(buf), "SENS %u.%ux", (unsigned)(cfg.sens_x10 / 10), (unsigned)(cfg.sens_x10 % 10));
        lv_label_set_text(s_lbl_sens, buf);
    }
    if (s_lbl_tune_sum) {
        snprintf(buf, sizeof(buf), "H:%s%s V:%s%s %u.%ux",
                 cfg.h_inv ? "-" : "+", qmi8658_air_src_name(cfg.h_src),
                 cfg.v_inv ? "-" : "+", qmi8658_air_src_name(cfg.v_src),
                 (unsigned)(cfg.sens_x10 / 10), (unsigned)(cfg.sens_x10 % 10));
        lv_label_set_text(s_lbl_tune_sum, buf);
    }
    if (s_tune_arc) {
        int span = ((int)(cfg.sens_x10 - AIR_SENS_X10_MIN) * 300) / (AIR_SENS_X10_MAX - AIR_SENS_X10_MIN);
        if (span < 8) span = 8;
        if (span > 300) span = 300;
        lv_arc_set_angles(s_tune_arc, 0, (uint16_t)span);
    }
}

static void open_air_tune_panel(int64_t now_us)
{
    if (!s_air_tune_layer || s_air_tune_open) return;
    if ((now_us - s_last_tune_open_us) < 350000) return;
    s_last_tune_open_us = now_us;
    reset_touch_tracking();
    s_air_tune_open = true;
    refresh_tune_ui();
    lv_obj_clear_flag(s_air_tune_layer, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(s_air_tune_layer);
    ESP_LOGI(TAG, "Air Mouse tuner OPEN");
}

static void on_air_tune_open_clicked(lv_event_t *e)
{
    (void)e;
    open_air_tune_panel(esp_timer_get_time());
}

static void on_air_tune_save_clicked(lv_event_t *e)
{
    (void)e;
    qmi8658_air_save_nvs();
    s_air_tune_open = false;
    s_tune_dial_active = false;
    reset_touch_tracking();
    if (s_air_tune_layer) {
        lv_obj_add_flag(s_air_tune_layer, LV_OBJ_FLAG_HIDDEN);
    }
    qmi8658_imu_reset_filter();
    apply_cursor_mode_visual(TP_CMODE_MANUAL, 0, NULL);
    ESP_LOGI(TAG, "Air Mouse tuner SAVED & CLOSED");
}

static void on_tune_h_src(lv_event_t *e)
{
    (void)e;
    air_mouse_cfg_t cfg;
    qmi8658_air_get_cfg(&cfg);
    cfg.h_src = (uint8_t)((cfg.h_src + 1) % AIR_SRC_COUNT);
    qmi8658_air_set_cfg(&cfg);
    refresh_tune_ui();
}

static void on_tune_h_inv(lv_event_t *e)
{
    (void)e;
    air_mouse_cfg_t cfg;
    qmi8658_air_get_cfg(&cfg);
    cfg.h_inv = !cfg.h_inv;
    qmi8658_air_set_cfg(&cfg);
    refresh_tune_ui();
}

static void on_tune_v_src(lv_event_t *e)
{
    (void)e;
    air_mouse_cfg_t cfg;
    qmi8658_air_get_cfg(&cfg);
    cfg.v_src = (uint8_t)((cfg.v_src + 1) % AIR_SRC_COUNT);
    qmi8658_air_set_cfg(&cfg);
    refresh_tune_ui();
}

static void on_tune_v_inv(lv_event_t *e)
{
    (void)e;
    air_mouse_cfg_t cfg;
    qmi8658_air_get_cfg(&cfg);
    cfg.v_inv = !cfg.v_inv;
    qmi8658_air_set_cfg(&cfg);
    refresh_tune_ui();
}

static void adjust_sens_step(int delta)
{
    air_mouse_cfg_t cfg;
    qmi8658_air_get_cfg(&cfg);
    int v = (int)cfg.sens_x10 + delta;
    if (v < AIR_SENS_X10_MIN) v = AIR_SENS_X10_MIN;
    if (v > AIR_SENS_X10_MAX) v = AIR_SENS_X10_MAX;
    cfg.sens_x10 = (uint8_t)v;
    qmi8658_air_set_cfg(&cfg);
    refresh_tune_ui();
}

static void on_tune_sens_minus(lv_event_t *e)
{
    (void)e;
    adjust_sens_step(-1);
}

static void on_tune_sens_plus(lv_event_t *e)
{
    (void)e;
    adjust_sens_step(1);
}

static void on_tune_zero(lv_event_t *e)
{
    (void)e;
    qmi8658_imu_zero_bias_now();
    if (s_lbl_zero_btn) {
        lv_label_set_text(s_lbl_zero_btn, "CALIBRADO");
        s_tune_flash_ticks = 45;
    }
}

static void on_tune_reset(lv_event_t *e)
{
    (void)e;
    qmi8658_air_reset_defaults();
    refresh_tune_ui();
}

static void on_tune_rim_dial(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    lv_indev_t *indev = lv_indev_get_act();
    if (!indev) return;

    lv_point_t pt;
    lv_indev_get_point(indev, &pt);
    float dx = (float)pt.x - (float)TP_CENTER_X;
    float dy = (float)pt.y - (float)TP_CENTER_Y;
    float r = sqrtf(dx * dx + dy * dy);

    if (code == LV_EVENT_PRESSED) {
        if (r >= 152.0f) {
            s_tune_dial_active = true;
            s_tune_dial_last_deg = atan2f(dy, dx) * (180.0f / (float)M_PI);
            s_tune_dial_accum_deg = 0.0f;
        } else {
            s_tune_dial_active = false;
        }
    } else if (code == LV_EVENT_PRESSING && s_tune_dial_active) {
        float cur = atan2f(dy, dx) * (180.0f / (float)M_PI);
        float delta = cur - s_tune_dial_last_deg;
        while (delta > 180.0f) delta -= 360.0f;
        while (delta <= -180.0f) delta += 360.0f;
        s_tune_dial_last_deg = cur;
        s_tune_dial_accum_deg += delta;

        while (s_tune_dial_accum_deg >= 9.0f) {
            s_tune_dial_accum_deg -= 9.0f;
            adjust_sens_step(1);
        }
        while (s_tune_dial_accum_deg <= -9.0f) {
            s_tune_dial_accum_deg += 9.0f;
            adjust_sens_step(-1);
        }
    } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
        s_tune_dial_active = false;
    }
}

static void process_open_trackpad(const tp_multi_frame_t *f, int64_t now_us)
{
    bool is_air = (s_submode == TP_SUBMODE_AIR);
    uint8_t base_flags = (s_submode != TP_SUBMODE_AUTO) ? TP_FLAG_MANUAL_REQ : 0;

    if (f->count == 0) {
        if (s_top_zone_touch) {
            int64_t held_us = now_us - s_down_us;
            int16_t sdy = s_prev_y0 - s_top_start_y;
            bool is_tap = (s_travel_1f < 28.0f && held_us <= 700000);
            bool is_short_swipe = (sdy >= 85);
            reset_touch_tracking();
            update_finger_dots(f);
            if (is_tap || is_short_swipe) {
                trackpad_ui_close();
            }
            return;
        }
        if (s_bottom_mode_touch) {
            bool is_tap = (s_travel_1f < 36.0f && (now_us - s_down_us) <= 700000);
            reset_touch_tracking();
            update_finger_dots(f);
            if (is_tap) {
                cycle_tp_mode(now_us);
            }
            return;
        }
        if (s_air_tune_touch) {
            bool is_tap = (s_travel_1f < 36.0f && (now_us - s_down_us) <= 700000);
            reset_touch_tracking();
            update_finger_dots(f);
            if (is_tap) {
                open_air_tune_panel(now_us);
            }
            return;
        }
        if (s_prev_count > 0 && !s_ignore_stroke) {
            int64_t held_us = now_us - s_down_us;
            if (s_is_dragging) {
                usb_composite_tp_push_gesture(TP_GESTURE_DRAG_END, 0, 0);
                usb_composite_tp_push_frame((uint8_t)(base_flags | TP_FLAG_LAST_FRAME),
                                            0, 0, 0, 0, 0, 0,
                                            (uint16_t)s_prev_x0, (uint16_t)s_prev_y0, 0, 0);
            } else if (s_had_2f_this_stroke) {
                if (held_us <= TP_2F_TAP_MAX_US &&
                    s_2f_travel_c < TP_2F_TAP_CENTROID_PX &&
                    s_2f_travel_p < TP_2F_TAP_PINCH_PX) {
                    usb_composite_tp_push_gesture(TP_GESTURE_TAP_RIGHT, 0, 0);
                }
                usb_composite_tp_push_frame((uint8_t)(base_flags | TP_FLAG_LAST_FRAME),
                                            0, 0, 0, 0, 0, 0,
                                            (uint16_t)s_prev_x0, (uint16_t)s_prev_y0, 0, 0);
            } else {
                int64_t tap_us = is_air ? AIR_TAP_MAX_US : TP_TAP_MAX_US;
                float tap_px = is_air ? AIR_TAP_MAX_MOVE_PX : TP_TAP_MAX_MOVE_PX;
                if (held_us <= tap_us && s_travel_1f < tap_px) {
                    usb_composite_tp_push_gesture(TP_GESTURE_TAP_LEFT, 0, 0);
                    s_last_tap_up_us = now_us;
                }
                usb_composite_tp_push_frame((uint8_t)(base_flags | TP_FLAG_LAST_FRAME),
                                            0, 0, 0, 0, 0, 0,
                                            (uint16_t)s_prev_x0, (uint16_t)s_prev_y0, 0, 0);
            }
        }
        bool was_clutch = s_air_clutch_paused || s_is_dragging;
        reset_touch_tracking();
        update_finger_dots(f);
        if (is_air && was_clutch) {
            apply_cursor_mode_visual(TP_CMODE_MANUAL, 0, NULL);
        }
        return;
    }

    /* New touch down from idle */
    if (s_prev_count == 0) {
        int16_t x0 = (int16_t)f->pts[0].x;
        int16_t y0 = (int16_t)f->pts[0].y;
        s_down_x0 = x0;
        s_down_y0 = y0;
        s_down_us = now_us;
        s_last_move_us = now_us;
        s_travel_1f = 0.0f;
        s_2f_travel_c = 0.0f;
        s_2f_travel_p = 0.0f;
        s_had_2f_this_stroke = false;
        s_is_dragging = false;

        if (f->count == 1 && is_in_top_restore_zone(x0, y0)) {
            s_top_zone_touch = true;
            s_ignore_stroke = false;
            s_top_start_x = x0;
            s_top_start_y = y0;
            s_prev_x0 = x0;
            s_prev_y0 = y0;
            s_prev_count = 1;
            update_finger_dots(f);
            return;
        }

        if (f->count == 1 && is_in_mode_btn(x0, y0)) {
            s_bottom_mode_touch = true;
            s_ignore_stroke = true;
            s_prev_x0 = x0;
            s_prev_y0 = y0;
            s_prev_count = 1;
            if (s_btn_tp_mode) {
                lv_obj_add_state(s_btn_tp_mode, LV_STATE_PRESSED);
            }
            update_finger_dots(f);
            return;
        }
        if (f->count == 1 && is_in_air_tune_btn(x0, y0)) {
            s_air_tune_touch = true;
            s_ignore_stroke = true;
            s_prev_x0 = x0;
            s_prev_y0 = y0;
            s_prev_count = 1;
            if (s_btn_air_tune) {
                lv_obj_add_state(s_btn_air_tune, LV_STATE_PRESSED);
            }
            update_finger_dots(f);
            return;
        }
        if (is_in_mode_btn(x0, y0) || is_in_air_tune_btn(x0, y0)) {
            s_ignore_stroke = true;
            s_prev_count = f->count;
            update_finger_dots(f);
            return;
        }

        s_ignore_stroke = false;
        s_top_zone_touch = false;
        s_air_clutch_paused = false;
        s_air_touch_2f = false;
        if (is_air && f->count == 1) {
            /* Freeze gyro briefly so tapping screen to click never wiggles the cursor */
            s_air_freeze_until_us = now_us + AIR_TAP_FREEZE_US;
        }
        s_drag_armed = (f->count == 1 && s_last_tap_up_us > 0 &&
                        (now_us - s_last_tap_up_us) <= TP_DBL_TAP_WINDOW_US);
    }

    if (s_top_zone_touch) {
        if (f->count == 1) {
            int16_t x = (int16_t)f->pts[0].x;
            int16_t y = (int16_t)f->pts[0].y;
            int16_t step_dx = x - s_prev_x0;
            int16_t step_dy = y - s_prev_y0;
            s_travel_1f += sqrtf((float)(step_dx * step_dx + step_dy * step_dy));
            s_prev_x0 = x;
            s_prev_y0 = y;
            update_finger_dots(f);

            int16_t sdx = x - s_top_start_x;
            int16_t sdy = y - s_top_start_y;
            if (sdy >= EDGE_CLOSE_DY && (float)sdy > 1.3f * fabsf((float)sdx)) {
                trackpad_ui_close();
                return;
            }
        }
        s_prev_count = f->count;
        return;
    }

    if (s_bottom_mode_touch || s_air_tune_touch) {
        if (f->count == 1) {
            int16_t x = (int16_t)f->pts[0].x;
            int16_t y = (int16_t)f->pts[0].y;
            int16_t step_dx = x - s_prev_x0;
            int16_t step_dy = y - s_prev_y0;
            s_travel_1f += sqrtf((float)(step_dx * step_dx + step_dy * step_dy));
            s_prev_x0 = x;
            s_prev_y0 = y;
            update_finger_dots(f);
        } else if (f->count >= 2) {
            s_bottom_mode_touch = false;
            s_air_tune_touch = false;
            if (s_btn_tp_mode) {
                lv_obj_clear_state(s_btn_tp_mode, LV_STATE_PRESSED);
            }
            if (s_btn_air_tune) {
                lv_obj_clear_state(s_btn_air_tune, LV_STATE_PRESSED);
            }
        }
        s_prev_count = f->count;
        return;
    }

    if (s_ignore_stroke) {
        s_prev_count = f->count;
        return;
    }

    update_finger_dots(f);

    /* Two-finger path: 2D scroll + pinch-to-zoom + 2F tap */
    if (f->count >= 2) {
        s_top_zone_touch = false;
        s_drag_armed = false;
        s_air_touch_2f = true;
        s_air_clutch_paused = false;
        if (s_is_dragging) {
            s_is_dragging = false;
            usb_composite_tp_push_gesture(TP_GESTURE_DRAG_END, 0, 0);
        }

        tp_multi_pt_t pta = f->pts[0];
        tp_multi_pt_t ptb = f->pts[1];
        float cx = 0.5f * ((float)pta.x + (float)ptb.x);
        float cy = 0.5f * ((float)pta.y + (float)ptb.y);
        float ddx = (float)ptb.x - (float)pta.x;
        float ddy = (float)ptb.y - (float)pta.y;
        float dist = sqrtf(ddx * ddx + ddy * ddy);

        bool first_2f = !s_had_2f_this_stroke || (s_2f_id_a != pta.id) || (s_2f_id_b != ptb.id);
        s_had_2f_this_stroke = true;

        if (first_2f) {
            s_2f_id_a = pta.id;
            s_2f_id_b = ptb.id;
            s_2f_prev_cx = cx;
            s_2f_prev_cy = cy;
            s_2f_prev_dist = dist;
            s_down_us = now_us;
            usb_composite_tp_push_frame(
                (uint8_t)(base_flags | TP_FLAG_TOUCH_ACTIVE | TP_FLAG_TWO_FINGER | TP_FLAG_FIRST_FRAME),
                f->count, 0, 0, 0, 0, 0,
                (uint16_t)cx, (uint16_t)cy, 0, 0);
        } else {
            float scx = cx - s_2f_prev_cx;
            float scy = cy - s_2f_prev_cy;
            float ddist = dist - s_2f_prev_dist;
            s_2f_prev_cx = cx;
            s_2f_prev_cy = cy;
            s_2f_prev_dist = dist;

            s_2f_travel_c += sqrtf(scx * scx + scy * scy);
            s_2f_travel_p += fabsf(ddist);

            int32_t sx_i = (int32_t)lroundf(scx);
            int32_t sy_i = (int32_t)lroundf(scy);
            if (sx_i > 127) sx_i = 127;
            if (sx_i < -127) sx_i = -127;
            if (sy_i > 127) sy_i = 127;
            if (sy_i < -127) sy_i = -127;
            int16_t pinch_i = (int16_t)lroundf(ddist);

            if (sx_i != 0 || sy_i != 0 || pinch_i != 0) {
                usb_composite_tp_push_frame(
                    (uint8_t)(base_flags | TP_FLAG_TOUCH_ACTIVE | TP_FLAG_TWO_FINGER),
                    f->count, 0, 0, (int8_t)sx_i, (int8_t)sy_i, pinch_i,
                    (uint16_t)cx, (uint16_t)cy, 0, 0);
            }
        }
        s_prev_x0 = (int16_t)cx;
        s_prev_y0 = (int16_t)cy;
        s_prev_count = f->count;
        return;
    }

    /* Single-finger path */
    s_air_touch_2f = false;
    if (s_prev_count >= 2) {
        s_settle_until_us = now_us + TP_SETTLE_2TO1_US;
        s_id0 = f->pts[0].id;
        s_prev_x0 = (int16_t)f->pts[0].x;
        s_prev_y0 = (int16_t)f->pts[0].y;
        s_last_move_us = now_us;
        s_prev_count = f->count;
        return;
    }

    tp_multi_pt_t pt = f->pts[0];
    int16_t x = (int16_t)pt.x;
    int16_t y = (int16_t)pt.y;

    if (now_us < s_settle_until_us) {
        s_prev_x0 = x;
        s_prev_y0 = y;
        s_last_move_us = now_us;
        s_prev_count = f->count;
        return;
    }

    bool first_1f = (s_prev_count == 0) || (s_id0 != pt.id);
    if (first_1f) {
        s_id0 = pt.id;
        s_prev_x0 = x;
        s_prev_y0 = y;
        s_last_move_us = now_us;
        usb_composite_tp_push_frame(
            (uint8_t)(base_flags | TP_FLAG_TOUCH_ACTIVE | TP_FLAG_FIRST_FRAME),
            1, 0, 0, 0, 0, 0, (uint16_t)x, (uint16_t)y, 0, 0);
        s_prev_count = 1;
        return;
    }

    int16_t dx = x - s_prev_x0;
    int16_t dy = y - s_prev_y0;
    s_prev_x0 = x;
    s_prev_y0 = y;

    float step_px = sqrtf((float)(dx * dx + dy * dy));
    s_travel_1f += step_px;

    int64_t dt_us = now_us - s_last_move_us;
    if (dt_us < 1000) dt_us = 1000;
    s_last_move_us = now_us;
    float px_per_ms = step_px / ((float)dt_us / 1000.0f);
    int sp = (int)lroundf(px_per_ms * 100.0f);
    if (sp < 0) sp = 0;
    if (sp > 255) sp = 255;
    uint8_t ang = (step_px >= 1.0f) ? calc_angle_q8((float)dx, (float)dy) : 0;

    /* Promote double-tap-and-hold/move to drag */
    if (s_drag_armed && !s_is_dragging) {
        if (s_travel_1f >= TP_DRAG_MOVE_PX || (now_us - s_down_us) >= TP_DRAG_HOLD_US) {
            s_is_dragging = true;
            s_drag_armed = false;
            usb_composite_tp_push_gesture(TP_GESTURE_DRAG_START, 0, 0);
            if (is_air) {
                apply_cursor_mode_visual(TP_CMODE_DRAG, 0, NULL);
            }
        }
    }

    if (is_air) {
        /* In Air Mouse mode, 1F hold (without double-tap drag) acts as wrist-reposition CLUTCH */
        if (!s_is_dragging && !s_drag_armed && (now_us - s_down_us) >= AIR_TAP_MAX_US) {
            if (!s_air_clutch_paused) {
                s_air_clutch_paused = true;
                apply_cursor_mode_visual(TP_CMODE_MANUAL, 0, NULL);
            }
        }
        s_prev_count = 1;
        return;
    }

    uint8_t flags = (uint8_t)(base_flags | TP_FLAG_TOUCH_ACTIVE | (s_is_dragging ? TP_FLAG_DRAGGING : 0));
    if (dx != 0 || dy != 0) {
        usb_composite_tp_push_frame(flags, 1, dx, dy, 0, 0, 0,
                                    (uint16_t)x, (uint16_t)y, (uint8_t)sp, ang);
    }

    s_prev_count = 1;
}

static void process_console_edge_swipe(const tp_multi_frame_t *f, int64_t now_us)
{
    if (f->count == 0) {
        if (s_view == TP_VIEW_SWIPING_OPEN) {
            float p = ((float)(s_edge_start_y - s_edge_last_y)) / EDGE_OPEN_DIST;
#if !USB_EDGE_AT_BOTTOM
            p = ((float)(s_edge_last_y - s_edge_start_y)) / EDGE_OPEN_DIST;
#endif
            if (p < 0.0f) p = 0.0f;
            if (p > 1.0f) p = 1.0f;
            if (p >= 0.45f || s_edge_vel_y > 0.65f) {
                s_view = TP_VIEW_ANIMATING_OPEN;
                start_slide_anim(p, 1.0f, open_anim_ready_cb);
            } else {
                s_view = TP_VIEW_ANIMATING_CLOSE;
                start_slide_anim(p, 0.0f, close_anim_ready_cb);
            }
        }
        s_edge_armed = false;
        s_edge_ignore_until_lift = false;
        s_edge_vel_y = 0.0f;
        return;
    }

    if (s_edge_ignore_until_lift) {
        return;
    }

    /* Multi-finger on console aborts edge-swipe candidate */
    if (f->count > 1) {
        if (s_view == TP_VIEW_SWIPING_OPEN) {
            float p = ((float)(s_edge_start_y - s_edge_last_y)) / EDGE_OPEN_DIST;
#if !USB_EDGE_AT_BOTTOM
            p = ((float)(s_edge_last_y - s_edge_start_y)) / EDGE_OPEN_DIST;
#endif
            s_view = TP_VIEW_ANIMATING_CLOSE;
            start_slide_anim(p, 0.0f, close_anim_ready_cb);
        }
        s_edge_armed = false;
        s_edge_ignore_until_lift = true;
        return;
    }

    int16_t x = (int16_t)f->pts[0].x;
    int16_t y = (int16_t)f->pts[0].y;

    if (!s_edge_armed && s_view == TP_VIEW_CONSOLE) {
        if (is_in_usb_edge(x, y)) {
            s_edge_armed = true;
            s_edge_start_x = x;
            s_edge_start_y = y;
            s_edge_last_y = y;
            s_edge_last_us = now_us;
            s_edge_vel_y = 0.0f;
        } else {
            s_edge_ignore_until_lift = true;
        }
        return;
    }

    int16_t dx = x - s_edge_start_x;
#if USB_EDGE_AT_BOTTOM
    int16_t inward = s_edge_start_y - y;
    int16_t step_in = s_edge_last_y - y;
#else
    int16_t inward = y - s_edge_start_y;
    int16_t step_in = y - s_edge_last_y;
#endif
    int64_t dt_us = now_us - s_edge_last_us;
    if (dt_us >= 1000) {
        float inst_v = (float)step_in / ((float)dt_us / 1000.0f);
        s_edge_vel_y = 0.55f * inst_v + 0.45f * s_edge_vel_y;
        s_edge_last_us = now_us;
    }
    s_edge_last_y = y;

    if (s_view == TP_VIEW_CONSOLE && s_edge_armed) {
        if (inward >= EDGE_ENGAGE_DY && (float)inward > 1.5f * fabsf((float)dx)) {
            s_view = TP_VIEW_SWIPING_OPEN;
            s_capturing = true;
            if (s_trackpad_layer) {
                lv_obj_clear_flag(s_trackpad_layer, LV_OBJ_FLAG_HIDDEN);
                lv_obj_move_foreground(s_trackpad_layer);
            }
            apply_cursor_mode_visual((s_submode == TP_SUBMODE_AUTO) ? TP_CMODE_IDLE : TP_CMODE_MANUAL, 0, NULL);
        } else if (fabsf((float)dx) > 36.0f && inward < EDGE_ENGAGE_DY) {
            /* User is turning the rotary rim dial horizontally, not swiping up */
            s_edge_armed = false;
            s_edge_ignore_until_lift = true;
            return;
        }
    }

    if (s_view == TP_VIEW_SWIPING_OPEN) {
        float p = (float)inward / EDGE_OPEN_DIST;
        apply_slide_progress(p);
    }
}

static void tp_timer_cb(lv_timer_t *timer)
{
    (void)timer;
    tp_multi_frame_t frame = {0};
    Touch_Get_Multi(&frame);
    int64_t now_us = esp_timer_get_time();

    /* Pulse recording LED dot on restore pill while trackpad is visible */
    if (s_mic_dot && s_view != TP_VIEW_CONSOLE) {
        s_pulse_tick++;
        if (s_mic_rec) {
            bool bright = ((s_pulse_tick / 12) % 2) == 0;
            lv_obj_set_style_bg_color(s_mic_dot, bright ? TP_COL_RED : lv_color_hex(0x7F1D1D), 0);
        } else if (s_mic_paused) {
            lv_obj_set_style_bg_color(s_mic_dot, TP_COL_AMBER, 0);
        } else {
            lv_obj_set_style_bg_color(s_mic_dot, lv_color_hex(0x475569), 0);
        }
    }

    /* Pull PC feedback packet (snap angle, target label, manual rectification) */
    if (s_view == TP_VIEW_OPEN) {
        tp_feedback_t fb;
        if (usb_composite_tp_get_feedback(&fb, &s_last_fb_seq)) {
            apply_cursor_mode_visual(fb.cursor_mode, fb.angle_deg_u8, fb.label);
        }
    }

    if (s_view == TP_VIEW_ANIMATING_OPEN || s_view == TP_VIEW_ANIMATING_CLOSE) {
        return;
    }

    if (s_view == TP_VIEW_CONSOLE || s_view == TP_VIEW_SWIPING_OPEN) {
        if (frame.seq != s_last_tp_seq || frame.count == 0) {
            s_last_tp_seq = frame.seq;
            process_console_edge_swipe(&frame, now_us);
        }
        return;
    }

    /* TP_VIEW_OPEN */
    if (!s_air_tune_open) {
        if (frame.seq != s_last_tp_seq || (frame.count == 0 && s_prev_count > 0) ||
            (s_drag_armed && !s_is_dragging && (now_us - s_down_us) >= TP_DRAG_HOLD_US) ||
            (s_submode == TP_SUBMODE_AIR && frame.count == 1 && !s_is_dragging && !s_drag_armed &&
             !s_air_clutch_paused && (now_us - s_down_us) >= AIR_TAP_MAX_US)) {
            s_last_tp_seq = frame.seq;
            process_open_trackpad(&frame, now_us);
        }
    } else if (s_tune_flash_ticks > 0) {
        s_tune_flash_ticks--;
        if (s_tune_flash_ticks == 0 && s_lbl_zero_btn) {
            lv_label_set_text(s_lbl_zero_btn, "CERO");
        }
    }

    /* Air Mouse reticle & pause/drag control (fusion runs in dedicated 125 Hz IMU task) */
    if (s_submode == TP_SUBMODE_AIR && qmi8658_imu_is_ready()) {
        bool paused = s_air_tune_open ? (frame.count > 0) :
                      (s_air_clutch_paused || s_air_touch_2f || s_top_zone_touch ||
                       s_bottom_mode_touch || s_air_tune_touch ||
                       (now_us < s_air_freeze_until_us) ||
                       (s_ignore_stroke && frame.count > 0));
        qmi8658_air_set_paused(paused, s_is_dragging);

        if (s_air_reticle && !s_air_tune_open) {
            float norm_x = 0.0f, norm_y = 0.0f;
            qmi8658_air_get_reticle(&norm_x, &norm_y);
            int16_t rx = (int16_t)(norm_x * AIR_RETICLE_RADIUS_PX);
            int16_t ry = (int16_t)(norm_y * AIR_RETICLE_RADIUS_PX);
            lv_obj_align(s_air_reticle, LV_ALIGN_CENTER, rx, ry);
        }
        if (s_air_tune_open && s_lbl_gyro_live) {
            s_tune_gyro_tick++;
            if (s_tune_gyro_tick >= 5) {
                s_tune_gyro_tick = 0;
                float gx = 0.0f, gy = 0.0f, gz = 0.0f;
                qmi8658_imu_get_last_gyro(&gx, &gy, &gz);
                char gbuf[44];
                snprintf(gbuf, sizeof(gbuf), "GX:%+03d  GY:%+03d  GZ:%+03d",
                         (int)lroundf(gx), (int)lroundf(gy), (int)lroundf(gz));
                lv_label_set_text(s_lbl_gyro_live, gbuf);
            }
        }
    }
}

static void on_restore_clicked(lv_event_t *e)
{
    (void)e;
    trackpad_ui_close();
}

static void cycle_tp_mode(int64_t now_us)
{
    if ((now_us - s_last_mode_toggle_us) < 350000) {
        return;
    }
    s_last_mode_toggle_us = now_us;
    if (s_submode == TP_SUBMODE_AUTO) {
        s_submode = TP_SUBMODE_MANUAL;
    } else if (s_submode == TP_SUBMODE_MANUAL && qmi8658_imu_is_ready()) {
        s_submode = TP_SUBMODE_AIR;
    } else {
        s_submode = TP_SUBMODE_AUTO;
    }
    s_air_clutch_paused = false;
    s_air_freeze_until_us = 0;
    qmi8658_air_set_active(s_view == TP_VIEW_OPEN && s_submode == TP_SUBMODE_AIR);
    update_mode_pill_ui();
    if (s_view == TP_VIEW_OPEN) {
        usb_composite_tp_set_mode(true, submode_to_pc_arg(s_submode), 0);
    }
    apply_cursor_mode_visual((s_submode == TP_SUBMODE_AUTO) ? TP_CMODE_IDLE : TP_CMODE_MANUAL, 0, NULL);
    ESP_LOGI(TAG, "Trackpad submode -> %d", (int)s_submode);
}

static void on_tp_mode_clicked(lv_event_t *e)
{
    (void)e;
    cycle_tp_mode(esp_timer_get_time());
}

void trackpad_ui_init(lv_obj_t *scr, lv_obj_t *console_layer)
{
    s_console_layer = console_layer;

    s_trackpad_layer = lv_obj_create(scr);
    lv_obj_set_size(s_trackpad_layer, TP_SCR_W, TP_SCR_H);
    lv_obj_set_pos(s_trackpad_layer, 0, TP_SCR_H);
    lv_obj_set_style_bg_color(s_trackpad_layer, TP_COL_BG, 0);
    lv_obj_set_style_bg_opa(s_trackpad_layer, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(s_trackpad_layer, 0, 0);
    lv_obj_set_style_radius(s_trackpad_layer, 0, 0);
    lv_obj_set_style_pad_all(s_trackpad_layer, 0, 0);
    lv_obj_clear_flag(s_trackpad_layer, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_trackpad_layer, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);

    /* Outer mode & directional snap halo ring */
    s_halo_arc = lv_arc_create(s_trackpad_layer);
    lv_obj_set_size(s_halo_arc, 404, 404);
    lv_obj_center(s_halo_arc);
    lv_arc_set_rotation(s_halo_arc, 270);
    lv_arc_set_bg_angles(s_halo_arc, 0, 360);
    lv_arc_set_angles(s_halo_arc, 0, 360);
    lv_obj_remove_style(s_halo_arc, NULL, LV_PART_KNOB);
    lv_obj_clear_flag(s_halo_arc, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_arc_color(s_halo_arc, TP_COL_TRACK, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_halo_arc, 8, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_halo_arc, TP_COL_CYAN, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(s_halo_arc, 8, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(s_halo_arc, true, LV_PART_INDICATOR);

    /* Subtle inner precision guide ring */
    lv_obj_t *inner_ring = lv_obj_create(s_trackpad_layer);
    lv_obj_set_size(inner_ring, 250, 250);
    lv_obj_center(inner_ring);
    lv_obj_set_style_radius(inner_ring, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_opa(inner_ring, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(inner_ring, 1, 0);
    lv_obj_set_style_border_color(inner_ring, TP_COL_TRACK, 0);
    lv_obj_clear_flag(inner_ring, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);

    /* Live Air Mouse reticle dot inside the precision ring */
    s_air_reticle = lv_obj_create(s_trackpad_layer);
    lv_obj_set_size(s_air_reticle, 16, 16);
    lv_obj_set_style_radius(s_air_reticle, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_air_reticle, TP_COL_TEAL, 0);
    lv_obj_set_style_bg_opa(s_air_reticle, LV_OPA_70, 0);
    lv_obj_set_style_border_width(s_air_reticle, 1, 0);
    lv_obj_set_style_border_color(s_air_reticle, TP_COL_TEXT, 0);
    lv_obj_set_style_pad_all(s_air_reticle, 0, 0);
    lv_obj_clear_flag(s_air_reticle, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_air_reticle, LV_OBJ_FLAG_HIDDEN);
    lv_obj_align(s_air_reticle, LV_ALIGN_CENTER, 0, 0);

    /* Top restore pill button ("CONSOLA" + mic LED dot) */
    s_btn_restore = lv_btn_create(s_trackpad_layer);
    lv_obj_set_size(s_btn_restore, RESTORE_BTN_W, RESTORE_BTN_H);
    lv_obj_align(s_btn_restore, LV_ALIGN_TOP_MID, 0, RESTORE_BTN_Y);
    lv_obj_set_ext_click_area(s_btn_restore, 14);
    lv_obj_set_style_radius(s_btn_restore, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_btn_restore, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(s_btn_restore, 1, 0);
    lv_obj_set_style_border_color(s_btn_restore, TP_COL_CYAN, 0);
    lv_obj_set_style_bg_color(s_btn_restore, TP_COL_CYAN, LV_STATE_PRESSED);
    lv_obj_set_style_border_color(s_btn_restore, TP_COL_TEXT, LV_STATE_PRESSED);
    lv_obj_set_style_shadow_width(s_btn_restore, 0, 0);
    lv_obj_set_style_pad_all(s_btn_restore, 0, 0);
    lv_obj_add_event_cb(s_btn_restore, on_restore_clicked, LV_EVENT_CLICKED, NULL);

    s_mic_dot = lv_obj_create(s_btn_restore);
    lv_obj_set_size(s_mic_dot, 8, 8);
    lv_obj_set_style_radius(s_mic_dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_mic_dot, lv_color_hex(0x475569), 0);
    lv_obj_set_style_border_width(s_mic_dot, 0, 0);
    lv_obj_set_style_pad_all(s_mic_dot, 0, 0);
    lv_obj_clear_flag(s_mic_dot, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_align(s_mic_dot, LV_ALIGN_LEFT_MID, 14, 0);

    lv_obj_t *lbl_restore = lv_label_create(s_btn_restore);
    lv_label_set_text(lbl_restore, LV_SYMBOL_DOWN " CONSOLA");
    lv_obj_set_style_text_font(lbl_restore, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_restore, TP_COL_TEXT, 0);
    lv_obj_clear_flag(lbl_restore, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(lbl_restore, LV_ALIGN_CENTER, 8, 0);

    /* Center non-clickable HUD: mode badge + snapped target name + hint */
    s_lbl_cmode = lv_label_create(s_trackpad_layer);
    lv_label_set_text(s_lbl_cmode, "IMAN");
    lv_obj_set_style_text_font(s_lbl_cmode, &lv_font_montserrat_24, 0);
    lv_obj_set_style_text_color(s_lbl_cmode, TP_COL_CYAN, 0);
    lv_obj_clear_flag(s_lbl_cmode, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_cmode, LV_ALIGN_CENTER, 0, -24);

    s_lbl_target = lv_label_create(s_trackpad_layer);
    lv_obj_set_width(s_lbl_target, 240);
    lv_label_set_long_mode(s_lbl_target, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_align(s_lbl_target, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(s_lbl_target, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(s_lbl_target, TP_COL_DIM, 0);
    lv_label_set_text(s_lbl_target, "Listo");
    lv_obj_clear_flag(s_lbl_target, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_target, LV_ALIGN_CENTER, 0, 10);

    s_lbl_hint = lv_label_create(s_trackpad_layer);
    lv_label_set_text(s_lbl_hint, "1D: Mover/Tap | 2D: Scroll/Zoom");
    lv_obj_set_style_text_font(s_lbl_hint, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_hint, lv_color_hex(0x64748B), 0);
    lv_obj_clear_flag(s_lbl_hint, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_hint, LV_ALIGN_CENTER, 0, 42);

    /* Air Mouse settings button (visible only in AIR MOUSE mode) */
    s_btn_air_tune = lv_btn_create(s_trackpad_layer);
    lv_obj_set_size(s_btn_air_tune, 128, 32);
    lv_obj_align(s_btn_air_tune, LV_ALIGN_TOP_MID, 0, 304);
    lv_obj_set_ext_click_area(s_btn_air_tune, 10);
    lv_obj_set_style_radius(s_btn_air_tune, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_btn_air_tune, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(s_btn_air_tune, 1, 0);
    lv_obj_set_style_border_color(s_btn_air_tune, TP_COL_TEAL, 0);
    lv_obj_set_style_bg_color(s_btn_air_tune, TP_COL_TEAL, LV_STATE_PRESSED);
    lv_obj_set_style_border_color(s_btn_air_tune, TP_COL_TEXT, LV_STATE_PRESSED);
    lv_obj_set_style_shadow_width(s_btn_air_tune, 0, 0);
    lv_obj_set_style_pad_all(s_btn_air_tune, 0, 0);
    lv_obj_add_event_cb(s_btn_air_tune, on_air_tune_open_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_add_flag(s_btn_air_tune, LV_OBJ_FLAG_HIDDEN);

    lv_obj_t *lbl_tune_btn = lv_label_create(s_btn_air_tune);
    lv_label_set_text(lbl_tune_btn, LV_SYMBOL_SETTINGS " AJUSTES");
    lv_obj_set_style_text_font(lbl_tune_btn, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_tune_btn, TP_COL_TEAL, 0);
    lv_obj_clear_flag(lbl_tune_btn, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_tune_btn);

    /* Bottom mode toggle pill ("AUTO IMAN" / "SOLO MANUAL" / "AIR MOUSE") */
    s_btn_tp_mode = lv_btn_create(s_trackpad_layer);
    lv_obj_set_size(s_btn_tp_mode, MODE_BTN_W, MODE_BTN_H);
    lv_obj_align(s_btn_tp_mode, LV_ALIGN_TOP_MID, 0, MODE_BTN_Y);
    lv_obj_set_ext_click_area(s_btn_tp_mode, 14);
    lv_obj_set_style_radius(s_btn_tp_mode, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_btn_tp_mode, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(s_btn_tp_mode, 1, 0);
    lv_obj_set_style_border_color(s_btn_tp_mode, TP_COL_BORDER, 0);
    lv_obj_set_style_bg_color(s_btn_tp_mode, TP_COL_CYAN, LV_STATE_PRESSED);
    lv_obj_set_style_border_color(s_btn_tp_mode, TP_COL_TEXT, LV_STATE_PRESSED);
    lv_obj_set_style_shadow_width(s_btn_tp_mode, 0, 0);
    lv_obj_set_style_pad_all(s_btn_tp_mode, 0, 0);
    lv_obj_add_event_cb(s_btn_tp_mode, on_tp_mode_clicked, LV_EVENT_CLICKED, NULL);

    s_lbl_tp_mode = lv_label_create(s_btn_tp_mode);
    lv_obj_set_style_text_font(s_lbl_tp_mode, &lv_font_montserrat_14, 0);
    lv_obj_clear_flag(s_lbl_tp_mode, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(s_lbl_tp_mode);
    update_mode_pill_ui();

    /* Two translucent fingertip feedback dots */
    for (int i = 0; i < 2; i++) {
        lv_obj_t *dot = lv_obj_create(s_trackpad_layer);
        lv_obj_set_size(dot, 28, 28);
        lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_color(dot, TP_COL_CYAN, 0);
        lv_obj_set_style_bg_opa(dot, LV_OPA_50, 0);
        lv_obj_set_style_border_width(dot, 1, 0);
        lv_obj_set_style_border_color(dot, TP_COL_TEXT, 0);
        lv_obj_set_style_border_opa(dot, LV_OPA_60, 0);
        lv_obj_set_style_pad_all(dot, 0, 0);
        lv_obj_clear_flag(dot, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_add_flag(dot, LV_OBJ_FLAG_HIDDEN);
        s_finger_dots[i] = dot;
    }

    s_tp_timer = lv_timer_create(tp_timer_cb, TP_POLL_MS, NULL);

    /* Circular Air Mouse Tuner Overlay (live axis mapping + circular sensitivity dial) */
    s_air_tune_layer = lv_obj_create(scr);
    lv_obj_set_size(s_air_tune_layer, TP_SCR_W, TP_SCR_H);
    lv_obj_set_pos(s_air_tune_layer, 0, 0);
    lv_obj_set_style_bg_color(s_air_tune_layer, TP_COL_BG, 0);
    lv_obj_set_style_bg_opa(s_air_tune_layer, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(s_air_tune_layer, 0, 0);
    lv_obj_set_style_radius(s_air_tune_layer, 0, 0);
    lv_obj_set_style_pad_all(s_air_tune_layer, 0, 0);
    lv_obj_clear_flag(s_air_tune_layer, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(s_air_tune_layer, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_event_cb(s_air_tune_layer, on_tune_rim_dial, LV_EVENT_PRESSED, NULL);
    lv_obj_add_event_cb(s_air_tune_layer, on_tune_rim_dial, LV_EVENT_PRESSING, NULL);
    lv_obj_add_event_cb(s_air_tune_layer, on_tune_rim_dial, LV_EVENT_RELEASED, NULL);
    lv_obj_add_event_cb(s_air_tune_layer, on_tune_rim_dial, LV_EVENT_PRESS_LOST, NULL);

    /* Outer circular sensitivity dial (0..300 deg symmetric arc) */
    s_tune_arc = lv_arc_create(s_air_tune_layer);
    lv_obj_set_size(s_tune_arc, 404, 404);
    lv_obj_center(s_tune_arc);
    lv_arc_set_rotation(s_tune_arc, 120);
    lv_arc_set_bg_angles(s_tune_arc, 0, 300);
    lv_arc_set_angles(s_tune_arc, 0, 130);
    lv_obj_remove_style(s_tune_arc, NULL, LV_PART_KNOB);
    lv_obj_clear_flag(s_tune_arc, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_arc_color(s_tune_arc, TP_COL_TRACK, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_tune_arc, 12, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_tune_arc, TP_COL_TEAL, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(s_tune_arc, 12, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(s_tune_arc, true, LV_PART_INDICATOR);

    /* Top GUARDAR pill */
    lv_obj_t *btn_save = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_save, 156, 38);
    lv_obj_align(btn_save, LV_ALIGN_TOP_MID, 0, 26);
    lv_obj_set_ext_click_area(btn_save, 10);
    lv_obj_set_style_radius(btn_save, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(btn_save, lv_color_hex(0x065F46), 0);
    lv_obj_set_style_border_width(btn_save, 2, 0);
    lv_obj_set_style_border_color(btn_save, TP_COL_GREEN, 0);
    lv_obj_set_style_shadow_width(btn_save, 0, 0);
    lv_obj_add_event_cb(btn_save, on_air_tune_save_clicked, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_save = lv_label_create(btn_save);
    lv_label_set_text(lbl_save, LV_SYMBOL_OK " GUARDAR");
    lv_obj_set_style_text_font(lbl_save, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_save, TP_COL_TEXT, 0);
    lv_obj_clear_flag(lbl_save, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_save);

    /* Row 1: Horizontal axis source + invert */
    lv_obj_t *btn_h_src = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_h_src, 180, 36);
    lv_obj_set_pos(btn_h_src, 84, 98);
    lv_obj_set_style_radius(btn_h_src, 18, 0);
    lv_obj_set_style_bg_color(btn_h_src, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_h_src, 1, 0);
    lv_obj_set_style_border_color(btn_h_src, TP_COL_CYAN, 0);
    lv_obj_set_style_shadow_width(btn_h_src, 0, 0);
    lv_obj_add_event_cb(btn_h_src, on_tune_h_src, LV_EVENT_CLICKED, NULL);
    s_lbl_h_src = lv_label_create(btn_h_src);
    lv_obj_set_style_text_font(s_lbl_h_src, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_h_src, TP_COL_CYAN, 0);
    lv_obj_clear_flag(s_lbl_h_src, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(s_lbl_h_src);

    lv_obj_t *btn_h_inv = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_h_inv, 56, 36);
    lv_obj_set_pos(btn_h_inv, 272, 98);
    lv_obj_set_style_radius(btn_h_inv, 18, 0);
    lv_obj_set_style_bg_color(btn_h_inv, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_h_inv, 1, 0);
    lv_obj_set_style_border_color(btn_h_inv, TP_COL_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_h_inv, 0, 0);
    lv_obj_add_event_cb(btn_h_inv, on_tune_h_inv, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_h_inv = lv_label_create(btn_h_inv);
    lv_label_set_text(lbl_h_inv, "+/-");
    lv_obj_set_style_text_font(lbl_h_inv, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_h_inv, TP_COL_TEXT, 0);
    lv_obj_clear_flag(lbl_h_inv, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_h_inv);

    /* Row 2: Vertical axis source + invert */
    lv_obj_t *btn_v_src = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_v_src, 180, 36);
    lv_obj_set_pos(btn_v_src, 84, 148);
    lv_obj_set_style_radius(btn_v_src, 18, 0);
    lv_obj_set_style_bg_color(btn_v_src, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_v_src, 1, 0);
    lv_obj_set_style_border_color(btn_v_src, TP_COL_AMBER, 0);
    lv_obj_set_style_shadow_width(btn_v_src, 0, 0);
    lv_obj_add_event_cb(btn_v_src, on_tune_v_src, LV_EVENT_CLICKED, NULL);
    s_lbl_v_src = lv_label_create(btn_v_src);
    lv_obj_set_style_text_font(s_lbl_v_src, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_v_src, TP_COL_AMBER, 0);
    lv_obj_clear_flag(s_lbl_v_src, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(s_lbl_v_src);

    lv_obj_t *btn_v_inv = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_v_inv, 56, 36);
    lv_obj_set_pos(btn_v_inv, 272, 148);
    lv_obj_set_style_radius(btn_v_inv, 18, 0);
    lv_obj_set_style_bg_color(btn_v_inv, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_v_inv, 1, 0);
    lv_obj_set_style_border_color(btn_v_inv, TP_COL_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_v_inv, 0, 0);
    lv_obj_add_event_cb(btn_v_inv, on_tune_v_inv, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_v_inv = lv_label_create(btn_v_inv);
    lv_label_set_text(lbl_v_inv, "+/-");
    lv_obj_set_style_text_font(lbl_v_inv, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_v_inv, TP_COL_TEXT, 0);
    lv_obj_clear_flag(lbl_v_inv, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_v_inv);

    /* Live gyro readout */
    s_lbl_gyro_live = lv_label_create(s_air_tune_layer);
    lv_label_set_text(s_lbl_gyro_live, "GX:+00  GY:+00  GZ:+00");
    lv_obj_set_style_text_font(s_lbl_gyro_live, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_gyro_live, TP_COL_DIM, 0);
    lv_obj_clear_flag(s_lbl_gyro_live, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_gyro_live, LV_ALIGN_TOP_MID, 0, 196);

    /* Row 3: Sensitivity - / value / + (synced with circular rim dial) */
    lv_obj_t *btn_s_min = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_s_min, 48, 36);
    lv_obj_set_pos(btn_s_min, 96, 226);
    lv_obj_set_style_radius(btn_s_min, 18, 0);
    lv_obj_set_style_bg_color(btn_s_min, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_s_min, 1, 0);
    lv_obj_set_style_border_color(btn_s_min, TP_COL_TEAL, 0);
    lv_obj_set_style_shadow_width(btn_s_min, 0, 0);
    lv_obj_add_event_cb(btn_s_min, on_tune_sens_minus, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_s_min = lv_label_create(btn_s_min);
    lv_label_set_text(lbl_s_min, "-");
    lv_obj_set_style_text_font(lbl_s_min, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(lbl_s_min, TP_COL_TEXT, 0);
    lv_obj_clear_flag(lbl_s_min, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_s_min);

    s_lbl_sens = lv_label_create(s_air_tune_layer);
    lv_obj_set_width(s_lbl_sens, 116);
    lv_obj_set_style_text_align(s_lbl_sens, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(s_lbl_sens, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(s_lbl_sens, TP_COL_TEAL, 0);
    lv_obj_clear_flag(s_lbl_sens, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_pos(s_lbl_sens, 148, 234);

    lv_obj_t *btn_s_pls = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_s_pls, 48, 36);
    lv_obj_set_pos(btn_s_pls, 268, 226);
    lv_obj_set_style_radius(btn_s_pls, 18, 0);
    lv_obj_set_style_bg_color(btn_s_pls, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_s_pls, 1, 0);
    lv_obj_set_style_border_color(btn_s_pls, TP_COL_TEAL, 0);
    lv_obj_set_style_shadow_width(btn_s_pls, 0, 0);
    lv_obj_add_event_cb(btn_s_pls, on_tune_sens_plus, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_s_pls = lv_label_create(btn_s_pls);
    lv_label_set_text(lbl_s_pls, "+");
    lv_obj_set_style_text_font(lbl_s_pls, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(lbl_s_pls, TP_COL_TEXT, 0);
    lv_obj_clear_flag(lbl_s_pls, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_s_pls);

    /* Row 4: CERO / RESET */
    lv_obj_t *btn_zero = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_zero, 108, 34);
    lv_obj_set_pos(btn_zero, 94, 278);
    lv_obj_set_style_radius(btn_zero, 17, 0);
    lv_obj_set_style_bg_color(btn_zero, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_zero, 1, 0);
    lv_obj_set_style_border_color(btn_zero, TP_COL_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_zero, 0, 0);
    lv_obj_add_event_cb(btn_zero, on_tune_zero, LV_EVENT_CLICKED, NULL);
    s_lbl_zero_btn = lv_label_create(btn_zero);
    lv_label_set_text(s_lbl_zero_btn, "CERO");
    lv_obj_set_style_text_font(s_lbl_zero_btn, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_zero_btn, TP_COL_TEXT, 0);
    lv_obj_clear_flag(s_lbl_zero_btn, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(s_lbl_zero_btn);

    lv_obj_t *btn_rst = lv_btn_create(s_air_tune_layer);
    lv_obj_set_size(btn_rst, 108, 34);
    lv_obj_set_pos(btn_rst, 210, 278);
    lv_obj_set_style_radius(btn_rst, 17, 0);
    lv_obj_set_style_bg_color(btn_rst, TP_COL_SURFACE, 0);
    lv_obj_set_style_border_width(btn_rst, 1, 0);
    lv_obj_set_style_border_color(btn_rst, TP_COL_BORDER, 0);
    lv_obj_set_style_shadow_width(btn_rst, 0, 0);
    lv_obj_add_event_cb(btn_rst, on_tune_reset, LV_EVENT_CLICKED, NULL);
    lv_obj_t *lbl_rst = lv_label_create(btn_rst);
    lv_label_set_text(lbl_rst, "RESET");
    lv_obj_set_style_text_font(lbl_rst, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl_rst, TP_COL_DIM, 0);
    lv_obj_clear_flag(lbl_rst, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_center(lbl_rst);

    /* Bottom preset summary code */
    s_lbl_tune_sum = lv_label_create(s_air_tune_layer);
    lv_obj_set_width(s_lbl_tune_sum, 240);
    lv_obj_set_style_text_align(s_lbl_tune_sum, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(s_lbl_tune_sum, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(s_lbl_tune_sum, TP_COL_TEXT, 0);
    lv_obj_clear_flag(s_lbl_tune_sum, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(s_lbl_tune_sum, LV_ALIGN_TOP_MID, 0, 330);

    refresh_tune_ui();
    ESP_LOGI(TAG, "Trackpad UI initialized (USB_EDGE_AT_BOTTOM=%d)", USB_EDGE_AT_BOTTOM);
}

bool trackpad_ui_is_open(void)
{
    return s_view == TP_VIEW_OPEN;
}

bool trackpad_ui_is_capturing_touch(void)
{
    return s_capturing;
}

void trackpad_ui_open(void)
{
    if (s_view == TP_VIEW_OPEN || s_view == TP_VIEW_ANIMATING_OPEN) {
        return;
    }
    reset_touch_tracking();
    s_capturing = true;
    s_view = TP_VIEW_ANIMATING_OPEN;
    if (s_trackpad_layer) {
        lv_obj_clear_flag(s_trackpad_layer, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(s_trackpad_layer);
    }
    apply_cursor_mode_visual((s_submode == TP_SUBMODE_AUTO) ? TP_CMODE_IDLE : TP_CMODE_MANUAL, 0, NULL);
    start_slide_anim(0.0f, 1.0f, open_anim_ready_cb);
}

void trackpad_ui_close(void)
{
    if (s_view == TP_VIEW_CONSOLE || s_view == TP_VIEW_ANIMATING_CLOSE) {
        return;
    }
    s_air_tune_open = false;
    s_tune_dial_active = false;
    qmi8658_air_set_active(false);
    if (s_air_tune_layer) {
        lv_obj_add_flag(s_air_tune_layer, LV_OBJ_FLAG_HIDDEN);
    }
    reset_touch_tracking();
    s_edge_armed = false;
    s_edge_ignore_until_lift = true;
    usb_composite_tp_push_gesture(TP_GESTURE_RELEASE_ALL, 0, 0);
    usb_composite_tp_set_mode(false, 0, 0);
    s_view = TP_VIEW_ANIMATING_CLOSE;
    if (s_console_layer) {
        lv_obj_clear_flag(s_console_layer, LV_OBJ_FLAG_HIDDEN);
    }
    start_slide_anim(1.0f, 0.0f, close_anim_ready_cb);
}

void trackpad_ui_sync_mic_state(bool recording, bool paused)
{
    s_mic_rec = recording;
    s_mic_paused = paused;
}
