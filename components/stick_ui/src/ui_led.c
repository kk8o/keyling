// 灯珠视图：没有 LVGL 对象。信号由 ui_model 选好（有灯效的状态里按 prio、seq），这里只映射成灯效；颜色是主题令牌 led_*。
#include "stick_led.h"
#include "ui_priv.h"
#include "ui_view.h"

static int s_led_cur = -1;

static void led_rgb(led_pattern_t pat, uint32_t rgb)
{
    led_show(pat, rgb >> 16 & 0xFF, rgb >> 8 & 0xFF, rgb & 0xFF);
}

static void led_update(const ui_model_t *m, uint32_t now)
{
    (void)now;
    const int sig = m->led.sig;
    if (sig == s_led_cur) return;
    s_led_cur = sig;
    const ui_theme_t *t = ui_theme();
    switch (sig) {
    case UI_LED_RESCUE:    led_rgb(LED_PAT_SLOW, t->led_rescue); break;
    case UI_LED_PROVISION: led_rgb(LED_PAT_BREATHE, t->led_provision); break;
    case UI_LED_BUSY:      led_rgb(LED_PAT_FLASH, t->led_busy); break;
    case UI_LED_FAULT:     led_rgb(LED_PAT_BLINK, t->led_fault); break;
    case UI_LED_IDENTIFY:  led_rgb(LED_PAT_FLASH, t->led_identify); break;
    case UI_LED_HID:       led_rgb(LED_PAT_SOLID, t->led_hid); break;
    default:               led_show(LED_PAT_OFF, 0, 0, 0); break;
    }
}

// 没有对象，build 只复位缓存：换主题时灯珠按新主题的颜色重设
static void led_build(lv_obj_t *parent)
{
    (void)parent;
    s_led_cur = -1;
}

const ui_view_t ui_view_led = {.name = "led", .layer = UI_LAYER_NONE, .build = led_build, .update = led_update};
