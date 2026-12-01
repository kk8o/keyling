idf_component_register(SRCS "display_stub.c"
                       INCLUDE_DIRS "../../../../components/stick_display/include"
                       REQUIRES lvgl__lvgl
                       PRIV_REQUIRES esp_timer)
