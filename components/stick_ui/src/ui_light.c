// 背光视图：没有 LVGL 对象。目标亮度由 ui_model 按闲暇与屏幕设置算好（light.pct，见 ui_display.h），
// 目标变了就在 BL_FADE_MS 里渐变过去。
#include "stick_display.h"
#include "ui_priv.h"
#include "ui_view.h"

#define BL_FADE_MS  400

static int s_bl_cur = -1;   // 目标亮度

static void bl_exec(void *var, int32_t v)
{
    (void)var;
    display_backlight((uint8_t)v);
}

static void light_update(const ui_model_t *m, uint32_t now)
{
    (void)now;
    const int target = m->light.pct;
    if (target == s_bl_cur) return;
    s_bl_cur = target;
    lv_anim_delete(&s_bl_cur, bl_exec);
    ui_anim_go(&s_bl_cur, bl_exec, display_backlight_get(), target, BL_FADE_MS, lv_anim_path_ease_in_out, NULL);
}

const ui_view_t ui_view_light = {.name = "light", .layer = UI_LAYER_NONE, .update = light_update};
