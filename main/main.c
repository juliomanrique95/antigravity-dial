#include "Display_SPD2010.h"
#include "I2C_Driver.h"
#include "LVGL_Driver.h"
#include "PWR_Key.h"
#include "TCA9554PWR.h"
#include "Touch_SPD2010.h"
#include "qmi8658_imu.h"
#include "antigravity_ui.h"
#include "bat_adc.h"
#include "spk_i2s.h"
#include "usb_composite.h"
#include "wifi_link.h"

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"

static const char *TAG = "app_main";

void app_main(void)
{
    REG_CLR_BIT(RTC_CNTL_OPTION1_REG, RTC_CNTL_FORCE_DOWNLOAD_BOOT);
    ESP_LOGI(TAG, "Starting Antigravity USB Mic + HID Pad (ESP32-S3-Touch-LCD-1.46)");

    esp_err_t nvs_ret = nvs_flash_init();
    if (nvs_ret == ESP_ERR_NVS_NO_FREE_PAGES || nvs_ret == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        nvs_ret = nvs_flash_init();
    }
    ESP_ERROR_CHECK(nvs_ret);

    /* Latch power hold HIGH on GPIO 7 (skip PWR_Loop so USB stays awake) */
    PWR_Init();
    I2C_Init();
    EXIO_Init();
    qmi8658_imu_init();

    LCD_Init();
    PWR_Start_Monitor_Task();
    LVGL_Init();
    antigravity_ui_init();

    lv_refr_now(NULL);
    for (int i = 0; i < 3; i++) {
        lv_timer_handler();
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    Set_Backlight(85);

    lv_mem_monitor_t mon;
    lv_mem_monitor(&mon);
    ESP_LOGI(TAG, "LVGL mem: %lu free (%u%% used)", (unsigned long)mon.free_size, (unsigned)mon.used_pct);

    ESP_ERROR_CHECK(usb_composite_init());
    bat_adc_init();
    esp_err_t wifi_err = wifi_link_init();
    if (wifi_err != ESP_OK) {
        ESP_LOGE(TAG, "wifi_link_init failed: %s (continuing USB-only)", esp_err_to_name(wifi_err));
    }
    esp_err_t spk_err = spk_i2s_init();
    if (spk_err != ESP_OK) {
        ESP_LOGE(TAG, "spk_i2s_init failed: %s (continuing without onboard speaker)", esp_err_to_name(spk_err));
    }

    while (1) {
        lv_timer_handler();
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}
