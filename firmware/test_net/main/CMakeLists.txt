idf_component_register(SRCS "main.c"
                       REQUIRES stick_status stick_net stick_ota stick_log stick_console nvs_flash esp_netif esp_event)
