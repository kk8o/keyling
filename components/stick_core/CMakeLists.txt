idf_component_register(SRCS "stick_core.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_status stick_log stick_net stick_ota stick_console
                                     stick_display stick_led stick_button stick_ui
                                     nvs_flash esp_netif esp_event esp_http_server mbedtls)
