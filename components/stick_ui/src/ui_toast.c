// 提示条（layer_top）：底部浮起的水晶胶囊，左球 + 文字 + 底边倒计时细线（水晶样张的 toast）。
// 显示哪一条、显示多久、何时淡出由 ui_model 定（toast 段），这里只跟着它的阶段放动画。
#include <stdio.h>
#include "ui_priv.h"
#include "ui_view.h"

#define TOAST_MS      UI_MODEL_TOAST_MS
#define TOAST_H       42
#define TOAST_TEXT_W  (UI_W - 16 - 64)  // 提示条文字最宽：屏宽减两侧 8 px、球与左右留白 64

static lv_obj_t *s_toast, *s_toast_ball, *s_toast_icon, *s_toast_lbl, *s_toast_line;
static uint32_t s_toast_seq;                     // 画过的 toast 段序号
static ui_toast_phase_t s_toast_ph;              // 画过的阶段
static uint32_t s_toast_n;                       // 画过的是第几条

static void anim_y(void *o, int32_t v) { lv_obj_set_style_translate_y(o, v, 0); }
static void anim_opa(void *o, int32_t v) { lv_obj_set_style_opa(o, (lv_opa_t)LV_CLAMP(0, v, 255), 0); }
static void anim_w(void *o, int32_t v) { lv_obj_set_width(o, v); }
static void anim_opa_done(lv_anim_t *a) { lv_obj_remove_local_style_prop(a->var, LV_STYLE_OPA, 0); }

static void toast_build(lv_obj_t *parent)
{
    s_toast = ui_crystal(parent, 0, 0, 100, TOAST_H, TOAST_H / 2, UI_C_TOAST, UI_XTL_SOFT);
    // 黑色投影：set_glow 把阴影色设成本色，之后改回黑
    ui_crystal_set_glow(s_toast, 200);
    lv_obj_set_style_shadow_color(s_toast, lv_color_black(), 0);
    lv_obj_set_style_shadow_offset_y(s_toast, 6, 0);
    lv_obj_set_style_shadow_spread(s_toast, -2, 0);
    // 子对象坐标按内容区（外框内缩 o）算，下面按样张的外框坐标减 o
    const int32_t o = lv_obj_get_style_space_left(s_toast, 0);
    s_toast_ball = ui_ball(s_toast, 22 - o, TOAST_H / 2 - o, 14, UI_C_AMBER, 0);
    s_toast_icon = ui_icon(s_toast_ball, UI_IC_NONE, 18, UI_C_INK);
    lv_obj_center(s_toast_icon);
    s_toast_lbl = ui_label(s_toast, ui_font(UI_FONT_BODY), UI_C_T1, "");
    lv_label_set_long_mode(s_toast_lbl, LV_LABEL_LONG_MODE_DOTS);
    ui_label_base(s_toast_lbl, 44 - o, 29 - o);
    s_toast_line = ui_box(s_toast);
    lv_obj_set_height(s_toast_line, 2);
    lv_obj_set_style_radius(s_toast_line, 1, 0);
    lv_obj_set_style_bg_opa(s_toast_line, 204, 0);
    lv_obj_set_hidden(s_toast, true);
}

