// 水晶部件、图标、底色与动效：界面各文件共用的画法（ui_priv.h 有说明）。内核与恢复固件都链接，代码量要省。
// 部件按主题的 surface 换画法：水晶（0）、玻璃（1，B）、扁平（2，A：几乎无框）、线描（3，C：1 px 线框、方角）。
// 只在 LVGL 任务里或持 display_lock 时调用。
#include <math.h>
#include <string.h>
#include "esp_heap_caps.h"
#include "misc/cache/instance/lv_image_cache.h"  // lv_image_cache_drop（不在公开头里）
#include "ui_priv.h"

// user_data 里的旗标：UI_XTL_* 之外
#define XTL_RIMSET  0x80u   // 亮边颜色由 ui_crystal_set_rim 指定，换本色时不改

#define WHITE lv_color_white()
#define BLACK lv_color_black()

static bool glass(void) { return ui_theme()->surface == UI_SURFACE_GLASS; }
// 扁平、线描：没有高光、回光、投光。这两种只在内核（g_ui_kit_ext 由风格登记表挂上），恢复固件里恒为假
static bool plain(void) { return g_ui_kit_ext && ui_theme()->surface >= UI_SURFACE_FLAT; }
static bool line(void) { return g_ui_kit_ext && ui_theme()->surface == UI_SURFACE_LINE; }

lv_color_t ui_mix(lv_color_t a, lv_color_t b, uint8_t t) { return lv_color_mix(b, a, t); }

static uint32_t lum(lv_color_t c) { return 299u * c.red + 587u * c.green + 114u * c.blue; }   // 0–255000

lv_color_t ui_on_color(lv_color_t bg)
{
    const uint32_t l = lum(bg);
    // 玻璃：半透明面上，有色部件的字用本色（略提亮），暗色 / 中性部件用主文字色；
    // 扁平、线描：有色部件是深底 + 本色框，字直接用本色
    if (plain()) return l > 100000u ? bg : UI_C_T1;
    if (glass()) return l > 100000u ? ui_mix(bg, WHITE, ui_theme()->glass_ink) : UI_C_T1;
    return l > 140000u ? UI_C_INK : UI_C_T1;
}

static lv_color_t bg_at(int32_t y)
{
    if (y < 0) y = 0;
    if (y > UI_H - 1) y = UI_H - 1;
    return ui_mix(UI_C_BG_TOP, UI_C_BG_BOT, (uint8_t)(y * 255 / (UI_H - 1)));
}

// ---------- 背景图（主题有柔光 glow_* 或点阵 bg_dot_step 时）：整屏一张 RGB565 画在 PSRAM，ui_bg 按行切片引用，
// 拼接处天然无缝 ----------
static uint16_t *s_bg_px;
static const ui_theme_t *s_bg_for;   // 画的是哪个主题的
#define BG_SLICES 4
static struct {
    int16_t y0, h;
    lv_image_dsc_t dsc;
} s_slice[BG_SLICES];
static int s_nslice;

