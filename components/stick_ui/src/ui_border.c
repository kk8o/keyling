// 安全描边（layer_sys，HID 输出中）：四边琥珀柔光向内渐隐 + 整屏圆角细边（水晶样张的 hid_glow）。
// 呼吸只动四条柔光的外侧不透明度（各自小块重画）；整屏细边是静态的，动它会整屏重画。
#include "ui_priv.h"
#include "ui_view.h"

#define GLOW_W    9
#define GLOW_LO   60
#define GLOW_HI   130
static lv_obj_t *s_border, *s_glow[4];   // 上、左、下、右
static bool s_border_on;

static void glow_exec(void *var, int32_t v)
{
    (void)var;
    lv_obj_set_style_bg_main_opa(s_glow[0], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_main_opa(s_glow[1], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_grad_opa(s_glow[2], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_grad_opa(s_glow[3], (lv_opa_t)v, 0);
}

static void border_build(lv_obj_t *parent)
{
    s_border = ui_box(parent);
    lv_obj_set_size(s_border, UI_W, UI_H);
    for (int i = 0; i < 4; i++) {
        lv_obj_t *g = s_glow[i] = ui_box(s_border);
        const bool hor = !(i & 1);   // 上下两条横放
        lv_obj_set_size(g, hor ? UI_W : GLOW_W, hor ? GLOW_W : UI_H);
        lv_obj_set_pos(g, i == 3 ? UI_W - GLOW_W : 0, i == 2 ? UI_H - GLOW_W : 0);
        lv_obj_set_style_bg_color(g, UI_C_AMBER, 0);
        lv_obj_set_style_bg_grad_color(g, UI_C_AMBER, 0);
        lv_obj_set_style_bg_grad_dir(g, hor ? LV_GRAD_DIR_VER : LV_GRAD_DIR_HOR, 0);
        lv_obj_set_style_bg_opa(g, LV_OPA_COVER, 0);
        // 上、左：渐变起点在外侧；下、右：终点在外侧
        lv_obj_set_style_bg_main_opa(g, i < 2 ? GLOW_HI : 0, 0);
        lv_obj_set_style_bg_grad_opa(g, i < 2 ? 0 : GLOW_HI, 0);
    }
    lv_obj_t *rim = ui_box(s_border);
    lv_obj_set_size(rim, UI_W, UI_H);
    lv_obj_set_style_radius(rim, 12, 0);
    lv_obj_set_style_border_width(rim, 2, 0);
    lv_obj_set_style_border_color(rim, UI_C_AMBER, 0);
    lv_obj_set_style_border_opa(rim, 230, 0);
    lv_obj_set_hidden(s_border, true);
}

static void border_update(const ui_model_t *m, uint32_t now)
{
    (void)now;
    const bool on = m->hid.border;
    if (on == s_border_on) return;
    s_border_on = on;
    lv_anim_delete(s_border, glow_exec);
    if (on) {   // 呼吸：约 2.4 s 一个来回，无限循环
        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, s_border);
        lv_anim_set_exec_cb(&a, glow_exec);
        lv_anim_set_values(&a, GLOW_HI, GLOW_LO);
        lv_anim_set_duration(&a, 1200);
        lv_anim_set_reverse_duration(&a, 1200);
        lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
        lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
        lv_anim_start(&a);
    } else {
        glow_exec(NULL, GLOW_HI);
    }
    lv_obj_set_hidden(s_border, !on);
}

// 安全标识没有文字：换语言不用动（rebuild 空）
const ui_view_t ui_view_border = {
    .name = "border", .layer = UI_LAYER_SYS, .build = border_build, .update = border_update,
};
