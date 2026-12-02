// 系统页：找设备。三个冰蓝光圈向外扩散 + 「找设备」、设备编号、「设备正在闪灯」。
// 样张 tools/ui_styles.py 的 identify()（out/ui/styles/B/06-identify）；样张是整屏坐标，页内坐标减 UI_BAR_H。
#include "ui_priv.h"
#include "ui_view.h"

#define ID_CY   UI_PAGE_Y(98)
#define ID_T    1600    // 扩散一圈的周期（ms）
#define ID_R0   30      // 光圈半径：30 → 100
#define ID_DR   70
#define ID_OPA  80      // 光圈透明度：80 → 0（线性；样张的静止三圈 48 / 62 / 76 对应约 60 / 45 / 30）

static lv_obj_t *s_rings[3];

// t 0–ID_T：三个环错开 1/3 周期，淡淡地往外扩，不压字
static void rings_exec(void *var, int32_t t)
{
    (void)var;
    for (int i = 0; i < 3; i++) {
        const int32_t ph = (t + i * ID_T / 3) % ID_T;
        const int32_t r = ID_R0 + ph * ID_DR / ID_T;
        lv_obj_set_pos(s_rings[i], UI_W / 2 - r, ID_CY - r);
        lv_obj_set_size(s_rings[i], 2 * r, 2 * r);
        lv_obj_set_style_border_opa(s_rings[i], (lv_opa_t)(ID_OPA * (ID_T - ph) / ID_T), 0);
    }
}

static void identify_build(lv_obj_t *p)
{
    for (int i = 0; i < 3; i++) {
        lv_obj_t *o = s_rings[i] = ui_box(p);
        lv_obj_set_style_radius(o, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_border_width(o, 2, 0);
        lv_obj_set_style_border_color(o, UI_C_ACCENT, 0);
    }
    rings_exec(NULL, 0);
    lv_anim_t *a = ui_anim_go(s_rings[0], rings_exec, 0, ID_T - 1, ID_T, lv_anim_path_ease_out, NULL);
    if (a) {
        lv_anim_set_path_cb(a, lv_anim_path_linear);
        lv_anim_set_repeat_count(a, LV_ANIM_REPEAT_INFINITE);
    }

    // 样张里字下有一块模糊垫底；设备上没有模糊只剩硬边，光环又每帧重画，不做垫底
    ui_label_center(p, UI_FONT_SMALL, UI_C_T2, ui_status_text(STATUS_IDENTIFY), UI_PAGE_Y(74));
    ui_label_center(p, UI_FONT_TITLE, UI_C_T1, ui_name(), UI_PAGE_Y(112));
    ui_label_center(p, UI_FONT_SMALL, UI_C_T3, L(UI_T20("设备正在闪灯"), "LED is flashing"), UI_PAGE_Y(148));
}

const ui_page_t ui_page_identify = {
    .view = {.name = "page.identify", .layer = UI_LAYER_TOP, .build = identify_build},
};
