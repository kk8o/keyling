// 水晶部件、图标、底色与动效：界面各文件共用的画法（ui_priv.h 有说明）。内核与恢复固件都链接，代码量要省。
// 只在 LVGL 任务里或持 display_lock 时调用。
#include <math.h>
#include <string.h>
#include "esp_heap_caps.h"
#include "ui_priv.h"

// user_data 里的旗标：UI_XTL_* 之外
#define XTL_RIMSET  0x80u   // 亮边颜色由 ui_crystal_set_rim 指定，换本色时不改

#define WHITE lv_color_white()
#define BLACK lv_color_black()

static bool glass(void) { return ui_theme()->surface == UI_SURFACE_GLASS; }

lv_color_t ui_mix(lv_color_t a, lv_color_t b, uint8_t t) { return lv_color_mix(b, a, t); }

lv_color_t ui_on_color(lv_color_t bg)
{
    const uint32_t l = 299u * bg.red + 587u * bg.green + 114u * bg.blue;   // 0–255000
    // 玻璃：半透明面上，有色部件的字用本色（略提亮），暗色 / 中性部件用主文字色
    if (glass()) return l > 100000u ? ui_mix(bg, WHITE, ui_theme()->glass_ink) : UI_C_T1;
    return l > 140000u ? UI_C_INK : UI_C_T1;
}

static lv_color_t bg_at(int32_t y)
{
    if (y < 0) y = 0;
    if (y > UI_H - 1) y = UI_H - 1;
    return ui_mix(UI_C_BG_TOP, UI_C_BG_BOT, (uint8_t)(y * 255 / (UI_H - 1)));
}

// ---------- 柔光背景（主题有 glow_* 时）：整屏一张 RGB565 画在 PSRAM，ui_bg 按行切片引用，拼接处天然无缝 ----------
static uint16_t *s_bg_px;
static const ui_theme_t *s_bg_for;   // 画的是哪个主题的
#define BG_SLICES 4
static struct {
    int16_t y0, h;
    lv_image_dsc_t dsc;
} s_slice[BG_SLICES];
static int s_nslice;

static bool bg_glowing(const ui_theme_t *t) { return t->glow_a_opa || t->glow_b_opa; }

static void bg_render(const ui_theme_t *t)
{
    if (!s_bg_px) s_bg_px = heap_caps_malloc(UI_W * UI_H * 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_bg_px) return;
    const struct {
        uint32_t c;
        uint8_t opa, x, y, rx, ry;
    } g[2] = {   // 先画下层 B，再画上层 A（CSS 里先写的在上）
        {t->glow_b, t->glow_b_opa, t->glow_b_x, t->glow_b_y, t->glow_b_rx, t->glow_b_ry},
        {t->glow_a, t->glow_a_opa, t->glow_a_x, t->glow_a_y, t->glow_a_rx, t->glow_a_ry},
    };
    const float fade = t->glow_fade / 100.0f;
    for (int y = 0; y < UI_H; y++) {
        const lv_color_t base = bg_at(y);
        for (int x = 0; x < UI_W; x++) {
            float r = base.red, gg = base.green, b = base.blue;
            for (int k = 0; k < 2; k++) {
                if (!g[k].opa || !g[k].rx || !g[k].ry) continue;
                const float dx = (x + 0.5f - g[k].x * UI_W / 100.0f) / (g[k].rx * UI_W / 100.0f);
                const float dy = (y + 0.5f - g[k].y * UI_H / 100.0f) / (g[k].ry * UI_H / 100.0f);
                const float a = g[k].opa / 255.0f * (1.0f - sqrtf(dx * dx + dy * dy) / fade);
                if (a <= 0) continue;
                r += ((g[k].c >> 16 & 255) - r) * a;
                gg += ((g[k].c >> 8 & 255) - gg) * a;
                b += ((g[k].c & 255) - b) * a;
            }
            const int ri = (int)(r + 0.5f), gi = (int)(gg + 0.5f), bi = (int)(b + 0.5f);
            s_bg_px[y * UI_W + x] = (uint16_t)((ri >> 3) << 11 | (gi >> 2) << 5 | bi >> 3);
        }
    }
    s_bg_for = t;
}

