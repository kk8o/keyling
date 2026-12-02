// 系统页：正在重启。转圈 + 「正在重启」。
// 画法照 tools/ui_mockup.py --crystal（out/ui/crystal/）；样张是整屏坐标，页内坐标减 UI_BAR_H。
#include "ui_priv.h"
#include "ui_view.h"

static void reboot_build(lv_obj_t *p)
{
    lv_obj_t *sp = lv_spinner_create(p);
    lv_obj_remove_style_all(sp);
    lv_obj_set_clickable(sp, false);
    lv_obj_set_size(sp, 48, 48);
    lv_obj_set_pos(sp, UI_W / 2 - 24, UI_PAGE_Y(82) - 24);
    lv_obj_set_style_arc_width(sp, 4, LV_PART_MAIN);
    lv_obj_set_style_arc_color(sp, UI_C_SURF2, LV_PART_MAIN);
    lv_obj_set_style_arc_opa(sp, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_arc_width(sp, 4, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(sp, UI_C_ACCENT, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(sp, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(sp, true, LV_PART_INDICATOR);
    ui_label_center(p, UI_FONT_BODY, UI_C_T1, ui_status_text(STATUS_REBOOTING), UI_PAGE_Y(140));
}

const ui_page_t ui_page_reboot = {
    .view = {.name = "page.reboot", .layer = UI_LAYER_TOP, .build = reboot_build},
};
