idf_component_register(SRCS "stick_console.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_net stick_ota esp_driver_usb_serial_jtag nvs_flash esp_wifi
                                     esp_app_format esp_system)