static const lv_image_dsc_t *bg_slice(int32_t y0, int32_t h)
{
    for (int i = 0; i < s_nslice; i++)
        if (s_slice[i].y0 == y0 && s_slice[i].h == h) return &s_slice[i].dsc;
    if (s_nslice == BG_SLICES || y0 < 0 || y0 + h > UI_H) return NULL;
    lv_image_dsc_t *d = &s_slice[s_nslice].dsc;
    s_slice[s_nslice].y0 = (int16_t)y0;
    s_slice[s_nslice].h = (int16_t)h;
    s_nslice++;
    memset(d, 0, sizeof(*d));
    d->header.magic = LV_IMAGE_HEADER_MAGIC;
    d->header.cf = LV_COLOR_FORMAT_RGB565;
    d->header.w = UI_W;
    d->header.h = h;
    d->header.stride = UI_W * 2;
    d->data_size = UI_W * h * 2;
    d->data = (const uint8_t *)(s_bg_px + y0 * UI_W);
    return d;
}

void ui_bg(lv_obj_t *obj, int32_t y0, int32_t h)
{
    const ui_theme_t *t = ui_theme();
    if (bg_glowing(t)) {
        if (s_bg_for != t) bg_render(t);
        const lv_image_dsc_t *d = s_bg_px ? bg_slice(y0, h) : NULL;
        if (d) {
            lv_obj_set_style_bg_color(obj, bg_at(y0), 0);
            lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, 0);
            lv_obj_set_style_bg_image_src(obj, d, 0);
            return;
        }
    }
    lv_obj_set_style_bg_color(obj, bg_at(y0), 0);
    lv_obj_set_style_bg_grad_color(obj, bg_at(y0 + h - 1), 0);
    lv_obj_set_style_bg_grad_dir(obj, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, 0);
}

void ui_label_base(lv_obj_t *l, int32_t x, int32_t baseline)
{
    const lv_font_t *f = lv_obj_get_style_text_font(l, LV_PART_MAIN);
    lv_obj_set_pos(l, x, baseline - (lv_font_get_line_height(f) - f->base_line));
}

// ---------- 水晶 ----------
static uint32_t xtl_flags(lv_obj_t *o) { return (uint32_t)(uintptr_t)lv_obj_get_user_data(o); }

static int32_t xtl_inset(int32_t h) { return h >= 34 ? 2 : 1; }   // 高光离外沿的距离（含 1 px 亮边）
int32_t ui_crystal_inset(int32_t h) { return xtl_inset(h); }

// 玻璃：圆（状态点、停止球）是实心本色，其它是半透明面
static bool xtl_round(lv_obj_t *o)
{
    return lv_obj_get_style_radius(o, 0) == LV_RADIUS_CIRCLE &&
           lv_obj_get_style_width(o, 0) == lv_obj_get_style_height(o, 0);
}

static void xtl_layout(lv_obj_t *o, int32_t h)
{
    const ui_theme_t *t = ui_theme();
    const uint32_t fl = xtl_flags(o);
    const int32_t gi = xtl_inset(h);
    const int32_t r = lv_obj_get_style_radius(o, 0);
    lv_obj_set_style_pad_all(o, gi - 1, 0);   // 内容区与水晶一致，视图里的子对象坐标不随画法变
    lv_obj_t *gloss = lv_obj_get_child(o, 0);
    if (glass()) {   // 顶边一道 1 px 高光，只在直边上
        const int32_t w = lv_obj_get_style_width(o, 0), rr = LV_MIN(r, h / 2);
        lv_obj_set_pos(gloss, rr - (gi - 1), 2 - gi);
        lv_obj_set_size(gloss, LV_MAX(0, w - 2 * rr), 1);
        lv_obj_set_style_radius(gloss, 0, 0);
        return;
    }
    lv_obj_set_size(gloss, lv_pct(100), h * t->xtl_hi_h / 100);
    lv_obj_set_style_radius(gloss, r > gi ? r - gi : 0, 0);
    if (fl & UI_XTL_REFRACT) {
        lv_obj_t *rf = lv_obj_get_child(o, 1);
        lv_obj_set_pos(rf, lv_pct(t->xtl_rf_x), h * t->xtl_rf_y / 100 - gi);
        lv_obj_set_size(rf, lv_pct(t->xtl_rf_w), h * t->xtl_rf_h / 100);
        lv_obj_set_style_radius(rf, LV_MIN(r, h * t->xtl_rf_r / 100), 0);
    }
    if (lv_obj_get_style_shadow_opa(o, 0)) lv_obj_set_style_shadow_width(o, LV_MAX(t->xtl_glow_w_min, h * t->xtl_glow_w / 100), 0);
}

