idf_component_register(SRCS "stick_led.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_board esp_timer espressif__led_strip)
