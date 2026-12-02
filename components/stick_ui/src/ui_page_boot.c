// 系统页：开机提示（整屏，盖住状态栏）。键帽标志 + 字标，底行提示与渐变倒计时条，版本号在右上。
// 样张 tools/ui_styles.py 的 boot()（out/ui/styles/{B,A,C}/03-boot），标志与动效照 tools/ui_brand.py 的 mark()、boot()；
// 整屏坐标。三种风格同一版式：B 渐变键帽；A 白键帽深字、白色细线进度；C 薄荷绿线描键帽、字标「键灵 KEYLING」、格子进度。
// 只在内核：恢复固件不显示开机提示，ui_pages.c 里对本页是弱引用，内核经 ui_pair_page_enable 的强引用才把它
// （连同 ui_icons.c 里的 K、星芒小图）链接进来，恢复固件里整个丢掉。
#include <stdio.h>
#include "esp_app_desc.h"
#include "ui_priv.h"
#include "ui_view.h"

// 键帽（56 × 56，48 格设计网格 u = 56/48）：侧裙整块、顶面内缩，K 与星芒是 gen_icons.py 出的 A8 小图
#define MARK_S   56
#define MARK_CX  160
#define MARK_CY  58
#define FACE_X   5      // 顶面 (4u, 3u)–(44u, 40u)
#define FACE_Y   4
#define FACE_W   46
#define FACE_H   43
#define K_X      14     // 与 gen_icons.py 的 K_BOX、STAR_BOX 同值
#define K_Y      10
#define STAR_X   32
#define STAR_Y   4
#define STAR_PIV 7      // 星芒中心在小图里的位置（旋转、缩放绕它）
#define PRESS_DY 3      // 按下：顶面下沉 2.2u
#define GLOW_OPA 60     // 键帽下面的靛紫柔光
#define A_SKIRT  0x3A3A3C   // A：键帽侧裙（ui_brand.py 的 mark('A')）

static lv_obj_t *s_mark, *s_glow, *s_face, *s_k, *s_star;
static lv_obj_t *s_bar;     // 倒计时条
static int32_t s_total;     // 倒计时总秒数（第一次看到的）

// ---------- 入场动效（ui_brand.py 的 boot()）：0–350 ms 键帽淡入放大，350–550 按下回弹，450–800 星芒弹出旋转，
// 600 起字标上移淡入，900 起底行淡入 ----------
static void mark_in(void *o, int32_t v)   // v 0–256
{
    lv_obj_set_style_opa(o, (lv_opa_t)LV_MIN(v, 255), 0);
    lv_obj_set_style_transform_scale(o, 226 + v * 30 / 256, 0);   // 88% → 100%
    lv_obj_set_style_shadow_opa(s_glow, (lv_opa_t)(GLOW_OPA * v / 256), 0);
}

static void mark_in_done(lv_anim_t *a)   // 去掉局部变换，之后不再走图层
{
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_OPA, 0);
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_TRANSFORM_SCALE_X, 0);
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_TRANSFORM_SCALE_Y, 0);
}

static void press_exec(void *o, int32_t deg)   // deg 0–180：顶面、K、星芒一起沉下去再弹回
{
    (void)o;
    const int32_t dy = (PRESS_DY * lv_trigo_sin((int16_t)deg) + (LV_TRIGO_SIN_MAX / 2)) >> LV_TRIGO_SHIFT;
    lv_obj_set_style_translate_y(s_face, dy, 0);
    lv_obj_set_style_translate_y(s_k, dy, 0);
    lv_obj_set_style_translate_y(s_star, dy, 0);
}

// v 0–1000：大小先冲到 1.25 倍再落回 1 倍，转角 45° → 0（缓出）
static void star_exec(void *o, int32_t v)
{
    lv_obj_set_hidden(o, v <= 0);
    const int32_t scale = v < 750 ? 320 * lv_trigo_sin((int16_t)(v * 108 / 1000)) >> LV_TRIGO_SHIFT
                                  : 256 + 64 * (1000 - v) / 250;
    const int32_t q = (1000 - v) / 10;   // 0–100
    lv_obj_set_style_transform_scale(o, LV_MAX(1, scale), 0);
    lv_obj_set_style_transform_rotation(o, 450 * q * q * q / 1000000, 0);
}

static void star_done(lv_anim_t *a)
{
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_TRANSFORM_SCALE_X, 0);
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_TRANSFORM_SCALE_Y, 0);
    lv_obj_remove_local_style_prop(a->var, LV_STYLE_TRANSFORM_ROTATION, 0);
}

static lv_obj_t *mark_img(lv_obj_t *p, const lv_image_dsc_t *src, int32_t x, int32_t y)
{
    lv_obj_t *m = lv_image_create(p);
    lv_obj_remove_style_all(m);
    lv_image_set_src(m, src);
    lv_obj_set_pos(m, x, y);
    lv_obj_set_style_image_recolor(m, lv_color_white(), 0);
    lv_obj_set_style_image_recolor_opa(m, LV_OPA_COVER, 0);
    return m;
}

