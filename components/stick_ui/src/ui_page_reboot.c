// 系统页：正在重启。转圈 + 「正在重启」。
// 样张 tools/ui_styles.py 的 reboot()（out/ui/styles/B/07-reboot）；样张是整屏坐标，页内坐标减 UI_BAR_H。
#include "ui_priv.h"
#include "ui_view.h"

#define RB_R 22   // 转圈半径（外沿），环宽 5

static void reboot_build(lv_obj_t *p)
{
    lv_obj_t *sp = lv_spinner_create(p);
    lv_obj_remove_style_all(sp);
    lv_obj_set_clickable(sp, false);
    lv_obj_set_size(sp, 2 * RB_R, 2 * RB_R);
    lv_obj_set_pos(sp, UI_W / 2 - RB_R, UI_PAGE_Y(88) - RB_R);
    lv_obj_set_style_arc_width(sp, 5, LV_PART_MAIN);
    lv_obj_set_style_arc_color(sp, lv_color_white(), LV_PART_MAIN);
    lv_obj_set_style_arc_opa(sp, 24, LV_PART_MAIN);
    // 样张的弧是冰蓝 → 靛紫渐变；转着的弧没法跟着渐变（纹理不随弧转），用主色
    lv_obj_set_style_arc_width(sp, 5, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(sp, UI_C_ACCENT, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(sp, LV_OPA_COVER, LV_PART_INDICATOR);
    ui_label_center(p, UI_FONT_BODY, UI_C_T1, ui_status_text(STATUS_REBOOTING), UI_PAGE_Y(142));
}

const ui_page_t ui_page_reboot = {
    .view = {.name = "page.reboot", .layer = UI_LAYER_TOP, .build = reboot_build},
};
