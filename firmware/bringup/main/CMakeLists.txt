idf_component_register(
    SRCS "main.c"
    INCLUDE_DIRS "."
    REQUIRES stick_board esp_lcd esp_driver_spi esp_driver_ledc esp_driver_gpio esp_driver_usb_serial_jtag
             esp_wifi esp_netif esp_event nvs_flash esp_psram spi_flash app_update mbedtls esp_app_format
)
