// 整屏样张预览：主机给一张 320×172 RGB565 小端整屏图，盖在 layer_sys 最上面显示一段时间（docs/interfaces.md 第 4 节
// /v1/ui/preview）。用来在真机上看界面样张，连状态栏一起看，所以盖住 layer_top；预览期间安全描边也被盖住。
// 只在内核里用：由 stick_apps 的路由调用，恢复固件不引用，这个文件不链接进去。
// 线程模型：show / hide 在 HTTP 任务里持 display_lock 动 LVGL；到期由本文件自己的 lv_timer 在 LVGL 任务里撤掉。
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "esp_log.h"
#include "stick_display.h"
#include "misc/cache/instance/lv_image_cache.h"  // lv_image_cache_drop（不在公开头里）
#include "ui_priv.h"

#define PREVIEW_BYTES   ((size_t)UI_PREVIEW_BYTES)
#define PREVIEW_MAX_S   UI_PREVIEW_MAX_S
#define TICK_MS         500     // 到期检查与保持背光的周期
#define LOCK_MS         2000    // HTTP 任务等 LVGL 锁的上限
_Static_assert(UI_PREVIEW_W == UI_W && UI_PREVIEW_H == UI_H, "预览图要等于整屏");

static const char *TAG = "ui_preview";

// 以下只在持 display_lock 时动
static lv_obj_t *s_img;
static lv_image_dsc_t s_dsc;
static uint8_t *s_px;           // PSRAM，s_dsc.data 指向它
static lv_timer_t *s_timer;

// 到期时刻：HTTP 任务读，持 s_mux
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static int64_t s_until_us;      // 0 = 没在显示

static void set_until(int64_t us)
{
    taskENTER_CRITICAL(&s_mux);
    s_until_us = us;
    taskEXIT_CRITICAL(&s_mux);
}

// 持 display_lock：撤掉图、释放缓冲、删定时器
static void hide_locked(void)
{
    set_until(0);
    if (s_img) {
        lv_obj_delete(s_img);
        s_img = NULL;
    }
    if (s_px) {
        lv_image_cache_drop(&s_dsc);
        heap_caps_free(s_px);
        s_px = NULL;
    }
    if (s_timer) {
        lv_timer_delete(s_timer);   // 在它自己的回调里删也可以
        s_timer = NULL;
    }
}

// LVGL 任务里（已持锁）：到期撤掉，没到期就保持背光
static void preview_tick(lv_timer_t *t)
{
    (void)t;
    int64_t until;
    taskENTER_CRITICAL(&s_mux);
    until = s_until_us;
    taskEXIT_CRITICAL(&s_mux);
    if (!until || esp_timer_get_time() >= until) {
        hide_locked();
        ESP_LOGI(TAG, "到时撤掉");
        return;
    }
    ui_activity();
}

esp_err_t ui_preview_show(const uint8_t *rgb565, size_t len, uint32_t seconds)
{
    if (!rgb565 || len != PREVIEW_BYTES || seconds < 1 || seconds > PREVIEW_MAX_S) return ESP_ERR_INVALID_ARG;
    if (display_width() != UI_W || display_height() != UI_H) return ESP_ERR_INVALID_STATE;
    uint8_t *px = heap_caps_malloc(len, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!px) return ESP_ERR_NO_MEM;
    memcpy(px, rgb565, len);
    if (!display_lock(LOCK_MS)) {
        heap_caps_free(px);
        return ESP_ERR_TIMEOUT;
    }
    uint8_t *old = s_px;
    if (old) lv_image_cache_drop(&s_dsc);
    memset(&s_dsc, 0, sizeof(s_dsc));
    s_dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
    s_dsc.header.cf = LV_COLOR_FORMAT_RGB565;
    s_dsc.header.w = UI_W;
    s_dsc.header.h = UI_H;
    s_dsc.header.stride = UI_W * 2;
    s_dsc.data = px;
    s_dsc.data_size = (uint32_t)len;
    s_px = px;
    if (!s_img) {
        s_img = lv_image_create(lv_layer_sys());
        lv_obj_remove_style_all(s_img);
        lv_obj_set_clickable(s_img, false);
        lv_obj_set_pos(s_img, 0, 0);
        lv_obj_set_size(s_img, UI_W, UI_H);
    }
    lv_image_set_src(s_img, &s_dsc);
    lv_obj_move_foreground(s_img);   // 盖住安全描边等 layer_sys 上的一切
    lv_obj_invalidate(s_img);
    if (!s_timer) s_timer = lv_timer_create(preview_tick, TICK_MS, NULL);
    set_until(esp_timer_get_time() + (int64_t)seconds * 1000000);
    ui_activity();
    display_unlock();
    // 旧缓冲已没人引用（换源、清缓存都在锁里做完，LVGL 只在持锁时画）
    if (old) heap_caps_free(old);
    ESP_LOGI(TAG, "显示 %u 秒", (unsigned)seconds);
    return ESP_OK;
}

void ui_preview_hide(void)
{
    if (!display_lock(LOCK_MS)) {
        ESP_LOGW(TAG, "撤预览：拿不到锁");
        return;
    }
    const bool was = s_img != NULL;
    hide_locked();
    display_unlock();
    if (was) ESP_LOGI(TAG, "撤掉");
}

bool ui_preview_active(uint32_t *left_s)
{
    int64_t until;
    taskENTER_CRITICAL(&s_mux);
    until = s_until_us;
    taskEXIT_CRITICAL(&s_mux);
    const int64_t left = until ? until - esp_timer_get_time() : 0;
    if (left <= 0) {
        if (left_s) *left_s = 0;
        return false;
    }
    if (left_s) *left_s = (uint32_t)((left + 999999) / 1000000);
    return true;
}
