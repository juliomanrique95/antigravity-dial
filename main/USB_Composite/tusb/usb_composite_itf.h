#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "uac_config.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ITF_NUM_AUDIO_CONTROL = 0,
    ITF_NUM_AUDIO_STREAMING_MIC,
    ITF_NUM_HID_KBD,
    ITF_NUM_HID_VENDOR,
    ITF_NUM_TOTAL
};

#define EPNUM_AUDIO_OUT      0x01
#define EPNUM_AUDIO_FB       0x81
#define EPNUM_AUDIO_IN       0x82
#define EPNUM_HID_KBD_IN     0x83
#define EPNUM_HID_VENDOR_OUT 0x04
#define EPNUM_HID_VENDOR_IN  0x84

void usb_composite_notify_mount(bool mounted);
void usb_composite_on_vendor_rx(const uint8_t *data, uint16_t len);

#ifdef __cplusplus
}
#endif