void ui_crystal_set_color(lv_obj_t *o, lv_color_t c)
{
    const ui_theme_t *t = ui_theme();
    const uint32_t fl = xtl_flags(o);
    if (glass()) {
        if (xtl_round(o)) {                 // 实心本色
            lv_obj_set_style_bg_color(o, c, 0);
            lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
            if (!(fl & XTL_RIMSET)) lv_obj_set_style_border_opa(o, 0, 0);
        } else if (fl & UI_XTL_SOFT) {      // 面板：白色叠加
            lv_obj_set_style_bg_color(o, WHITE, 0);
            lv_obj_set_style_bg_opa(o, t->glass_fill, 0);
            if (!(fl & XTL_RIMSET)) {
                lv_obj_set_style_border_color(o, WHITE, 0);
                lv_obj_set_style_border_opa(o, t->glass_rim, 0);
            }
        } else {                            // 有色部件：本色叠加 + 本色亮边
            lv_obj_set_style_bg_color(o, c, 0);
            lv_obj_set_style_bg_opa(o, t->glass_tint, 0);
            if (!(fl & XTL_RIMSET)) {
                lv_obj_set_style_border_color(o, c, 0);
                lv_obj_set_style_border_opa(o, t->glass_tint_rim, 0);
            }
        }
        return;
    }
    lv_obj_set_style_bg_color(o, ui_mix(c, WHITE, t->xtl_top_white), 0);
    lv_obj_set_style_bg_grad_color(o, ui_mix(c, BLACK, t->xtl_bot_black), 0);
    if (!(fl & XTL_RIMSET)) lv_obj_set_style_border_color(o, ui_mix(c, WHITE, t->xtl_rim_white), 0);
    lv_obj_set_style_shadow_color(o, c, 0);
    if (fl & UI_XTL_REFRACT) {
        lv_obj_t *rf = lv_obj_get_child(o, 1);
        lv_obj_set_style_bg_color(rf, ui_mix(c, WHITE, t->xtl_rf_white), 0);
        lv_obj_set_style_bg_grad_color(rf, ui_mix(c, WHITE, t->xtl_rf_white), 0);
    }
}

void ui_crystal_set_glow(lv_obj_t *o, lv_opa_t opa)
{
    const ui_theme_t *t = ui_theme();
    if (glass()) opa = 0;   // 玻璃不投光：画面干净，也省每次重算阴影
    lv_obj_set_style_shadow_opa(o, opa, 0);
    if (opa) {
        lv_obj_set_style_shadow_width(o, LV_MAX(t->xtl_glow_w_min, lv_obj_get_style_height(o, 0) * t->xtl_glow_w / 100), 0);
        lv_obj_set_style_shadow_offset_y(o, t->xtl_glow_dy, 0);
    }
}

void ui_crystal_set_rim(lv_obj_t *o, lv_color_t c, lv_opa_t opa)
{
    lv_obj_set_user_data(o, (void *)(uintptr_t)(xtl_flags(o) | XTL_RIMSET));
    lv_obj_set_style_border_color(o, c, 0);
    lv_obj_set_style_border_opa(o, opa, 0);
}

void ui_crystal_set_size(lv_obj_t *o, int32_t w, int32_t h)
{
    lv_obj_set_size(o, w, h);
    xtl_layout(o, h);
}

