idf_component_register(SRCS "stick_sd.c" "sd_http.c" "sd_blackbox.c" "sd_play.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_board stick_net stick_log stick_ota fatfs sdmmc esp_driver_sdmmc
                                     esp_timer esp_http_server esp_app_format heap nvs_flash stick_hid)
