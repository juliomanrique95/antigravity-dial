idf_component_register(
    SRCS
        "./main.c"
        "./EXIO/TCA9554PWR.c"
        "./I2C_Driver/I2C_Driver.c"
        "./PWR_Key/PWR_Key.c"
        "./LCD_Driver/esp_lcd_spd2010/esp_lcd_spd2010.c"
        "./LCD_Driver/Display_SPD2010.c"
        "./Touch_Driver/Touch_SPD2010.c"
        "./IMU_Driver/qmi8658_imu.c"
        "./LVGL_Driver/LVGL_Driver.c"
        "./LVGL_UI/antigravity_ui.c"
        "./LVGL_UI/trackpad_ui.c"
        "./MIC_Driver/mic_i2s.c"
        "./SPK_Driver/spk_i2s.c"
        "./USB_Composite/usb_composite.c"
        "./BAT_Driver/bat_adc.c"
        "./WiFi_Link/wifi_link.c"
    INCLUDE_DIRS
        "."
        "./EXIO"
        "./I2C_Driver"
        "./PWR_Key"
        "./LCD_Driver"
        "./LCD_Driver/esp_lcd_spd2010"
        "./Touch_Driver"
        "./IMU_Driver"
        "./LVGL_Driver"
        "./LVGL_UI"
        "./MIC_Driver"
        "./SPK_Driver"
        "./USB_Composite"
        "./USB_Composite/tusb"
        "./BAT_Driver"
        "./WiFi_Link"
)

# Inject custom composite tusb_config.h and usb_descriptors.c into TinyUSB
# and usb_device_uac (CONFIG_USB_DEVICE_UAC_AS_PART=y).
if(NOT CMAKE_BUILD_EARLY_EXPANSION)
    idf_build_get_property(build_components BUILD_COMPONENTS)
    if(tinyusb IN_LIST build_components)
        set(tinyusb_name tinyusb)
    else()
        set(tinyusb_name espressif__tinyusb)
    endif()

    if(usb_device_uac IN_LIST build_components)
        set(uac_name usb_device_uac)
    else()
        set(uac_name espressif__usb_device_uac)
    endif()

    idf_component_get_property(tusb_lib ${tinyusb_name} COMPONENT_LIB)
    idf_component_get_property(uac_lib ${uac_name} COMPONENT_LIB)
    idf_component_get_property(uac_dir ${uac_name} COMPONENT_DIR)

    target_include_directories(${tusb_lib} PUBLIC
        "${CMAKE_CURRENT_LIST_DIR}/USB_Composite/tusb"
        "${uac_dir}/tusb_uac"
    )
    target_include_directories(${uac_lib} PUBLIC
        "${CMAKE_CURRENT_LIST_DIR}/USB_Composite/tusb"
        "${uac_dir}/tusb_uac"
    )
    target_sources(${tusb_lib} PRIVATE
        "${CMAKE_CURRENT_LIST_DIR}/USB_Composite/tusb/usb_descriptors.c"
    )
endif()