lv_obj_t *ui_crystal(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h, int32_t r, lv_color_t color,
                     uint32_t flags)
{
    const ui_theme_t *t = ui_theme();
    const bool soft = flags & UI_XTL_SOFT;
    lv_obj_t *o = ui_box(parent);
    lv_obj_set_user_data(o, (void *)(uintptr_t)flags);
    lv_obj_set_overflow_visible(o, true);   // 字可以超出本体（20 号字行高比胶囊高）
    lv_obj_set_pos(o, x, y);
    lv_obj_set_size(o, w, h);
    lv_obj_set_style_radius(o, r, 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_border_width(o, 1, 0);
    lv_obj_set_style_border_opa(o, soft ? t->xtl_rim_opa_soft : t->xtl_rim_opa, 0);

    lv_obj_t *gloss = ui_box(o);
    lv_obj_set_style_bg_color(gloss, WHITE, 0);
    lv_obj_set_style_bg_opa(gloss, LV_OPA_COVER, 0);
    if (glass()) {
        lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_NONE, 0);
        lv_obj_set_style_bg_opa(gloss, t->glass_hi, 0);
    } else {
        lv_obj_set_style_bg_grad_color(gloss, WHITE, 0);
        lv_obj_set_style_bg_grad_dir(gloss, LV_GRAD_DIR_VER, 0);
        lv_obj_set_style_bg_main_opa(gloss, soft ? t->xtl_hi_top_soft : t->xtl_hi_top, 0);
        lv_obj_set_style_bg_grad_opa(gloss, soft ? t->xtl_hi_bot_soft : t->xtl_hi_bot, 0);
    }
    if (flags & UI_XTL_REFRACT) {
        lv_obj_t *rf = ui_box(o);
        lv_obj_set_style_bg_grad_dir(rf, LV_GRAD_DIR_VER, 0);
        lv_obj_set_style_bg_opa(rf, LV_OPA_COVER, 0);
        lv_obj_set_style_bg_main_opa(rf, 0, 0);
        lv_obj_set_style_bg_grad_opa(rf, t->xtl_rf_opa, 0);
        if (glass()) lv_obj_set_style_bg_opa(rf, LV_OPA_TRANSP, 0);   // 玻璃没有底部回光（子对象留着，序号不变）
    }
    ui_crystal_set_color(o, color);
    ui_crystal_set_glow(o, (flags & UI_XTL_GLOW) ? t->xtl_glow : 0);
    xtl_layout(o, h);
    return o;
}

lv_obj_t *ui_card(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h)
{
    return ui_crystal(parent, x, y, w, h, UI_R_CARD, UI_C_CARD, UI_XTL_SOFT);
}

lv_obj_t *ui_ball(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, lv_color_t color, uint32_t flags)
{
    return ui_crystal(parent, cx - r, cy - r, 2 * r, 2 * r, LV_RADIUS_CIRCLE, color,
                      flags | (r >= 8 ? UI_XTL_REFRACT : 0));
}

// ---------- 胶囊 ----------
#define CHIP_H     22
#define CHIP_PAD   8
#define CHIP_BASE  17   // 字的基线离胶囊顶边

