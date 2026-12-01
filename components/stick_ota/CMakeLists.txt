idf_component_register(SRCS "stick_ota.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_net stick_status app_update esp_partition bootloader_support
                                     esp_app_format nvs_flash esp_timer esp_system esp_rom mbedtls)
