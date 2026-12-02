// 标签与动效小工具：各视图共用（原来在 stick_ui.c、ui_pages.c、ui_pair.c、ui_monitor.c 各有一份的合成一份）。
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"

lv_obj_t *ui_box(lv_obj_t *parent)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_scrollable(o, false);
    lv_obj_set_clickable(o, false);
    return o;
}

lv_obj_t *ui_label(lv_obj_t *parent, const lv_font_t *font, lv_color_t color, const char *text)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, color, 0);
    lv_label_set_text(l, text ? text : "");
    return l;
}

// 标签高度定为 lines 行（按它自己的字体行高）。DOTS 模式只在高度固定时才截断加省略号；
// 高度随内容时长文本会折行撑高，在定高的容器里就被裁掉——单行标签一律用它定成 1 行。
void ui_label_lines(lv_obj_t *l, int lines)
{
    const lv_font_t *f = lv_obj_get_style_text_font(l, LV_PART_MAIN);
    lv_obj_set_height(l, lines * lv_font_get_line_height(f) + (lines - 1) * lv_obj_get_style_text_line_space(l, LV_PART_MAIN));
}

// 跑马灯：放得下不动；放不下先停 UI_MARQUEE_PAUSE 看开头，再按 UI_MARQUEE_PX_S 向左循环滚，
// 首尾之间空 LV_LABEL_WAIT_CHAR_COUNT 个空格宽，每圈滚完再停一下（样张 out/ui/scroll/）。
// LVGL 按速度算的时长封顶约 10 秒（长名字会越滚越快），所以时长按文字宽度自己算，定成毫秒
#define UI_MARQUEE_PX_S   40
#define UI_MARQUEE_PAUSE  1500

void ui_label_marquee(lv_obj_t *l)
{
    static lv_anim_t tmpl;   // 只取 act_time（首次停顿）、repeat_delay、repeat_cnt
    static bool inited;
    if (!inited) {
        lv_anim_init(&tmpl);
        tmpl.act_time = -UI_MARQUEE_PAUSE;
        tmpl.repeat_delay = UI_MARQUEE_PAUSE;
        tmpl.repeat_cnt = LV_ANIM_REPEAT_INFINITE;
        inited = true;
    }
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_SCROLL_CIRCULAR);
    lv_obj_set_style_anim(l, &tmpl, 0);
}

void ui_marquee_text(lv_obj_t *l, const char *s)
{
    const lv_font_t *f = lv_obj_get_style_text_font(l, LV_PART_MAIN);
    lv_point_t sz;
    lv_text_get_size(&sz, s, f, 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    const int32_t d = sz.x + lv_font_get_glyph_width(f, ' ', ' ') * LV_LABEL_WAIT_CHAR_COUNT;
    lv_obj_set_style_anim_duration(l, (uint32_t)(d * 1000 / UI_MARQUEE_PX_S), 0);
    lv_label_set_text(l, s);
}

int32_t ui_text_w(const char *s, int size)
{
    lv_point_t p;
    lv_text_get_size(&p, s, ui_font(size), 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

lv_obj_t *ui_label_at(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w)
{
    lv_obj_t *l = ui_label(p, ui_font(size), c, txt);
    if (w > 0) {
        lv_obj_set_width(l, w);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
        ui_label_lines(l, 1);
    }
    ui_label_base(l, x, base);
    return l;
}

lv_obj_t *ui_label_center(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t base)
{
    lv_obj_t *l = ui_label_at(p, size, c, txt, UI_M, base, UI_W - 2 * UI_M);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    return l;
}

bool ui_text_if(lv_obj_t *l, const char *text)
{
    if (strcmp(lv_label_get_text(l), text) == 0) return false;
    lv_label_set_text(l, text);
    return true;
}

void ui_color_if(lv_obj_t *l, lv_color_t c)
{
    if (!lv_color_eq(lv_obj_get_style_text_color(l, 0), c)) lv_obj_set_style_text_color(l, c, 0);
}

lv_anim_t *ui_anim_go(void *var, lv_anim_exec_xcb_t cb, int32_t from, int32_t to, uint32_t ms, lv_anim_path_cb_t path,
                      lv_anim_completed_cb_t done)
{
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, var);
    lv_anim_set_exec_cb(&a, cb);
    lv_anim_set_values(&a, from, to);
    lv_anim_set_duration(&a, ms);
    lv_anim_set_path_cb(&a, path);
    if (done) lv_anim_set_completed_cb(&a, done);
    return lv_anim_start(&a);
}