static bool bg_image(const ui_theme_t *t) { return t->glow_a_opa || t->glow_b_opa || t->bg_dot_step; }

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
    // 点阵（C）：每 step 一个 1 px 点，坐标 (step/2 + step·i, step/2 + 2 + step·j)，即样张 ui_directions.py c_bg 的 (4+8i, 6+8j)
    const int st = t->bg_dot_step;
    if (st > 0) {
        const uint16_t dot = lv_color_to_u16(lv_color_hex(t->bg_dot));
        for (int y = st / 2 + 2; y < UI_H; y += st)
            for (int x = st / 2; x < UI_W; x += st) s_bg_px[y * UI_W + x] = dot;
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

// 换主题（stick_ui.c 的 theme_rebuild）：切片作废、整屏图按新主题重画（新主题没有柔光、点阵就释放），
// 之后用到背景的对象都要重新 ui_bg（screen、系统页容器重设，监视页整层重建）
void ui_bg_reset(void)
{
    for (int i = 0; i < s_nslice; i++) lv_image_cache_drop(&s_slice[i].dsc);
    s_nslice = 0;
    s_bg_for = NULL;
    if (s_bg_px && !bg_image(ui_theme())) {
        heap_caps_free(s_bg_px);
        s_bg_px = NULL;
    }
}

void ui_bg(lv_obj_t *obj, int32_t y0, int32_t h)
{
    const ui_theme_t *t = ui_theme();
    if (bg_image(t)) {
        if (s_bg_for != t) bg_render(t);
        const lv_image_dsc_t *d = s_bg_px ? bg_slice(y0, h) : NULL;
        if (d) {
            lv_obj_set_style_bg_color(obj, bg_at(y0), 0);
            lv_obj_set_style_bg_grad_dir(obj, LV_GRAD_DIR_NONE, 0);   // 换主题前可能是渐变底
            lv_obj_set_style_bg_opa(obj, LV_OPA_COVER, 0);
            lv_obj_set_style_bg_image_src(obj, d, 0);
            return;
        }
    }
    lv_obj_set_style_bg_image_src(obj, NULL, 0);   // 换主题前可能是柔光图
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
    if (plain()) return;                      // 高光、回光藏着（ui_crystal 里）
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

// 扁平、线描：实心（状态点、UI_XTL_SOLID）本色；面板不填充、一道 frame 细框；有色部件深底（扁平 surf、线描 bg_top）+
// 本色框（亮色，frame_opa）或 frame_hi 框（中性色）
static void plain_color(lv_obj_t *o, lv_color_t c, uint32_t fl)
{
    const ui_theme_t *t = ui_theme();
    const bool rim = !(fl & XTL_RIMSET);
    lv_color_t bc = lv_color_hex(t->frame_hi);
    lv_opa_t bo = LV_OPA_COVER;
    if ((fl & UI_XTL_SOLID) || xtl_round(o)) {
        lv_obj_set_style_bg_color(o, c, 0);
        lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
        bo = 0;
    } else if (fl & UI_XTL_SOFT) {
        lv_obj_set_style_bg_opa(o, LV_OPA_TRANSP, 0);
        bc = lv_color_hex(t->frame);
    } else {
        lv_obj_set_style_bg_color(o, line() ? UI_C_BG_TOP : UI_C_SURF, 0);
        lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
        if (lum(c) > 100000u) bc = c, bo = t->frame_opa;
    }
    if (rim) {
        lv_obj_set_style_border_color(o, bc, 0);
        lv_obj_set_style_border_opa(o, bo, 0);
    }
}

void ui_crystal_set_color(lv_obj_t *o, lv_color_t c)
{
    const ui_theme_t *t = ui_theme();
    const uint32_t fl = xtl_flags(o);
    if (plain()) {
        g_ui_kit_ext->color(o, c, fl);
        return;
    }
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
    if (glass() || plain()) opa = 0;   // 玻璃、扁平、线描不投光：画面干净，也省每次重算阴影
    lv_obj_set_style_shadow_opa(o, opa, 0);
    if (opa) {
        lv_obj_set_style_shadow_width(o, LV_MAX(t->xtl_glow_w_min, lv_obj_get_style_height(o, 0) * t->xtl_glow_w / 100), 0);
        lv_obj_set_style_shadow_offset_y(o, t->xtl_glow_dy, 0);
    }
}

void ui_crystal_set_rim(lv_obj_t *o, lv_color_t c, lv_opa_t opa)
{
    if (plain()) opa = ui_theme()->frame_opa;   // 语义色细框：浓淡由风格定（样张 A 150、C 200）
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
    // 线描是方角：小圆点以外，面板取 r_card、部件取 r_small（调用方给的更小就用它的）
    if (line() && !(r == LV_RADIUS_CIRCLE && w == h)) r = LV_MIN(r, soft ? t->r_card : t->r_small);
    lv_obj_set_style_radius(o, r, 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_grad_dir(o, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_border_width(o, 1, 0);
    lv_obj_set_style_border_opa(o, soft ? t->xtl_rim_opa_soft : t->xtl_rim_opa, 0);

    lv_obj_t *gloss = ui_box(o);
    lv_obj_set_style_bg_color(gloss, WHITE, 0);
    lv_obj_set_style_bg_opa(gloss, LV_OPA_COVER, 0);
    if (glass() || plain()) {   // 扁平、线描也是纯色面（高光藏着）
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
        lv_obj_set_hidden(rf, plain());
    }
    lv_obj_set_hidden(gloss, plain());   // 扁平、线描没有高光（子对象留着，序号不变）
    ui_crystal_set_color(o, color);
    ui_crystal_set_glow(o, (flags & UI_XTL_GLOW) ? t->xtl_glow : 0);
    xtl_layout(o, h);
    return o;
}

lv_obj_t *ui_card(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h)
{
    return ui_crystal(parent, x, y, w, h, UI_R_CARD, UI_C_CARD, UI_XTL_SOFT);
}

// 线描：r ≥ 8 的球（提示条的色块、停止钮）是方块，小状态点仍是圆
lv_obj_t *ui_ball(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, lv_color_t color, uint32_t flags)
{
    return ui_crystal(parent, cx - r, cy - r, 2 * r, 2 * r, line() && r >= 8 ? 0 : LV_RADIUS_CIRCLE, color,
                      flags | UI_XTL_SOLID | (r >= 8 ? UI_XTL_REFRACT : 0));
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
    if (line()) lv_obj_invalidate(lv_obj_get_parent(fill));   // 格子按填充宽度画在槽上
}

// 线描：分段格子（样张 ui_styles.py 的 grad_bar）。n = max(8, 宽 / 8) 格、间隔 2 px，亮的格数 = 填充宽度占比；
// 填充对象本身不画，只当动画的宽度、颜色（bg_color）的存放处
static void tube_seg_draw(lv_event_t *e)
{
    lv_obj_t *t = lv_event_get_current_target_obj(e);
    lv_obj_t *fill = ui_tube_fill(t);
    lv_area_t a, s;
    lv_obj_get_coords(t, &a);
    const int32_t w = lv_area_get_width(&a), n = LV_MAX(8, w / 8);
    const int32_t on = lv_obj_is_hidden(fill) ? 0 : (2 * n * lv_obj_get_style_width(fill, 0) + w) / (2 * w);
    lv_draw_rect_dsc_t d;
    lv_draw_rect_dsc_init(&d);
    s = a;
    for (int32_t i = 0; i < n; i++) {
        s.x1 = a.x1 + i * (w + 2) / n;
        s.x2 = a.x1 + (i + 1) * (w + 2) / n - 3;
        d.bg_color = i < on ? lv_obj_get_style_bg_color(fill, 0) : lv_color_hex(ui_theme()->track);
        lv_draw_rect(lv_event_get_layer(e), &d, &s);
    }
}

// 扁平：track 色细线（高 h ≥ 4 时 h − 2，贴底）+ 实心填充；线描：格子比槽上下各宽出约 1 px（样张 y0 − 1 … y1 + 1）
static void tube_plain(lv_obj_t *t, int32_t x, int32_t y, int32_t w, int32_t h)
{
    lv_obj_t *fill = ui_tube_fill(t);
    lv_obj_set_hidden(lv_obj_get_child(t, 0), true);   // 没有内阴影
    lv_obj_set_style_border_width(t, 0, 0);
    lv_obj_set_user_data(fill, (void *)(uintptr_t)(xtl_flags(fill) | UI_XTL_SOLID));
    if (line()) {
        lv_obj_set_pos(t, x, y - 1);
        lv_obj_set_size(t, w, h + 1);
        lv_obj_set_style_bg_opa(t, LV_OPA_TRANSP, 0);
        lv_obj_add_event_cb(t, tube_seg_draw, LV_EVENT_DRAW_MAIN, NULL);
        return;
    }
    const int32_t th = h >= 4 ? h - 2 : h;
    lv_obj_set_pos(t, x, y + h - th);
    lv_obj_set_size(t, w, th);
    lv_obj_set_style_bg_color(t, lv_color_hex(ui_theme()->track), 0);
    lv_obj_set_pos(fill, 0, 0);
    ui_crystal_set_size(fill, th, th);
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
    } else if (plain()) {
        g_ui_kit_ext->tube(t, x, y, w, h);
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
        lv_obj_invalidate(t);
        return;
    }
    const int32_t w = lv_obj_get_style_width(t, 0), h = lv_obj_get_style_height(t, 0);
    const int32_t to = line() ? w * pct / 100 : LV_MAX(h, w * pct / 100);   // 格子从 0 格起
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
    if (line()) {   // 填充不画，颜色给格子用
        lv_obj_set_style_bg_color(fill, color, 0);
        lv_obj_set_style_bg_opa(fill, LV_OPA_TRANSP, 0);
        lv_obj_set_style_border_opa(fill, 0, 0);
        lv_obj_invalidate(t);
        return;
    }
    // 扁平：主色进度是白色细线（冰蓝只做点缀），语义色照旧
    if (plain() && lv_color_eq(color, UI_C_ACCENT)) color = UI_C_T1;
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

// ---------- 刻度环 ----------
typedef struct {
    int16_t len, n, dash, lw, start, span;
    lv_color_t on, off;
    lv_opa_t opa;
} dial_t;

static void dial_draw(lv_event_t *e)
{
    lv_obj_t *o = lv_event_get_current_target_obj(e);
    const dial_t *d = lv_obj_get_user_data(o);
    if (!d || !d->opa || d->n <= 0) return;
    lv_area_t a;
    lv_obj_get_coords(o, &a);
    const float cx = (a.x1 + a.x2) / 2.0f, cy = (a.y1 + a.y2) / 2.0f;
    const float r1 = lv_area_get_width(&a) / 2.0f - 1.5f, r0 = r1 - d->len;
    lv_draw_line_dsc_t ld;
    lv_draw_line_dsc_init(&ld);
    ld.width = d->lw;
    ld.opa = d->opa;
    for (int i = 0; i < d->n; i++) {
        const float deg = i * 360.0f / d->n, rel = fmodf(deg - d->start + 720.0f, 360.0f);
        ld.color = d->span >= 360 || rel < d->span ? d->on : d->off;
        const float a0 = deg * ((float)M_PI / 180), a1 = (deg + d->dash) * ((float)M_PI / 180);
        const float r2 = d->len ? r0 : r1, a2 = d->len ? a0 : a1;
        ld.p1.x = (lv_value_precise_t)lroundf(cx + r1 * sinf(a0));
        ld.p1.y = (lv_value_precise_t)lroundf(cy - r1 * cosf(a0));
        ld.p2.x = (lv_value_precise_t)lroundf(cx + r2 * sinf(a2));
        ld.p2.y = (lv_value_precise_t)lroundf(cy - r2 * cosf(a2));
        lv_draw_line(lv_event_get_layer(e), &ld);
    }
}

static void dial_del(lv_event_t *e) { lv_free(lv_obj_get_user_data(lv_event_get_current_target_obj(e))); }

lv_obj_t *ui_dial(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, int32_t len, int32_t n, int32_t dash, int32_t lw)
{
    lv_obj_t *o = ui_box(parent);
    dial_t *d = lv_malloc_zeroed(sizeof(*d));
    if (d) *d = (dial_t){.len = (int16_t)len, .n = (int16_t)n, .dash = (int16_t)dash, .lw = (int16_t)lw, .span = 360,
                         .on = UI_C_ACCENT, .off = lv_color_hex(ui_theme()->track), .opa = LV_OPA_COVER};
    lv_obj_set_user_data(o, d);
    lv_obj_add_event_cb(o, dial_draw, LV_EVENT_DRAW_MAIN, NULL);
    lv_obj_add_event_cb(o, dial_del, LV_EVENT_DELETE, NULL);
    ui_dial_move(o, cx, cy, r);
    return o;
}

// 对象比圆大一圈（2r + 3 见方），线宽 2 的刻度不被裁
void ui_dial_move(lv_obj_t *o, int32_t cx, int32_t cy, int32_t r)
{
    lv_obj_set_pos(o, cx - r - 1, cy - r - 1);
    lv_obj_set_size(o, 2 * r + 3, 2 * r + 3);
}

void ui_dial_set(lv_obj_t *o, int32_t start, int32_t span)
{
    dial_t *d = lv_obj_get_user_data(o);
    if (!d || (d->start == start && d->span == span)) return;
    d->start = (int16_t)start;
    d->span = (int16_t)span;
    lv_obj_invalidate(o);
}

void ui_dial_style(lv_obj_t *o, lv_color_t on, lv_color_t off, lv_opa_t opa)
{
    dial_t *d = lv_obj_get_user_data(o);
    if (!d) return;
    d->on = on;
    d->off = off;
    d->opa = opa;
    lv_obj_invalidate(o);
}

// ---------- 环形进度 ----------
lv_obj_t *ui_ring(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, int32_t w, lv_color_t color)
{
    if (line()) {   // 刻度环：48 格，刻度长 w、以半径 r 为中线（样张 ui_styles.py 的 ring）
        lv_obj_t *d = ui_dial(parent, cx, cy, r + w / 2, w, 48, 0, 2);
        ui_dial_set(d, 0, 0);
        ui_dial_style(d, color, lv_color_hex(ui_theme()->track), LV_OPA_COVER);
        return d;
    }
    lv_obj_t *a = lv_arc_create(parent);
    lv_obj_remove_style_all(a);
    lv_obj_set_clickable(a, false);
    lv_obj_set_size(a, 2 * r, 2 * r);
    lv_obj_set_pos(a, cx - r, cy - r);
    lv_arc_set_rotation(a, 270);
    lv_arc_set_bg_angles(a, 0, 360);
    lv_arc_set_angles(a, 0, 0);
    if (plain()) {   // 扁平：3 px 细弧，槽 track 色，主色弧白色
        w = LV_MIN(w, 3);
        if (lv_color_eq(color, UI_C_ACCENT)) color = UI_C_T1;
    }
    lv_obj_set_style_arc_width(a, w, LV_PART_MAIN);
    lv_obj_set_style_arc_color(a, plain() ? lv_color_hex(ui_theme()->track) : WHITE, LV_PART_MAIN);
    lv_obj_set_style_arc_opa(a, plain() ? LV_OPA_COVER : 30, LV_PART_MAIN);
    lv_obj_set_style_arc_width(a, w, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(a, color, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(a, LV_OPA_COVER, LV_PART_INDICATOR);
    return a;
}

void ui_ring_set(lv_obj_t *ring, int32_t start, int32_t span)
{
    span = LV_CLAMP(0, span, 360);
    if (lv_obj_check_type(ring, &lv_arc_class)) lv_arc_set_angles(ring, start, start + span);
    else ui_dial_set(ring, start, span);
}

// ---------- 只在内核的画法表 ----------
// 下面这张表只有风格登记表（ui_theme_reg.c，只在内核）引用：恢复固件里它连同表里的函数（扁平 / 线描画法、刻度环与它用的
// 浮点库、A / C 的安全描边与提示条底色带、等宽字库）都被链接器丢掉，恢复固件只多几处判空
const ui_kit_ext_t *g_ui_kit_ext;
extern void ui_border_plain(lv_obj_t *box, bool line);                       // ui_border.c
extern void ui_toast_band(int op, int32_t v, lv_obj_t *parent);              // ui_toast.c
extern void ui_reboot_spin(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r);   // ui_page_reboot.c
extern void ui_identify_dash(lv_obj_t *parent);                              // ui_page_identify.c
extern lv_color_t ui_badge_plain(lv_obj_t *ball, lv_color_t c, bool main);   // ui_pages.c

// C：主色 1 px 细框，圆角 2（配网二维码外圈，样张 qr_tile）
static void accent_frame(lv_obj_t *p, int32_t x, int32_t y, int32_t w, int32_t h)
{
    lv_obj_t *fr = ui_box(p);
    lv_obj_set_pos(fr, x, y);
    lv_obj_set_size(fr, w, h);
    lv_obj_set_style_radius(fr, 2, 0);
    lv_obj_set_style_border_width(fr, 1, 0);
    lv_obj_set_style_border_color(fr, UI_C_ACCENT, 0);
    lv_obj_set_style_border_opa(fr, 200, 0);
}
const ui_kit_ext_t ui_kit_ext = {
    .color = plain_color, .tube = tube_plain, .dial = ui_dial, .mono = ui_font_mono,
    .border = ui_border_plain, .band = ui_toast_band, .ring = ui_ring, .ring_set = ui_ring_set,
    .spin = ui_reboot_spin, .id_rings = ui_identify_dash, .badge = ui_badge_plain, .frame = accent_frame,
};

// ---------- 等宽字体（C 仪器） ----------
static bool mono_on(void) { return line(); }

const lv_font_t *ui_font_c(int size) { return mono_on() ? g_ui_kit_ext->mono(size) : ui_font(size); }

const lv_font_t *ui_font_tf(int size, const char *s)
{
    if (!mono_on() || !s) return ui_font(size);
    size_t n = 0;
    bool alpha = false;
    for (; s[n]; n++) {
        const unsigned char ch = (unsigned char)s[n], lo = ch | 0x20;
        if (ch > 0x7E) return ui_font(size);
        alpha |= lo >= 'a' && lo <= 'z';
    }
    return n && n <= 14 && (size <= UI_FONT_SMALL || !alpha) ? g_ui_kit_ext->mono(size) : ui_font(size);
}

int32_t ui_font_text_w(const lv_font_t *f, const char *s, int32_t letter_space)
{
    lv_point_t p;
    lv_text_get_size(&p, s, f, letter_space, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

void ui_label_font(lv_obj_t *l, const lv_font_t *f, int32_t x, int32_t base)
{
    if (lv_obj_get_style_text_font(l, 0) != f) {
        lv_obj_set_style_text_font(l, f, 0);
        const lv_label_long_mode_t lm = lv_label_get_long_mode(l);
        if (lm == LV_LABEL_LONG_MODE_DOTS || lm == LV_LABEL_LONG_MODE_SCROLL_CIRCULAR) ui_label_lines(l, 1);
        if (lm == LV_LABEL_LONG_MODE_SCROLL_CIRCULAR) ui_marquee_text(l, lv_label_get_text(l));   // 滚动时长按新字宽
    }
    ui_label_base(l, x, base);
}

lv_obj_t *ui_label_tf(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w)
{
    lv_obj_t *l = ui_label_at(p, size, c, txt, x, base, w);
    const lv_font_t *f = ui_font_tf(size, txt);
    if (f != ui_font(size)) ui_label_font(l, f, x, base);
    return l;
}

// 站长 12-02：系统界面的单行字放不下不截断，一律循环滚动（跑马灯，放得下就静止）
lv_obj_t *ui_label_run(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w)
{
    lv_obj_t *l = ui_label_tf(p, size, c, txt, x, base, w);
    ui_label_marquee(l);
    ui_marquee_text(l, txt ? txt : "");
    return l;
}

lv_obj_t *ui_label_run_center(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t base)
{
    lv_obj_t *l = ui_label_run(p, size, c, txt, UI_M, base, UI_W - 2 * UI_M);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    return l;
}

bool ui_run_text(lv_obj_t *l, const char *s)
{
    if (strcmp(lv_label_get_text(l), s) == 0) return false;
    ui_marquee_text(l, s);
    return true;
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
#define UI_ICF_GAMEPAD  UI_IC_GAMEPAD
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
