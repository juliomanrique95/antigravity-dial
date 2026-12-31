#pragma once

#include <stdint.h>
#include "tusb.h"

/* Antigravity Windows keyboard shortcuts */
#define AGY_KEY_RECORD_MOD      KEYBOARD_MODIFIER_LEFTCTRL
#define AGY_KEY_RECORD_CODE     HID_KEY_M           /* Ctrl+M: Start / stop voice input */

#define AGY_KEY_PAUSE_MOD       KEYBOARD_MODIFIER_LEFTALT
#define AGY_KEY_PAUSE_CODE      HID_KEY_M           /* Alt+M: Mute / unmute mic */

#define AGY_KEY_SEND_MOD        0
#define AGY_KEY_SEND_CODE       HID_KEY_ENTER       /* Enter: Send message */

#define AGY_KEY_STOP_MOD        KEYBOARD_MODIFIER_LEFTCTRL
#define AGY_KEY_STOP_CODE       HID_KEY_D           /* Ctrl+D: Cancel / stop agent work */

#define AGY_KEY_FORCE_STOP_MOD  KEYBOARD_MODIFIER_LEFTCTRL
#define AGY_KEY_FORCE_STOP_CODE HID_KEY_C           /* Ctrl+C: Force stop (long press) */

#define AGY_KEY_SELECT_ALL_MOD  KEYBOARD_MODIFIER_LEFTCTRL
#define AGY_KEY_SELECT_ALL_CODE HID_KEY_A           /* Ctrl+A: Select all composer text */

#define AGY_KEY_BACKSPACE_MOD   0
#define AGY_KEY_BACKSPACE_CODE  HID_KEY_BACKSPACE   /* Backspace: Delete selected text */

#define AGY_KEY_CHAT_NEXT_MOD   KEYBOARD_MODIFIER_LEFTALT
#define AGY_KEY_CHAT_NEXT_CODE  HID_KEY_ARROW_DOWN  /* Alt+Down: Next chat */

#define AGY_KEY_CHAT_PREV_MOD   KEYBOARD_MODIFIER_LEFTALT
#define AGY_KEY_CHAT_PREV_CODE  HID_KEY_ARROW_UP    /* Alt+Up: Previous chat */

#define AGY_KEY_WIN_NEXT_MOD    KEYBOARD_MODIFIER_LEFTALT
#define AGY_KEY_WIN_NEXT_CODE   HID_KEY_ESCAPE      /* Alt+Esc: Next window across monitors */

#define AGY_KEY_WIN_PREV_MOD    (KEYBOARD_MODIFIER_LEFTALT | KEYBOARD_MODIFIER_LEFTSHIFT)
#define AGY_KEY_WIN_PREV_CODE   HID_KEY_ESCAPE      /* Alt+Shift+Esc: Previous window across monitors */

#define AGY_KEY_SCROLL_UP_MOD   0
#define AGY_KEY_SCROLL_UP_CODE  HID_KEY_PAGE_UP     /* PageUp: Scroll chat history up */

#define AGY_KEY_SCROLL_DN_MOD   0
#define AGY_KEY_SCROLL_DN_CODE  HID_KEY_PAGE_DOWN   /* PageDown: Scroll chat history down */
