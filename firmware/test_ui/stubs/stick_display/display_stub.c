// stick_display 替身：LVGL 320×172 空 flush，只为编译与跑通 stick_ui。真实现由工作包 C 提供。
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "stick_display.h"

static const char *TAG = "display_stub";
static lv_display_t *s_disp;
static SemaphoreHandle_t s_lock;
static uint8_t s_bl = 80;
static uint16_t s_w, s_h;

static uint32_t tick_cb(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static void flush_cb(lv_display_t *d, const lv_area_t *area, uint8_t *px)
{
    (void)area;
    (void)px;
    lv_display_flush_ready(d);
}

static void lvgl_task(void *arg)
{
    for (;;) {
        uint32_t wait = 10;
        if (display_lock(0)) {
            wait = lv_timer_handler();
            display_unlock();
        }
        if (wait < 5) wait = 5;
        if (wait > 50) wait = 50;
        vTaskDelay(pdMS_TO_TICKS(wait));
    }
}

esp_err_t display_init(display_orient_t orient)
{
    s_w = orient == DISPLAY_LANDSCAPE ? 320 : 172;
    s_h = orient == DISPLAY_LANDSCAPE ? 172 : 320;
    s_lock = xSemaphoreCreateRecursiveMutex();
    lv_init();
    lv_tick_set_cb(tick_cb);
    s_disp = lv_display_create(s_w, s_h);
    size_t sz = (size_t)s_w * 40 * 2;
    void *buf = heap_caps_malloc(sz, MALLOC_CAP_SPIRAM);
    if (!buf) return ESP_ERR_NO_MEM;
    lv_display_set_buffers(s_disp, buf, NULL, sz, LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(s_disp, flush_cb);
    xTaskCreatePinnedToCore(lvgl_task, "lvgl", 8192, NULL, 4, NULL, 1);
    ESP_LOGI(TAG, "stub display %ux%u", s_w, s_h);
    return ESP_OK;
}

lv_display_t *display_get(void) { return s_disp; }
uint16_t display_width(void) { return s_w; }
uint16_t display_height(void) { return s_h; }

bool display_lock(uint32_t timeout_ms)
{
    return xSemaphoreTakeRecursive(s_lock, timeout_ms ? pdMS_TO_TICKS(timeout_ms) : portMAX_DELAY) == pdTRUE;
}

void display_unlock(void) { xSemaphoreGiveRecursive(s_lock); }

void display_backlight(uint8_t pct)
{
    s_bl = pct;
    ESP_LOGI(TAG, "backlight %u", pct);
}

uint8_t display_backlight_get(void) { return s_bl; }

esp_err_t display_snap(uint16_t **px, uint16_t *w, uint16_t *h)
{
    (void)px;
    (void)w;
    (void)h;
    return ESP_ERR_NOT_SUPPORTED;
}
