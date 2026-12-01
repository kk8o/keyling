idf_component_register(SRCS "stick_log.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES stick_net espcoredump esp_partition spi_flash esp_timer heap)
