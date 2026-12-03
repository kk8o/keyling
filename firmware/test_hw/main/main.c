// 工作包 C 的编译测试：屏幕、灯珠、BOOT 键、截屏。
#include <stdio.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "stick_display.h"
#include "stick_led.h"
#include "stick_button.h"

static const char *TAG = "test_hw";

static const struct { led_pattern_t pat; uint8_t r, g, b; const char *name; } PATS[] = {
    {LED_PAT_SOLID,   255, 0,   0,   "solid red"},
    {LED_PAT_BLINK,   0,   255, 0,   "blink green"},
    {LED_PAT_SLOW,    0,   0,   255, "slow blue"},
    {LED_PAT_BREATHE, 255, 160, 0,   "breathe amber"},
    {LED_PAT_FLASH,   255, 255, 255, "flash white"},
    {LED_PAT_OFF,     0,   0,   0,   "off"},
};
static volatile int s_idx;
static lv_obj_t *s_lbl;

static void set_label(const char *txt)
{
    if (display_lock(100)) {
        lv_label_set_text(s_lbl, txt);
        display_unlock();
    }
}

static void on_button(button_event_t ev, void *ctx)
{
    if (ev == BUTTON_CLICK) {
        s_idx = (s_idx + 1) % (int)(sizeof(PATS) / sizeof(PATS[0]));
        led_show(PATS[s_idx].pat, PATS[s_idx].r, PATS[s_idx].g, PATS[s_idx].b);
        ESP_LOGI(TAG, "led: %s", PATS[s_idx].name);
        set_label(PATS[s_idx].name);
    } else if (ev == BUTTON_LONG) {
        uint8_t bl = display_backlight_get() > 30 ? 20 : 80;
        display_backlight(bl);
        ESP_LOGI(TAG, "backlight %u", bl);
    }
}

void app_main(void)
{
    ESP_ERROR_CHECK(display_init(DISPLAY_LANDSCAPE));
    display_backlight(80);   // display_init 不开背光（正式固件由 stick_ui 渐亮），测试固件自己开
    ESP_ERROR_CHECK(led_init());
    ESP_ERROR_CHECK(button_init());

    display_lock(0);
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_hex(0x101418), 0);
    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "test_hw");
    lv_obj_set_style_text_font(title, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(title, lv_color_white(), 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 8);
    s_lbl = lv_label_create(scr);
    lv_obj_set_style_text_color(s_lbl, lv_color_hex(0xE0C080), 0);
    lv_label_set_text(s_lbl, "press BOOT");
    lv_obj_center(s_lbl);
    // layer_top 上放一条，验证截屏包含上层
    lv_obj_t *top = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(top);
    lv_obj_set_size(top, display_width(), 4);
    lv_obj_set_style_bg_color(top, lv_color_hex(0xFFB000), 0);
    lv_obj_set_style_bg_opa(top, LV_OPA_COVER, 0);
    lv_obj_align(top, LV_ALIGN_BOTTOM_MID, 0, 0);
    display_unlock();

    led_show(PATS[0].pat, PATS[0].r, PATS[0].g, PATS[0].b);
    button_subscribe(on_button, NULL);

    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(5000));
        uint16_t *px, w, h;
        int64_t t0 = esp_timer_get_time();
        esp_err_t err = display_snap(&px, &w, &h);
        int64_t us = esp_timer_get_time() - t0;
        if (err == ESP_OK) {
            // 取几个像素做粗校验：左上（背景）与底边琥珀条
            ESP_LOGI(TAG, "snap %ux%u in %lld us, px(0,0)=%04x px(0,%u)=%04x", w, h, us, px[0], h - 1,
                     px[(h - 1) * w]);
            free(px);
        } else {
            ESP_LOGE(TAG, "snap failed: %s", esp_err_to_name(err));
        }
    }
}
