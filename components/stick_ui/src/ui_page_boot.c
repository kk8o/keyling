// 系统页：开机提示（整屏，盖住状态栏）。标志 + 字标、提示、倒计时进度管、版本。
// 画法照 tools/ui_mockup.py --crystal（out/ui/crystal/）；整屏坐标。
#include <stdio.h>
#include "esp_app_desc.h"
#include "ui_priv.h"
#include "ui_view.h"

#define LOGO_S   42
#define LOGO_GAP 9
#define LOGO_CY  62
static int32_t s_logo_cx;   // 标志 42 + 间隔 9 + 字标（「键灵」64 / 「Keyling」约 114），整组居中
static lv_obj_t *s_bar;     // 倒计时进度管
static int32_t s_total;     // 倒计时总秒数（第一次看到的）

static void scale_exec(void *o, int32_t v) { lv_obj_set_style_transform_scale(o, v, 0); }
static void text_opa_exec(void *o, int32_t v) { lv_obj_set_style_text_opa(o, (lv_opa_t)v, 0); }

// 标志：渐变键帽 + 上半截高光 + 白亮边 + 字形（K 与一颗四角星），底下靛紫柔光
static lv_obj_t *build_logo(lv_obj_t *p)
{
    lv_obj_t *k = ui_box(p);
    lv_obj_set_size(k, LOGO_S, LOGO_S);
    lv_obj_set_pos(k, s_logo_cx - LOGO_S / 2, LOGO_CY - LOGO_S / 2);
    lv_obj_set_style_radius(k, 12, 0);
    lv_obj_set_style_bg_color(k, UI_C_ACCENT, 0);
    lv_obj_set_style_bg_grad_color(k, UI_C_ACCENT2, 0);
    lv_obj_set_style_bg_grad_dir(k, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(k, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(k, 1, 0);
    lv_obj_set_style_border_color(k, lv_color_white(), 0);
    lv_obj_set_style_border_opa(k, 120, 0);
    lv_obj_set_style_shadow_color(k, UI_C_ACCENT2, 0);
    lv_obj_set_style_shadow_opa(k, 120, 0);
    lv_obj_set_style_shadow_width(k, 14, 0);
    lv_obj_set_style_shadow_spread(k, -2, 0);
    lv_obj_set_style_shadow_offset_y(k, 5, 0);
    lv_obj_set_style_transform_pivot_x(k, lv_pct(50), 0);
    lv_obj_set_style_transform_pivot_y(k, lv_pct(50), 0);

    lv_obj_t *g = ui_box(k);   // 高光：白，170 → 30
    lv_obj_set_size(g, LOGO_S - 4, LOGO_S * 46 / 100);
    lv_obj_align(g, LV_ALIGN_TOP_MID, 0, 1);
    lv_obj_set_style_radius(g, 10, 0);
    lv_obj_set_style_bg_color(g, lv_color_white(), 0);
    lv_obj_set_style_bg_grad_color(g, lv_color_white(), 0);
    lv_obj_set_style_bg_grad_dir(g, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(g, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_main_opa(g, 170, 0);
    lv_obj_set_style_bg_grad_opa(g, 30, 0);

    lv_obj_t *m = lv_image_create(k);   // 字形：K + 四角星（A8，与键帽同尺寸，上白色）
    lv_image_set_src(m, &ui_logo_mark);
    lv_obj_center(m);
    lv_obj_set_style_image_recolor(m, lv_color_white(), 0);
    lv_obj_set_style_image_recolor_opa(m, LV_OPA_COVER, 0);
    lv_obj_set_style_image_opa(m, 235, 0);
    return k;
}

static void boot_build(lv_obj_t *p)
{
    const char *mark = L("键灵", "Keyling");
    s_logo_cx = UI_W / 2 - (LOGO_S + LOGO_GAP + ui_text_w(mark, UI_FONT_TITLE)) / 2 + LOGO_S / 2;
    lv_obj_t *logo = build_logo(p);
    lv_obj_t *word = ui_label_at(p, UI_FONT_TITLE, UI_C_T1, mark, s_logo_cx + LOGO_S / 2 + LOGO_GAP, 74, 0);
    ui_label_center(p, UI_FONT_SMALL, UI_C_T2, ui_status_text(STATUS_BOOT_HINT), 118);
    s_bar = ui_tube(p, (UI_W - 150) / 2, 128, 150, 8, UI_C_ACCENT);
    char ver[48];
    snprintf(ver, sizeof(ver), "%s %s", ui_mode() == UI_MODE_RESCUE ? L("恢复固件", "Rescue") : L("内核", "Kernel"),
             esp_app_get_description()->version);
    ui_label_center(p, UI_FONT_SMALL, UI_C_T3, ver, 162);
    if (ui_pages_quiet()) return;   // 换语言重建：倒计时接着走，不再放入场
    s_total = 0;

    // 入场：标志 85% → 100%，字标淡入
    lv_obj_set_style_transform_scale(logo, 218, 0);
    ui_anim_go(logo, scale_exec, 218, 256, 300, lv_anim_path_ease_out, NULL);
    lv_obj_set_style_text_opa(word, LV_OPA_TRANSP, 0);
    ui_anim_go(word, text_opa_exec, 0, 255, 300, lv_anim_path_ease_out, NULL);
}

static void boot_set(int32_t value, const char *detail, uint32_t now)
{
    (void)detail;
    (void)now;
    if (value > s_total) s_total = value;
    ui_tube_set(s_bar, value < 0 || s_total <= 0 ? -1 : value * 100 / s_total, true);
}

const ui_page_t ui_page_boot = {
    .view = {.name = "page.boot", .layer = UI_LAYER_TOP, .build = boot_build},
    .set = boot_set,
};
