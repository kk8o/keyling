idf_component_register(SRCS "src/stick_ui.c" "src/ui_pages.c" "src/ui_monitor.c" "src/ui_pair.c" "src/ui_preview.c" "src/ui_kit.c" "src/ui_lang.c" "src/ui_theme.c" "src/ui_theme_reg.c" "src/ui_model.c" "src/ui_display.c" "icons/ui_icons.c" "fonts/ui_font_20.c" "fonts/ui_font_24.c" "fonts/ui_font_32.c" "fonts/ui_font_48.c" "fonts/ui_font_72.c" "fonts/ui_font_mono_20.c" "fonts/ui_font_mono_24.c" "fonts/ui_font_mono_32.c" "fonts/ui_font_mono_48.c" "fonts/ui_font_mono_78.c" "src/ui_util.c" "src/ui_font.c" "src/ui_status.c" "src/ui_bar.c" "src/ui_toast.c" "src/ui_border.c" "src/ui_home.c" "src/ui_led.c" "src/ui_light.c" "src/ui_page_boot.c" "src/ui_page_prov.c" "src/ui_page_ota.c" "src/ui_page_identify.c" "src/ui_page_reboot.c"
                       INCLUDE_DIRS "include"
                       PRIV_INCLUDE_DIRS "src"
                       REQUIRES lvgl__lvgl
                       PRIV_REQUIRES stick_status stick_display stick_led esp_timer esp_app_format nvs_flash)
