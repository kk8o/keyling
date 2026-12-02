// 系统页：找设备。三个光圈向外扩散 + 「找设备」、设备编号、「设备正在闪灯」。
// 样张 tools/ui_styles.py 的 identify()（out/ui/styles/{B,A,C}/06-identify）；样张是整屏坐标，页内坐标减 UI_BAR_H。
// 光圈：B 冰蓝实线、A 白色淡实线（透明度减半）、C 主色虚线圈（ui_dial 的切向短划）；C 的设备编号与短英文等宽。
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
    const bool flat = ui_theme()->surface == UI_SURFACE_FLAT;
    for (int i = 0; i < 3; i++) {
        const int32_t ph = (t + i * ID_T / 3) % ID_T;
        const int32_t r = ID_R0 + ph * ID_DR / ID_T;
        const lv_opa_t opa = (lv_opa_t)(ID_OPA * (ID_T - ph) / ID_T);
        lv_obj_set_pos(s_rings[i], UI_W / 2 - r, ID_CY - r);
        lv_obj_set_size(s_rings[i], 2 * r, 2 * r);
        lv_obj_set_style_border_opa(s_rings[i], flat ? opa / 2 : opa, 0);
    }
}

// C：虚线圈（ui_dial 的切向短划），样张虚线比实线浓一档（a + 20）
static void dash_exec(void *var, int32_t t)
{
    (void)var;
    for (int i = 0; i < 3; i++) {
        const int32_t ph = (t + i * ID_T / 3) % ID_T;
        ui_dial_move(s_rings[i], UI_W / 2, ID_CY, ID_R0 + ph * ID_DR / ID_T);
        ui_dial_style(s_rings[i], UI_C_ACCENT, UI_C_ACCENT, (lv_opa_t)(ID_OPA * (ID_T - ph) / ID_T * 5 / 4));
    }
}

static void rings_go(lv_anim_exec_xcb_t exec)
{
    exec(NULL, 0);
    lv_anim_t *a = ui_anim_go(s_rings[0], exec, 0, ID_T - 1, ID_T, lv_anim_path_linear, NULL);
    if (a) lv_anim_set_repeat_count(a, LV_ANIM_REPEAT_INFINITE);
}

// 36 段、每段 5°（样张：每 10° 画 5°）。只在内核，经 g_ui_kit_ext->id_rings 调，恢复固件不链接
void ui_identify_dash(lv_obj_t *p)
{
    for (int i = 0; i < 3; i++) s_rings[i] = ui_dial(p, UI_W / 2, ID_CY, ID_R0, 0, 36, 5, 2);
    rings_go(dash_exec);
}

static lv_obj_t *center_run(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t base)
{
    lv_obj_t *l = ui_label_run(p, size, c, txt, UI_M, base, UI_W - 2 * UI_M);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    return l;
}

static void identify_build(lv_obj_t *p)
{
    const uint8_t sf = ui_theme()->surface;
    if (sf == UI_SURFACE_LINE && g_ui_kit_ext) {   // 线描只在内核（画法表在 g_ui_kit_ext）
        g_ui_kit_ext->id_rings(p);
    } else {
        for (int i = 0; i < 3; i++) {
            lv_obj_t *o = s_rings[i] = ui_box(p);
            lv_obj_set_style_radius(o, LV_RADIUS_CIRCLE, 0);
            lv_obj_set_style_border_width(o, 2, 0);
            lv_obj_set_style_border_color(o, sf == UI_SURFACE_FLAT ? UI_C_T1 : UI_C_ACCENT, 0);
        }
        rings_go(rings_exec);
    }

    // 样张里字下有一块模糊垫底；设备上没有模糊只剩硬边，光环又每帧重画，不做垫底
    center_run(p, UI_FONT_SMALL, UI_C_T2, ui_status_text(STATUS_IDENTIFY), UI_PAGE_Y(74));
    lv_obj_t *n = ui_label_run_center(p, UI_FONT_TITLE, UI_C_T1, ui_name(), UI_PAGE_Y(112));
    ui_label_font(n, ui_font_c(UI_FONT_TITLE), UI_M, UI_PAGE_Y(112));
    center_run(p, UI_FONT_SMALL, UI_C_T3, L(UI_T20("设备正在闪灯"), "LED is flashing"), UI_PAGE_Y(148));
}

static void identify_gone(void) { s_rings[0] = s_rings[1] = s_rings[2] = NULL; }

const ui_page_t ui_page_identify = {
    .view = {.name = "page.identify", .layer = UI_LAYER_TOP, .build = identify_build, .destroy = identify_gone},
};
