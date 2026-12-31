#include <string.h>
#include "tusb.h"
#include "uac_descriptors.h"
#include "usb_composite_itf.h"

//--------------------------------------------------------------------+
// Device Descriptors
//--------------------------------------------------------------------+
tusb_desc_device_t const desc_device = {
    .bLength            = sizeof(tusb_desc_device_t),
    .bDescriptorType    = TUSB_DESC_DEVICE,
    .bcdUSB             = 0x0200,

    // Use Interface Association Descriptor (IAD) for UAC composite device
    .bDeviceClass       = TUSB_CLASS_MISC,
    .bDeviceSubClass    = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol    = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0    = CFG_TUD_ENDPOINT0_SIZE,

    .idVendor           = 0x303A,
    .idProduct          = 0x4006, // UAC Mic + HID Keyboard + HID Vendor Sync
    .bcdDevice          = 0x0100,

    .iManufacturer      = 0x01,
    .iProduct           = 0x02,
    .iSerialNumber      = 0x03,

    .bNumConfigurations = 0x01
};

uint8_t const *tud_descriptor_device_cb(void)
{
    return (uint8_t const *)&desc_device;
}

//--------------------------------------------------------------------+
// HID Report Descriptors (Instance 0: Keyboard, Instance 1: Vendor Sync)
//--------------------------------------------------------------------+
uint8_t const desc_hid_kbd_report[] = {
    TUD_HID_REPORT_DESC_KEYBOARD()
};

uint8_t const desc_hid_vendor_report[] = {
    TUD_HID_REPORT_DESC_GENERIC_INOUT(CFG_TUD_HID_EP_BUFSIZE)
};

uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance)
{
    if (instance == 0) {
        return desc_hid_kbd_report;
    }
    return desc_hid_vendor_report;
}

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id,
                               hid_report_type_t report_type, uint8_t *buffer, uint16_t reqlen)
{
    (void)instance;
    (void)report_id;
    (void)report_type;
    (void)buffer;
    (void)reqlen;
    return 0;
}

void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id,
                           hid_report_type_t report_type, uint8_t const *buffer, uint16_t bufsize)
{
    (void)report_id;
    (void)report_type;
    if (instance == 1 && buffer && bufsize > 0) {
        usb_composite_on_vendor_rx(buffer, bufsize);
    }
}

//--------------------------------------------------------------------+
// Configuration Descriptor (UAC 2.0 Mic + HID Keyboard + HID Vendor Sync)
//--------------------------------------------------------------------+
#define CONFIG_TOTAL_LEN  (TUD_CONFIG_DESC_LEN + TUD_AUDIO_DEVICE_DESC_LEN + TUD_HID_DESC_LEN + TUD_HID_INOUT_DESC_LEN)

uint8_t const desc_configuration[] = {
    // Config number, interface count, string index, total length, attribute, power in mA
    TUD_CONFIG_DESCRIPTOR(1, ITF_NUM_TOTAL, 0, CONFIG_TOTAL_LEN, 0x00, 250),

    // UAC 2.0 Audio Control (ITF 0) + Mic Streaming (ITF 1)
    TUD_AUDIO_DESCRIPTOR(ITF_NUM_AUDIO_CONTROL, 4, EPNUM_AUDIO_OUT, EPNUM_AUDIO_IN, EPNUM_AUDIO_FB),

    // HID Keyboard (ITF 2, instance 0)
    TUD_HID_DESCRIPTOR(ITF_NUM_HID_KBD, 6, HID_ITF_PROTOCOL_KEYBOARD,
                       sizeof(desc_hid_kbd_report), EPNUM_HID_KBD_IN, 16, 10),

    // HID Vendor Generic IN/OUT (ITF 3, instance 1) for bidirectional dial/title sync
    TUD_HID_INOUT_DESCRIPTOR(ITF_NUM_HID_VENDOR, 7, HID_ITF_PROTOCOL_NONE,
                             sizeof(desc_hid_vendor_report), EPNUM_HID_VENDOR_OUT, EPNUM_HID_VENDOR_IN,
                             CFG_TUD_HID_EP_BUFSIZE, 10),
};

uint8_t const *tud_descriptor_configuration_cb(uint8_t index)
{
    (void)index;
    return desc_configuration;
}

//--------------------------------------------------------------------+
// String Descriptors
//--------------------------------------------------------------------+
char const *string_desc_arr[] = {
    (const char[]) { 0x09, 0x04 },   // 0: English (0x0409)
    "Waveshare-Antigravity",         // 1: Manufacturer
    "Antigravity Mic & Pad",         // 2: Product
    "AGY-S3-146-002",                // 3: Serial Number
    "Antigravity Audio Control",     // 4: UAC Control Interface
    "Antigravity Mic 16kHz",         // 5: UAC Mic Streaming Interface
    "Antigravity HID Keyboard",      // 6: HID Keyboard Interface
    "Antigravity Dial Sync",         // 7: HID Vendor Sync Interface
};

static uint16_t _desc_str[32];

uint16_t const *tud_descriptor_string_cb(uint8_t index, uint16_t langid)
{
    (void)langid;

    uint8_t chr_count;

    if (index == 0) {
        memcpy(&_desc_str[1], string_desc_arr[0], 2);
        chr_count = 1;
    } else {
        if (!(index < sizeof(string_desc_arr) / sizeof(string_desc_arr[0]))) {
            return NULL;
        }
        const char *str = string_desc_arr[index];
        chr_count = (uint8_t)strlen(str);
        if (chr_count > 31) {
            chr_count = 31;
        }
        for (uint8_t i = 0; i < chr_count; i++) {
            _desc_str[1 + i] = str[i];
        }
    }

    _desc_str[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2 * chr_count + 2));
    return _desc_str;
}

//--------------------------------------------------------------------+
// Mount / Suspend Callbacks (required when CONFIG_USB_DEVICE_UAC_AS_PART=y)
//--------------------------------------------------------------------+
void tud_mount_cb(void)
{
    usb_composite_notify_mount(true);
}

void tud_umount_cb(void)
{
    usb_composite_notify_mount(false);
}

void tud_suspend_cb(bool remote_wakeup_en)
{
    (void)remote_wakeup_en;
    usb_composite_notify_mount(false);
}

void tud_resume_cb(void)
{
    usb_composite_notify_mount(true);
}
