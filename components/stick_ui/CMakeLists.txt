idf_component_register(SRCS "src/stick_ui.c" "src/ui_pages.c" "src/ui_monitor.c" "src/ui_pair.c" "src/ui_preview.c" "src/ui_kit.c" "src/ui_lang.c" "src/ui_theme.c" "src/ui_model.c" "icons/ui_icons.c" "fonts/ui_font_20.c" "fonts/ui_font_24.c" "fonts/ui_font_32.c" "fonts/ui_font_48.c"
                       INCLUDE_DIRS "include"
                       PRIV_INCLUDE_DIRS "src"
                       REQUIRES lvgl__lvgl
                       PRIV_REQUIRES stick_status stick_display stick_led esp_timer esp_app_format nvs_flash)
