#pragma once

#include <stdbool.h>
#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

void trackpad_ui_init(lv_obj_t *scr, lv_obj_t *console_layer);
bool trackpad_ui_is_open(void);
bool trackpad_ui_is_capturing_touch(void);
void trackpad_ui_open(void);
void trackpad_ui_close(void);
void trackpad_ui_sync_mic_state(bool recording, bool paused);

#ifdef __cplusplus
}
#endif
