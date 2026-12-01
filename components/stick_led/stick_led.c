// 灯珠：一个任务按当前图案每 20 ms 算一次亮度，颜色变了才刷新（RMT 发一帧约 30 µs）。
#include "stick_led.h"
#include <math.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "led_strip.h"
#include "stick_board.h"

static const char *TAG = "led";

#define TICK_MS 20

static led_strip_handle_t s_strip;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static led_pattern_t s_pat = LED_PAT_OFF;
static uint8_t s_r, s_g, s_b;
static uint8_t s_cap = 25;
static int64_t s_t0;   // 图案开始时刻（µs），闪烁从亮开始

void led_show(led_pattern_t pat, uint8_t r, uint8_t g, uint8_t b)
{
    portENTER_CRITICAL(&s_mux);
    if (pat != s_pat || r != s_r || g != s_g || b != s_b) {
        s_pat = pat;
        s_r = r;
        s_g = g;
        s_b = b;
        s_t0 = esp_timer_get_time();
    }
    portEXIT_CRITICAL(&s_mux);
}

void led_brightness(uint8_t pct)
{
    if (pct > 100) pct = 100;
    portENTER_CRITICAL(&s_mux);
    s_cap = pct;
    portEXIT_CRITICAL(&s_mux);
}

// 返回 0–1000 的亮度系数
static int level(led_pattern_t pat, uint32_t ms)
{
    switch (pat) {
    case LED_PAT_SOLID:   return 1000;
    case LED_PAT_BLINK:   return (ms % 500) < 250 ? 1000 : 0;
    case LED_PAT_SLOW:    return (ms % 2000) < 100 ? 1000 : 0;
    case LED_PAT_FLASH:   return (ms % 160) < 80 ? 1000 : 0;
    case LED_PAT_BREATHE: {
        float ph = (ms % 2000) / 2000.0f;               // 0..1
        float v = 0.5f - 0.5f * cosf(ph * 2.0f * (float)M_PI);  // 0..1..0
        return (int)(v * v * 1000.0f);                  // 平方让暗部更柔和
    }
    case LED_PAT_OFF:
    default:              return 0;
    }
}

static void led_task(void *arg)
{
    int lr = -1, lg = -1, lb = -1;
    for (;;) {
        portENTER_CRITICAL(&s_mux);
        led_pattern_t pat = s_pat;
        uint8_t r = s_r, g = s_g, b = s_b, cap = s_cap;
        int64_t t0 = s_t0;
        portEXIT_CRITICAL(&s_mux);

        uint32_t ms = (uint32_t)((esp_timer_get_time() - t0) / 1000);
        int k = level(pat, ms) * cap / 100;  // 0..1000
        int nr = r * k / 1000, ng = g * k / 1000, nb = b * k / 1000;
        if (nr != lr || ng != lg || nb != lb) {
            led_strip_set_pixel(s_strip, 0, nr, ng, nb);
            led_strip_refresh(s_strip);
            lr = nr;
            lg = ng;
            lb = nb;
        }
        vTaskDelay(pdMS_TO_TICKS(TICK_MS));
    }
}

esp_err_t led_init(void)
{
    if (s_strip) return ESP_OK;
    led_strip_config_t sc = {
        .strip_gpio_num = BOARD_RGB_GPIO,
        .max_leds = BOARD_RGB_COUNT,
        .led_model = LED_MODEL_WS2812,
        .color_component_format = LED_STRIP_COLOR_COMPONENT_FMT_GRB,
    };
    led_strip_rmt_config_t rc = {
        .resolution_hz = 10 * 1000 * 1000,
    };
    ESP_RETURN_ON_ERROR(led_strip_new_rmt_device(&sc, &rc, &s_strip), TAG, "rmt");
    led_strip_clear(s_strip);
    if (xTaskCreatePinnedToCore(led_task, "led", 3072, NULL, 3, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    return ESP_OK;
}
