// stick_led 替身：只打日志。真实现由工作包 C 提供。
#include "esp_log.h"
#include "stick_led.h"

static const char *TAG = "led_stub";

esp_err_t led_init(void) { return ESP_OK; }

void led_show(led_pattern_t pat, uint8_t r, uint8_t g, uint8_t b)
{
    ESP_LOGI(TAG, "pattern %d rgb %u,%u,%u", pat, r, g, b);
}

void led_brightness(uint8_t pct) { ESP_LOGI(TAG, "brightness %u", pct); }
