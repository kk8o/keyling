idf_component_register(SRCS "stick_apps.c" "apps_fs.c" "apps_api.c" "apps_ui.c" "apps_time.c" "apps_display.c" "apps_monitor.c" "apps_preview.c" "apps_www.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_board stick_net stick_ui stick_display stick_status stick_lua
                                     nvs_flash esp_netif esp_http_server esp_timer heap lwip vfs esp_app_format)
