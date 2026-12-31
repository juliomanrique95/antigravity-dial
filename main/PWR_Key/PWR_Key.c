#include "PWR_Key.h"

#include "driver/rtc_io.h"
#include "esp_log.h"
#include "esp_sleep.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"
#include "usb_composite.h"

static const char *TAG = "pwr_key";

static volatile bool s_shutting_down = false;
static volatile bool s_wake_event = false;
static bool s_pwr_released_once = false;

void PWR_Loop(void)
{
    /* Handled continuously by dedicated FreeRTOS monitor task */
}

void Fall_Asleep(void)
{
}

void Restart(void)
{
    Set_Backlight(0);
    REG_CLR_BIT(RTC_CNTL_OPTION1_REG, RTC_CNTL_FORCE_DOWNLOAD_BOOT);
    vTaskDelay(pdMS_TO_TICKS(50));
    esp_restart();
}

void Shutdown(void)
{
    if (s_shutting_down) {
        return;
    }
    s_shutting_down = true;
    ESP_LOGW(TAG, "Shutdown initiated: backlight OFF, dropping GPIO %d LOW", PWR_Control_PIN);

    Set_Backlight(0);
    if (panel_handle) {
        esp_lcd_panel_disp_on_off(panel_handle, false);
    }
    gpio_set_level(PWR_Control_PIN, 0);

    /* Wait up to 5s while user releases PWR (on battery, power cuts cleanly on release) */
    for (int i = 0; i < 250; i++) {
        gpio_set_level(PWR_Control_PIN, 0);
        if (gpio_get_level(PWR_KEY_Input_PIN) != 0) {
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }

    vTaskDelay(pdMS_TO_TICKS(250));

    /* If still powered (USB-C 5V connected), enter deep sleep with EXT0 wakeup on PWR */
    ESP_LOGW(TAG, "Still powered (USB-C attached) -> entering deep sleep until PWR pressed");
    REG_CLR_BIT(RTC_CNTL_OPTION1_REG, RTC_CNTL_FORCE_DOWNLOAD_BOOT);
    rtc_gpio_pullup_en(PWR_KEY_Input_PIN);
    rtc_gpio_pulldown_dis(PWR_KEY_Input_PIN);
    esp_sleep_enable_ext0_wakeup(PWR_KEY_Input_PIN, 0);
    esp_deep_sleep_start();
}

static void pwr_button_monitor_task(void *arg)
{
    (void)arg;
    uint32_t combo_ticks = 0;
    uint32_t boot_ticks = 0;
    uint32_t pwr_ticks = 0;

    while (1) {
        bool pwr_low = (gpio_get_level(PWR_KEY_Input_PIN) == 0);
        bool boot_low = (gpio_get_level(BOOT_KEY_Input_PIN) == 0);

        if (pwr_low && boot_low) {
            combo_ticks++;
            boot_ticks = 0;
            pwr_ticks = 0;
            if (combo_ticks >= 50) { /* 50 * 20ms = 1.0s -> forced clean restart */
                ESP_LOGW(TAG, "BOOT+PWR held 1s -> forced restart");
                Restart();
            }
        } else {
            combo_ticks = 0;

            if (boot_low) {
                boot_ticks++;
                if (boot_ticks >= 100) { /* 100 * 20ms = 2.0s -> ROM USB download mode */
                    ESP_LOGW(TAG, "BOOT held 2s -> ROM USB download mode");
                    Set_Backlight(0);
                    usb_composite_reboot_to_bootloader();
                }
            } else {
                boot_ticks = 0;
            }

            if (pwr_low) {
                s_wake_event = true;
                if (s_pwr_released_once) {
                    pwr_ticks++;
                    if (pwr_ticks >= 125) { /* 125 * 20ms = 2.5s -> shutdown / deep sleep */
                        Shutdown();
                    }
                }
            } else {
                s_pwr_released_once = true;
                pwr_ticks = 0;
            }
        }

        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

void PWR_Init(void)
{
    rtc_gpio_deinit(PWR_KEY_Input_PIN);
    rtc_gpio_deinit(PWR_Control_PIN);

    gpio_config_t hold_cfg = {
        .pin_bit_mask = BIT64(PWR_Control_PIN),
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    gpio_config(&hold_cfg);
    gpio_set_level(PWR_Control_PIN, 1);

    gpio_config_t keys_cfg = {
        .pin_bit_mask = BIT64(PWR_KEY_Input_PIN) | BIT64(BOOT_KEY_Input_PIN),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    gpio_config(&keys_cfg);

    s_shutting_down = false;
    s_wake_event = false;
    s_pwr_released_once = (gpio_get_level(PWR_KEY_Input_PIN) != 0);
}

void PWR_Start_Monitor_Task(void)
{
    xTaskCreatePinnedToCore(
        pwr_button_monitor_task,
        "pwr_btn_mon",
        3072,
        NULL,
        10,
        NULL,
        0
    );
}

bool pwr_key_consume_wake_event(void)
{
    if (s_wake_event) {
        s_wake_event = false;
        return true;
    }
    return false;
}

bool pwr_key_is_shutting_down(void)
{
    return s_shutting_down;
}
