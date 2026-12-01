idf_component_register(SRCS "stick_display.c" "lv_mem_psram.c"
                       INCLUDE_DIRS "include"
                       REQUIRES lvgl__lvgl
                       PRIV_REQUIRES stick_board esp_lcd esp_driver_spi esp_driver_ledc esp_driver_gpio heap espressif__esp_lvgl_port)

# lv_mem_psram.c 里的分配函数只被 LVGL 库引用，静态库按需取成员时会漏掉；-u 强制链进来
foreach(sym lv_mem_init lv_mem_deinit lv_mem_add_pool lv_mem_remove_pool lv_malloc_core lv_realloc_core
            lv_free_core lv_mem_monitor_core lv_mem_test_core)
    target_link_libraries(${COMPONENT_LIB} INTERFACE "-u ${sym}")
endforeach()