int32_t ui_chip_width(const char *text)
{
    lv_point_t sz;
    lv_text_get_size(&sz, text ? text : "", ui_font(UI_FONT_SMALL), 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return sz.x + 2 * CHIP_PAD;
}

static void chip_place(lv_obj_t *chip, lv_obj_t *l)
{
    const lv_font_t *f = ui_font(UI_FONT_SMALL);
    const int32_t inset = xtl_inset(CHIP_H);
    lv_obj_align(l, LV_ALIGN_TOP_MID, 0, CHIP_BASE - (lv_font_get_line_height(f) - f->base_line) - inset);
    (void)chip;
}

lv_obj_t *ui_chip(lv_obj_t *parent, int32_t x, int32_t y, lv_color_t color, const char *text)
{
    lv_obj_t *chip = ui_crystal(parent, x, y, ui_chip_width(text), CHIP_H, LV_RADIUS_CIRCLE, color, UI_XTL_GLOW);
    lv_obj_t *l = ui_label(chip, ui_font(UI_FONT_SMALL), ui_on_color(color), text);
    lv_obj_set_user_data(l, (void *)(uintptr_t)lv_color_to_u32(color));
    chip_place(chip, l);
    return chip;
}

void ui_chip_set(lv_obj_t *chip, lv_color_t color, const char *text)
{
    lv_obj_t *l = lv_obj_get_child(chip, -1);
    const uint32_t cu = lv_color_to_u32(color);
    if ((uint32_t)(uintptr_t)lv_obj_get_user_data(l) != cu) {
        lv_obj_set_user_data(l, (void *)(uintptr_t)cu);
        ui_crystal_set_color(chip, color);
        lv_obj_set_style_text_color(l, ui_on_color(color), 0);
    }
    if (text && strcmp(lv_label_get_text(l), text) != 0) {
        lv_label_set_text(l, text);
        ui_crystal_set_size(chip, ui_chip_width(text), CHIP_H);
        chip_place(chip, l);
    }
}

// ---------- 进度管 ----------
static void tube_fill_w(void *var, int32_t w)
{
    lv_obj_t *fill = var;
    ui_crystal_set_size(fill, w, lv_obj_get_style_height(fill, 0));
}

lv_obj_t *ui_tube(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h, lv_color_t color)
{
    const ui_theme_t *th = ui_theme();
    lv_obj_t *t = ui_box(parent);
    lv_obj_set_overflow_visible(t, true);
    lv_obj_set_pos(t, x, y);
    lv_obj_set_size(t, w, h);
    lv_obj_set_style_radius(t, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(t, lv_color_hex(th->groove), 0);
    lv_obj_set_style_bg_opa(t, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(t, 1, 0);
    lv_obj_set_style_border_color(t, WHITE, 0);
    lv_obj_set_style_border_opa(t, th->groove_rim, 0);
    lv_obj_t *sh = ui_box(t);   // 上沿内阴影
    lv_obj_set_size(sh, lv_pct(100), h * th->groove_sh_h / 100);
    lv_obj_set_style_radius(sh, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(sh, BLACK, 0);
    lv_obj_set_style_bg_grad_color(sh, BLACK, 0);
    lv_obj_set_style_bg_grad_dir(sh, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(sh, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_main_opa(sh, th->groove_sh, 0);
    lv_obj_set_style_bg_grad_opa(sh, 0, 0);
    lv_obj_t *fill = ui_crystal(t, -1, -1, h, h, LV_RADIUS_CIRCLE, color, UI_XTL_GLOW);
    lv_obj_set_user_data(t, (void *)(intptr_t)-1);   // 当前百分比
    lv_obj_set_hidden(fill, true);
    if (glass()) {   // 细槽（白色淡底，无边、无内阴影）+ 实心渐变填充
        lv_obj_set_style_bg_color(t, WHITE, 0);
        lv_obj_set_style_bg_opa(t, th->glass_track, 0);
        lv_obj_set_style_border_width(t, 0, 0);
        lv_obj_set_hidden(sh, true);
        lv_obj_set_pos(fill, 0, 0);   // 水晶的 (-1,-1) 是为了盖住 1 px 槽边；玻璃没有槽边

        ui_tube_set_color(t, color);
    }
    return t;
}

void ui_tube_set(lv_obj_t *t, int32_t pct, bool anim)
{
    if (pct > 100) pct = 100;
    const intptr_t cur = (intptr_t)lv_obj_get_user_data(t);
    if (cur == pct) return;
    lv_obj_set_user_data(t, (void *)(intptr_t)pct);
    lv_obj_t *fill = lv_obj_get_child(t, 1);
    if (pct < 0) {
        lv_anim_delete(fill, tube_fill_w);
        lv_obj_set_hidden(fill, true);
        return;
    }
    const int32_t w = lv_obj_get_style_width(t, 0), h = lv_obj_get_style_height(t, 0);
    const int32_t to = LV_MAX(h, w * pct / 100);
    lv_anim_delete(fill, tube_fill_w);
    if (cur < 0 || !anim) {
        tube_fill_w(fill, to);
    } else {
        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, fill);
        lv_anim_set_exec_cb(&a, tube_fill_w);
        lv_anim_set_values(&a, lv_obj_get_style_width(fill, 0), to);
        lv_anim_set_duration(&a, UI_ANIM_VALUE);
        lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
        lv_anim_start(&a);
    }
    lv_obj_set_hidden(fill, false);
}

lv_obj_t *ui_tube_fill(lv_obj_t *t) { return lv_obj_get_child(t, 1); }
void ui_tube_set_color(lv_obj_t *t, lv_color_t color)
{
    lv_obj_t *fill = ui_tube_fill(t);
    if (!glass()) {
        ui_crystal_set_color(fill, color);
        return;
    }
    // 玻璃：主色进度条是冰蓝 → 靛紫的横向渐变（同官网按钮），语义色（琥珀、红、绿）用纯色
    lv_obj_set_style_bg_color(fill, color, 0);
    lv_obj_set_style_bg_grad_color(fill, lv_color_eq(color, UI_C_ACCENT) ? UI_C_ACCENT2 : color, 0);
    lv_obj_set_style_bg_grad_dir(fill, LV_GRAD_DIR_HOR, 0);
    lv_obj_set_style_bg_opa(fill, LV_OPA_COVER, 0);
    lv_obj_set_style_border_opa(fill, 0, 0);
    lv_obj_set_hidden(lv_obj_get_child(fill, 0), true);   // 不要顶边高光
}

// ---------- 图标 ----------
ui_icon_t ui_icon_of(status_id_t id)
{
#define UI_ICF_NONE     UI_IC_NONE
#define UI_ICF_WIFI     UI_IC_WIFI3
#define UI_ICF_WIFI_OFF UI_IC_WIFI0
#define UI_ICF_WARN     UI_IC_ALERT
#define UI_ICF_OK       UI_IC_CHECK
#define UI_ICF_DOWNLOAD UI_IC_DOWNLOAD
#define UI_ICF_REFRESH  UI_IC_REFRESH
#define UI_ICF_KEYBOARD UI_IC_KEYBOARD
#define UI_ICF_EYE      UI_IC_TARGET
#define UI_ICF_POWER    UI_IC_POWER
#define UI_ICF_HOME     UI_IC_NONE
#define UI_ICF_LOCK     UI_IC_LOCK
    static const uint8_t map[STATUS__COUNT] = {
#define STATUS(id, kind, view, prio, led, icon, text, text_en) [STATUS_##id] = UI_ICF_##icon,
#include "status_map.def"
#undef STATUS
    };
    return id < STATUS__COUNT ? (ui_icon_t)map[id] : UI_IC_NONE;
}

static const lv_image_dsc_t *icon_src(ui_icon_t ic, int32_t size)
{
    if (ic <= UI_IC_NONE || ic >= UI_IC__COUNT) return NULL;
    return size < 21 ? ui_icons_18[ic] : ui_icons_24[ic];
}

// user_data：低 8 位图标，8–15 位档位，16 位起颜色变了与否靠样式比较
lv_obj_t *ui_icon(lv_obj_t *parent, ui_icon_t ic, int32_t size, lv_color_t color)
{
    lv_obj_t *img = lv_image_create(parent);
    lv_obj_remove_style_all(img);
    lv_obj_set_user_data(img, (void *)(uintptr_t)(((size < 21 ? 18u : 24u) << 8) | 0xFFu));
    lv_obj_set_style_image_recolor_opa(img, LV_OPA_COVER, 0);
    ui_icon_set(img, ic, color);
    return img;
}

void ui_icon_set(lv_obj_t *img, ui_icon_t ic, lv_color_t color)
{
    const uint32_t ud = (uint32_t)(uintptr_t)lv_obj_get_user_data(img);
    const int32_t size = (int32_t)(ud >> 8);
    if ((ud & 0xFFu) != (uint32_t)ic) {
        lv_obj_set_user_data(img, (void *)(uintptr_t)((ud & ~0xFFu) | (uint32_t)ic));
        const lv_image_dsc_t *src = icon_src(ic, size);
        if (src) lv_image_set_src(img, src);
        lv_obj_set_hidden(img, src == NULL);
    }
    if (!lv_color_eq(lv_obj_get_style_image_recolor(img, 0), color)) lv_obj_set_style_image_recolor(img, color, 0);
}

// ---------- 动效 ----------
static void enter_exec(void *var, int32_t v)   // v: 0 → 256
{
    lv_obj_t *o = var;
    lv_obj_set_style_opa(o, (lv_opa_t)(v >= 256 ? 255 : v), 0);
}

static void enter_y(void *var, int32_t v) { lv_obj_set_style_translate_y(var, v, 0); }

static void enter_done(lv_anim_t *a)
{
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_OPA, 0);
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_TRANSLATE_Y, 0);
}

void ui_anim_enter(lv_obj_t *obj, int32_t dy, uint32_t delay_ms)
{
    lv_anim_delete(obj, NULL);
    lv_obj_set_style_opa(obj, LV_OPA_TRANSP, 0);
    lv_obj_set_style_translate_y(obj, dy, 0);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, obj);
    lv_anim_set_duration(&a, UI_ANIM_ENTER);
    lv_anim_set_delay(&a, delay_ms);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
    lv_anim_set_exec_cb(&a, enter_exec);
    lv_anim_set_values(&a, 0, 256);
    lv_anim_start(&a);
    lv_anim_set_exec_cb(&a, enter_y);
    lv_anim_set_values(&a, dy, 0);
    lv_anim_set_completed_cb(&a, enter_done);
    lv_anim_start(&a);
}

static void fade_exec(void *var, int32_t v) { lv_obj_set_style_opa(var, (lv_opa_t)v, 0); }

static void fade_done_hide(lv_anim_t *a)
{
    lv_obj_set_hidden(a->var, true);
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_OPA, 0);
}

void ui_anim_fade_out(lv_obj_t *obj, bool hide_at_end)
{
    lv_anim_delete(obj, NULL);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, obj);
    lv_anim_set_duration(&a, UI_ANIM_FADE);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_in);
    lv_anim_set_exec_cb(&a, fade_exec);
    lv_anim_set_values(&a, lv_obj_get_style_opa(obj, 0), 0);
    if (hide_at_end) lv_anim_set_completed_cb(&a, fade_done_hide);
    lv_anim_start(&a);
}