// 提示条的文字、尺寸、颜色（不含动画）；返回宽度
static int32_t toast_layout(status_id_t id, const char *detail)
{
    char txt[STATUS_DETAIL_MAX + 48];
    const char *title = ui_status_text(id);
    if (detail[0]) snprintf(txt, sizeof(txt), "%s · %s", title, ui_detail_text(id, detail));
    else snprintf(txt, sizeof(txt), "%s", title);
    const lv_color_t c = ui_color_of(id);
    ui_crystal_set_color(s_toast_ball, c);
    ui_icon_set(s_toast_icon, ui_icon_of(id), ui_on_color(c));
    lv_label_set_text(s_toast_lbl, txt);

    // 按文字定尺寸：一行放得下就一行；放不下折两行，再长的在第二行末尾加省略号
    lv_point_t sz;
    const lv_font_t *f = ui_font(UI_FONT_BODY);
    const int32_t lh = lv_font_get_line_height(f);
    lv_text_get_size(&sz, txt, f, 0, 0, TOAST_TEXT_W, LV_TEXT_FLAG_NONE);
    const int lines = sz.y > lh ? 2 : 1;
    const int32_t w = (lines > 1 ? TOAST_TEXT_W : sz.x) + 64, h = TOAST_H + (lines - 1) * lh;
    lv_obj_set_width(s_toast_lbl, w - 64);
    ui_label_lines(s_toast_lbl, lines);
    ui_crystal_set_size(s_toast, w, h);
    lv_obj_set_style_shadow_width(s_toast, 12, 0);   // set_size 会按高度重算
    lv_obj_set_pos(s_toast, (UI_W - w) / 2, UI_H - h - 8);
    const int32_t o = lv_obj_get_style_space_left(s_toast, 0);
    lv_obj_set_y(s_toast_ball, h / 2 - 14 - o);
    // 故障类亮边改红
    if (ui_led_of(id) == UI_LED_FAULT) ui_crystal_set_rim(s_toast, UI_C_RED, 200);
    else ui_crystal_set_rim(s_toast, ui_mix(UI_C_TOAST, lv_color_white(), ui_theme()->xtl_rim_white),
                            ui_theme()->xtl_rim_opa_soft);

    lv_obj_set_style_bg_color(s_toast_line, c, 0);
    lv_obj_set_pos(s_toast_line, 21 - o, h - 3 - o);
    return w;
}

static void toast_update(const ui_model_t *m, uint32_t now)
{
    (void)now;
    const struct ui_model_toast *t = &m->toast;
    if (t->seq == s_toast_seq) return;
    s_toast_seq = t->seq;
    const ui_toast_phase_t ph = s_toast_ph;
    const uint32_t n = s_toast_n;
    s_toast_ph = t->phase;
    s_toast_n = t->n;
    if (ph == UI_TOAST_SHOW && t->phase == UI_TOAST_FADE && t->n == n) {   // 到时：淡出，淡完再取下一条
        ui_anim_fade_out(s_toast, true);
        return;
    }
    if (ph == UI_TOAST_FADE && (t->phase != UI_TOAST_FADE || t->n != n)) {   // 淡完：收起（下一条可能紧接着出来）
        lv_anim_delete(s_toast, NULL);
        lv_anim_delete(s_toast_line, NULL);
        lv_obj_set_hidden(s_toast, true);
        lv_obj_remove_local_style_prop(s_toast, LV_STYLE_OPA, 0);
    }
    if (t->phase != UI_TOAST_SHOW || t->n == n) return;
    const int32_t w = toast_layout(t->id, t->detail);

    // 倒计时细线：与球同色，TOAST_MS 里从全宽线性缩到 0
    lv_anim_delete(s_toast_line, NULL);
    ui_anim_go(s_toast_line, anim_w, w - 42, 0, TOAST_MS, lv_anim_path_linear, NULL);

    // 入场：从下方 22 px 上浮到位（轻微回弹）并淡入
    lv_anim_delete(s_toast, NULL);
    lv_obj_set_style_opa(s_toast, LV_OPA_TRANSP, 0);
    lv_obj_set_style_translate_y(s_toast, 22, 0);
    ui_anim_go(s_toast, anim_y, 22, 0, UI_ANIM_TOAST, lv_anim_path_overshoot, NULL);
    ui_anim_go(s_toast, anim_opa, 0, 255, UI_ANIM_TOAST * 5 / 8, lv_anim_path_ease_out, anim_opa_done);
    lv_obj_set_hidden(s_toast, false);
}

// 换语言：正在显示的提示条按新语言重排（不重放入场，倒计时照旧）
static void toast_rebuild(ui_rebuild_why_t why)
{
    (void)why;   // 换主题时要整体重建，等主题真能换时再补
    const ui_model_t *m = ui_model_get();
    if (s_toast_ph == UI_TOAST_SHOW) toast_layout(m->toast.id, m->toast.detail);
}

const ui_view_t ui_view_toast = {
    .name = "toast", .layer = UI_LAYER_TOP, .build = toast_build, .update = toast_update, .rebuild = toast_rebuild,
};
