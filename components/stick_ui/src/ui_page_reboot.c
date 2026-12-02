// 系统页：正在重启。转圈 + 「正在重启」。
// 样张 tools/ui_styles.py 的 reboot()（out/ui/styles/{B,A,C}/07-reboot）；样张是整屏坐标，页内坐标减 UI_BAR_H。
// 转圈：B 主色弧、A 白色细弧（3 px，槽 track 色）、C 转动的刻度环（亮 200°）。
#include "ui_priv.h"
#include "ui_view.h"

#define RB_R 22   // 转圈半径（外沿），环宽 5

static void dial_spin(void *d, int32_t deg) { ui_dial_set(d, deg, 200); }

// C：刻度环 1 秒转一圈（刻度长 5，以 r 为中线）。只在内核，经 g_ui_kit_ext->spin 调，恢复固件不链接
void ui_reboot_spin(lv_obj_t *p, int32_t cx, int32_t cy, int32_t r)
{
    lv_obj_t *d = ui_ring(p, cx, cy, r, 5, UI_C_ACCENT);
    lv_anim_t *a = ui_anim_go(d, dial_spin, 0, 359, 1000, lv_anim_path_linear, NULL);
    if (a) lv_anim_set_repeat_count(a, LV_ANIM_REPEAT_INFINITE);
}

static void reboot_build(lv_obj_t *p)
{
    const uint8_t sf = ui_theme()->surface;
    if (sf == UI_SURFACE_LINE && g_ui_kit_ext) {
        g_ui_kit_ext->spin(p, UI_W / 2, UI_PAGE_Y(88), RB_R);
    } else {
        const bool flat = sf == UI_SURFACE_FLAT;
        const int32_t w = flat ? 3 : 5;
        lv_obj_t *sp = lv_spinner_create(p);
        lv_obj_remove_style_all(sp);
        lv_obj_set_clickable(sp, false);
        lv_obj_set_size(sp, 2 * RB_R, 2 * RB_R);
        lv_obj_set_pos(sp, UI_W / 2 - RB_R, UI_PAGE_Y(88) - RB_R);
        lv_obj_set_style_arc_width(sp, w, LV_PART_MAIN);
        lv_obj_set_style_arc_color(sp, flat ? lv_color_hex(ui_theme()->track) : lv_color_white(), LV_PART_MAIN);
        lv_obj_set_style_arc_opa(sp, flat ? LV_OPA_COVER : 24, LV_PART_MAIN);
        // 样张的弧是冰蓝 → 靛紫渐变；转着的弧没法跟着渐变（纹理不随弧转），用主色（A 白色）
        lv_obj_set_style_arc_width(sp, w, LV_PART_INDICATOR);
        lv_obj_set_style_arc_color(sp, flat ? UI_C_T1 : UI_C_ACCENT, LV_PART_INDICATOR);
        lv_obj_set_style_arc_opa(sp, LV_OPA_COVER, LV_PART_INDICATOR);
    }
    ui_label_run_center(p, UI_FONT_BODY, UI_C_T1, ui_status_text(STATUS_REBOOTING), UI_PAGE_Y(142));
}

const ui_page_t ui_page_reboot = {
    .view = {.name = "page.reboot", .layer = UI_LAYER_TOP, .build = reboot_build},
};
