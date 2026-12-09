idf_component_register(SRCS "stick_hid.c" "hid_usb.c" "hid_xinput.c" "hid_pad.c" "hid_api.c" "hid_tables.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_net stick_status stick_button stick_ui nvs_flash esp_timer esp_system
                                     esp_http_server espressif__esp_tinyusb)