// A：侧裙深灰、顶面白（主文字色）、K 与星芒深色（INK）；C：外框 2 px、顶面 1 px 淡框（线描），K（细笔）与星芒主色
static void style_mark(lv_obj_t *m, lv_obj_t *f, bool line)
{
    lv_obj_set_style_bg_grad_dir(m, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_style_bg_grad_dir(f, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_hidden(lv_obj_get_child(f, 0), true);   // 没有上沿亮边
    if (!line) {
        lv_obj_set_style_bg_color(m, lv_color_hex(A_SKIRT), 0);
        lv_obj_set_style_bg_color(f, UI_C_T1, 0);
        return;
    }
    lv_obj_set_style_bg_opa(m, LV_OPA_TRANSP, 0);
    lv_obj_set_style_bg_opa(f, LV_OPA_TRANSP, 0);
    lv_obj_t *rim = ui_box(m);   // 外框：样张 (1u, 1u)–(47u, 47u)，宽 2u
    lv_obj_set_pos(rim, 1, 1);
    lv_obj_set_size(rim, MARK_S - 2, MARK_S - 2);
    lv_obj_set_style_radius(rim, 14, 0);
    lv_obj_set_style_border_width(rim, 2, 0);
    lv_obj_set_style_border_color(rim, UI_C_ACCENT, 0);
    lv_obj_move_to_index(rim, 0);
    lv_obj_set_style_border_width(f, 1, 0);   // 顶面：宽 1.3u、110/255 的淡框
    lv_obj_set_style_border_color(f, UI_C_ACCENT, 0);
    lv_obj_set_style_border_opa(f, 140, 0);
}

// 标志：渐变键帽（侧裙深、顶面亮，冰蓝 → 靛紫）+ 顶面上沿一道细亮边 + 白色 K 与星芒，底下一团靛紫柔光（B）；A、C 见 style_mark
static void build_mark(lv_obj_t *p)
{
    const lv_color_t c0 = UI_C_ACCENT, c1 = UI_C_ACCENT2;
    const uint8_t sf = ui_theme()->surface;
    const bool plain = sf >= UI_SURFACE_FLAT, line = sf == UI_SURFACE_LINE;
    s_glow = ui_box(p);   // 柔光：样张是半径 34、模糊 16 的圆，这里用圆的投影近似（A、C 没有）
    lv_obj_set_hidden(s_glow, plain);
    lv_obj_set_size(s_glow, 40, 40);
    lv_obj_set_pos(s_glow, MARK_CX - 20, MARK_CY + 18 - 20);
    lv_obj_set_style_radius(s_glow, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_shadow_color(s_glow, c1, 0);
    lv_obj_set_style_shadow_width(s_glow, 36, 0);
    lv_obj_set_style_shadow_opa(s_glow, GLOW_OPA, 0);

    lv_obj_t *m = s_mark = ui_box(p);
    lv_obj_set_size(m, MARK_S, MARK_S);
    lv_obj_set_pos(m, MARK_CX - MARK_S / 2, MARK_CY - MARK_S / 2);
    lv_obj_set_overflow_visible(m, true);   // 星芒弹出时比键帽大
    lv_obj_set_style_radius(m, 15, 0);      // 侧裙：主色压暗一半
    lv_obj_set_style_bg_color(m, ui_mix(c0, lv_color_hex(0x173A8C), 128), 0);
    lv_obj_set_style_bg_grad_color(m, ui_mix(c1, lv_color_hex(0x2B1F7A), 128), 0);
    lv_obj_set_style_bg_grad_dir(m, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(m, LV_OPA_COVER, 0);
    lv_obj_set_style_transform_pivot_x(m, MARK_S / 2, 0);
    lv_obj_set_style_transform_pivot_y(m, MARK_S / 2, 0);

    lv_obj_t *f = s_face = ui_box(m);   // 顶面（样张是左上 → 右下的斜渐变，设备上用竖向渐变近似）
    lv_obj_set_pos(f, FACE_X, FACE_Y);
    lv_obj_set_size(f, FACE_W, FACE_H);
    lv_obj_set_style_radius(f, 12, 0);
    lv_obj_set_style_bg_color(f, ui_mix(c0, lv_color_white(), 15), 0);
    lv_obj_set_style_bg_grad_color(f, c1, 0);
    lv_obj_set_style_bg_grad_dir(f, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(f, LV_OPA_COVER, 0);
    lv_obj_t *hl = ui_box(f);           // 上沿细亮边（只在直边上）
    lv_obj_set_pos(hl, 8, 1);
    lv_obj_set_size(hl, FACE_W - 16, 1);
    lv_obj_set_style_bg_color(hl, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(hl, 110, 0);

    s_k = mark_img(m, line ? &ui_logo_k_thin : &ui_logo_k, K_X, K_Y);
    s_star = mark_img(m, &ui_logo_star, STAR_X, STAR_Y);
    lv_obj_set_style_transform_pivot_x(s_star, STAR_PIV, 0);
    lv_obj_set_style_transform_pivot_y(s_star, STAR_PIV, 0);
    if (!plain) return;
    style_mark(m, f, line);
    const lv_color_t ink = line ? UI_C_ACCENT : UI_C_INK;
    lv_obj_set_style_image_recolor(s_k, ink, 0);
    lv_obj_set_style_image_recolor(s_star, ink, 0);
}

// C 的字标：中文「键灵」24 + 「KEYLING」等宽 24 主色、字距 3；英文只有「KEYLING」（ui_styles.py 的 boot）
static void word_c(lv_obj_t *word)
{
    const lv_font_t *mf = ui_font_c(UI_FONT_BODY);
    const bool en = ui_lang() == UI_LANG_EN;
    const int32_t w1 = en ? -12 : ui_text_w("键灵", UI_FONT_BODY), w2 = ui_font_text_w(mf, "KEYLING", 3);
    const int32_t x0 = UI_W / 2 - (w1 + 12 + w2) / 2;
    if (!en) ui_label_at(word, UI_FONT_BODY, UI_C_T1, "键灵", x0, 116 - 76, 0);
    lv_obj_t *k = ui_label(word, mf, UI_C_ACCENT, "KEYLING");
    lv_obj_set_style_text_letter_space(k, 3, 0);
    ui_label_base(k, x0 + w1 + 12, 116 - 76);
}

static void boot_build(lv_obj_t *p)
{
    build_mark(p);

    // 字标：中文「键灵」32 + 「Keyling」24（次要色），英文只有「Keyling」32；基线 116，整组居中
    lv_obj_t *word = ui_box(p);
    lv_obj_set_pos(word, 0, 76);
    lv_obj_set_size(word, UI_W, 56);
    const bool line = ui_theme()->surface == UI_SURFACE_LINE;
    if (line) {
        word_c(word);
    } else if (ui_lang() == UI_LANG_EN) {
        ui_label_run_center(word, UI_FONT_TITLE, UI_C_T1, "Keyling", 116 - 76);
    } else {
        const int32_t w1 = ui_text_w("键灵", UI_FONT_TITLE), w2 = ui_text_w("Keyling", UI_FONT_BODY);
        const int32_t x0 = UI_W / 2 - (w1 + 10 + w2) / 2;
        ui_label_at(word, UI_FONT_TITLE, UI_C_T1, "键灵", x0, 116 - 76, 0);
        ui_label_at(word, UI_FONT_BODY, UI_C_T2, "Keyling", x0 + w1 + 10, 116 - 76, 0);
    }

    // 版本号在右上（开机页整屏，没有状态栏）；底行只放提示，英文长句也放得下。C：「v0.1.0」「[BOOT] 进入恢复」，短英文等宽
    char ver[48];
    const char *ver_s = esp_app_get_description()->version;
    if (line) snprintf(ver, sizeof(ver), "v%s", ver_s);
    else snprintf(ver, sizeof(ver), "%s %s", L(UI_T20("内核"), "Kernel"), ver_s);
    lv_obj_t *v = ui_label_run(p, UI_FONT_SMALL, UI_C_T3, ver, 306 - 200, 20, 200);
    lv_obj_set_style_text_align(v, LV_TEXT_ALIGN_RIGHT, 0);
    const char *hs = line ? L(UI_T20("[BOOT] 进入恢复"), "[BOOT] rescue") : ui_status_text(STATUS_BOOT_HINT);
    lv_obj_t *hint = ui_label_run(p, UI_FONT_SMALL, UI_C_T2, hs, UI_M, 150, UI_W - 2 * UI_M);
    lv_obj_set_style_text_align(hint, LV_TEXT_ALIGN_CENTER, 0);
    s_bar = ui_tube(p, 16, 160, UI_W - 32, 4, UI_C_ACCENT);
    if (ui_pages_quiet()) return;   // 换语言重建：倒计时接着走，不再放入场
    s_total = 0;

    mark_in(s_mark, 0);
    ui_anim_go(s_mark, mark_in, 0, 256, 350, lv_anim_path_ease_out, mark_in_done);
    lv_anim_t *a = ui_anim_go(s_face, press_exec, 0, 180, 200, lv_anim_path_linear, NULL);
    if (a) lv_anim_set_delay(a, 350);
    star_exec(s_star, 0);
    a = ui_anim_go(s_star, star_exec, 0, 1000, 350, lv_anim_path_linear, star_done);
    if (a) lv_anim_set_delay(a, 450);
    ui_anim_enter(word, 6, 600);
    ui_anim_enter(hint, 0, 900);
    ui_anim_enter(s_bar, 0, 900);
    ui_anim_enter(v, 0, 900);
}

static void boot_set(int32_t value, const char *detail, uint32_t now)
{
    (void)detail;
    (void)now;
    if (value > s_total) s_total = value;
    ui_tube_set(s_bar, value < 0 || s_total <= 0 ? -1 : value * 100 / s_total, true);
}

static void boot_gone(void) { s_mark = s_glow = s_face = s_k = s_star = s_bar = NULL; }

const ui_page_t ui_page_boot = {
    .view = {.name = "page.boot", .layer = UI_LAYER_TOP, .build = boot_build, .destroy = boot_gone},
    .set = boot_set,
};
