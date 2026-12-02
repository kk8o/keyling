// 系统页：接收更新。左边渐变进度环 + 百分比，右边标题、写入哪个分区、「请勿断电」琥珀胶囊。
// 画法照 tools/ui_mockup.py --crystal（out/ui/crystal/）；样张是整屏坐标，页内坐标减 UI_BAR_H。
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"
#include "ui_view.h"

#define OTA_CX 74
#define OTA_CY UI_PAGE_Y(98)
#define OTA_R  56
#define OTA_X  148

static lv_obj_t *s_value, *s_unit;     // 百分比数字与「%」
static lv_obj_t *s_arc, *s_arc_hi;     // 进度环与高光环
static lv_obj_t *s_glow;               // 进度环末端的靛紫光晕
static lv_obj_t *s_title, *s_detail;

// 环：0–1000 对应 0–100%，从正上方顺时针
static lv_obj_t *ota_arc(lv_obj_t *p, int32_t r, int32_t w, lv_color_t c, lv_opa_t opa)
{
    lv_obj_t *a = lv_arc_create(p);
    lv_obj_remove_style_all(a);
    lv_obj_set_clickable(a, false);
    lv_obj_set_size(a, 2 * r, 2 * r);
    lv_obj_set_pos(a, OTA_CX - r, OTA_CY - r);
    lv_arc_set_rotation(a, 270);
    lv_arc_set_bg_angles(a, 0, 360);
    lv_arc_set_range(a, 0, 1000);
    lv_arc_set_value(a, 0);
    lv_obj_set_style_arc_width(a, w, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(a, c, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(a, opa, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(a, true, LV_PART_INDICATOR);
    lv_obj_set_style_arc_width(a, w, LV_PART_MAIN);
    lv_obj_set_style_arc_opa(a, LV_OPA_TRANSP, LV_PART_MAIN);
    return a;
}

// 进度环沿弧渐变（样张：起点冰蓝 → 当前末端靛紫，末端总是靛紫）。弧用一张 2R×2R 的 RGB565 图当纹理
// （arc_image_src），图在 PSRAM：每个像素的角度只算一次，进度变了按 角度 / 末端角度 查色重填。
#define GRAD_D      (2 * OTA_R)
#define GRAD_SKIP   0xFFFFu
#define GRAD_STEPS  32
static uint16_t *s_grad_ang;              // 每像素角度（0.1°，12 点起顺时针）；环外 GRAD_SKIP
static uint16_t *s_grad_px;
static lv_image_dsc_t s_grad_dsc;

static bool grad_init(void)
{
    if (s_grad_px) return true;
    s_grad_ang = lv_malloc(GRAD_D * GRAD_D * sizeof(uint16_t));
    s_grad_px = lv_malloc(GRAD_D * GRAD_D * sizeof(uint16_t));
    if (!s_grad_ang || !s_grad_px) {
        lv_free(s_grad_ang);
        lv_free(s_grad_px);
        s_grad_ang = s_grad_px = NULL;
        return false;
    }
    const float r_in = OTA_R - 11, r_out = OTA_R + 1;
    for (int y = 0; y < GRAD_D; y++) {
        for (int x = 0; x < GRAD_D; x++) {
            const float dx = x + 0.5f - OTA_R, dy = y + 0.5f - OTA_R;
            const float d = sqrtf(dx * dx + dy * dy);
            uint16_t a = GRAD_SKIP;
            if (d >= r_in && d <= r_out) {
                float deg = atan2f(dx, -dy) * (180.0f / (float)M_PI);
                if (deg < 0) deg += 360.0f;
                a = (uint16_t)(deg * 10.0f);
            }
            s_grad_ang[y * GRAD_D + x] = a;
        }
    }
    memset(s_grad_px, 0, GRAD_D * GRAD_D * sizeof(uint16_t));
    s_grad_dsc = (lv_image_dsc_t){
        .header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_RGB565, .w = GRAD_D, .h = GRAD_D,
                   .stride = GRAD_D * sizeof(uint16_t)},
        .data_size = GRAD_D * GRAD_D * sizeof(uint16_t),
        .data = (const uint8_t *)s_grad_px,
    };
    return true;
}

// v：0–1000（环的值）。末端圆头会越过末端角一点，起点圆头在 360° 前一点：越过末端 6° 以内算末端色，再远的算起点色
static void grad_fill(int32_t v)
{
    uint16_t lut[GRAD_STEPS + 1];
    for (int i = 0; i <= GRAD_STEPS; i++)
        lut[i] = lv_color_to_u16(ui_mix(UI_C_ACCENT, UI_C_ACCENT2, (uint8_t)(i * 255 / GRAD_STEPS)));
    const int32_t end = LV_MAX(1, v * 36 / 10);   // 0.1°
    for (int i = 0; i < GRAD_D * GRAD_D; i++) {
        const uint16_t a = s_grad_ang[i];
        if (a == GRAD_SKIP) continue;
        int32_t t;
        if (a <= end) t = a * GRAD_STEPS / end;
        else if (a <= end + 60) t = GRAD_STEPS;
        else t = 0;
        s_grad_px[i] = lut[t];
    }
    // RGB565 内存图与屏幕同格式，解码器直接用这块数据不复制：改了像素只要重画环
}

// 末端光晕：圆心在环宽中线上、当前末端角
static void glow_place(int32_t v)
{
    if (!s_glow) return;
    lv_obj_set_hidden(s_glow, v <= 0);
    const int32_t deg = v * 360 / 1000;
    const int32_t rr = OTA_R - 5;
    const int32_t x = OTA_CX + ((rr * lv_trigo_sin((int16_t)deg)) >> LV_TRIGO_SHIFT);
    const int32_t y = OTA_CY - ((rr * lv_trigo_cos((int16_t)deg)) >> LV_TRIGO_SHIFT);
    lv_obj_set_pos(s_glow, x - 7, y - 7);
}

static void ota_exec(void *a, int32_t v)
{
    lv_arc_set_value(a, v);
    lv_arc_set_value(s_arc_hi, v);
    if (s_grad_px) {
        grad_fill(v);
        lv_obj_invalidate(a);
    }
    glow_place(v);
}

static void ota_build(lv_obj_t *p)
{
    // 末端光晕先建，压在环下面（样张：靛紫、模糊 4、透明度 0.8）
    s_glow = ui_box(p);
    lv_obj_set_size(s_glow, 14, 14);
    lv_obj_set_style_radius(s_glow, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_glow, UI_C_ACCENT2, 0);
    lv_obj_set_style_bg_opa(s_glow, 150, 0);
    lv_obj_set_style_shadow_color(s_glow, UI_C_ACCENT2, 0);
    lv_obj_set_style_shadow_width(s_glow, 12, 0);
    lv_obj_set_style_shadow_opa(s_glow, 170, 0);
    lv_obj_set_hidden(s_glow, true);

    s_arc = ota_arc(p, OTA_R, 9, UI_C_ACCENT, LV_OPA_COVER);
    lv_obj_set_style_arc_color(s_arc, UI_C_SURF2, LV_PART_MAIN);
    lv_obj_set_style_arc_opa(s_arc, LV_OPA_COVER, LV_PART_MAIN);
    if (grad_init()) {   // 没内存就退回单色冰蓝
        grad_fill(0);
        lv_obj_set_style_arc_image_src(s_arc, &s_grad_dsc, LV_PART_INDICATOR);
    }
    s_arc_hi = ota_arc(p, OTA_R - 1, 2, lv_color_white(), 110);
    s_value = ui_label(p, ui_font(UI_FONT_TITLE), UI_C_T1, "");
    s_unit = ui_label(p, ui_font(UI_FONT_SMALL), UI_C_T2, "%");

    const int32_t w = UI_W - OTA_X - 4;
    s_title = ui_label_at(p, UI_FONT_TITLE, UI_C_T1, "", OTA_X, UI_PAGE_Y(66), w);
    s_detail = ui_label_at(p, UI_FONT_SMALL, UI_C_T2, "", OTA_X, UI_PAGE_Y(98), w);

    // 琥珀胶囊：闪电 + 请勿断电（本体 1 px 亮边，子对象坐标从亮边内算）
    const char *warn = L(UI_T20("请勿断电"), "Don't unplug");
    const lv_color_t on = ui_on_color(UI_C_AMBER);
    lv_obj_t *chip = ui_crystal(p, OTA_X, UI_PAGE_Y(116), ui_text_w(warn, UI_FONT_SMALL) + 36, 26, 13, UI_C_AMBER,
                                UI_XTL_GLOW);
    lv_obj_t *ic = ui_icon(chip, UI_IC_BOLT, 18, on);
    lv_obj_align(ic, LV_ALIGN_LEFT_MID, 5, 0);
    ui_label_at(chip, UI_FONT_SMALL, on, warn, 27, 19, 0);
}

static void ota_set(int32_t value, const char *detail, uint32_t now)
{
    (void)now;
    if (value > 100) value = 100;
    const int32_t to = value < 0 ? 0 : value * 10;
    lv_anim_delete(s_arc, ota_exec);
    const int32_t from = lv_arc_get_value(s_arc);
    if (from != to) ui_anim_go(s_arc, ota_exec, from, to, UI_ANIM_VALUE, lv_anim_path_ease_out, NULL);

    // 数字 + %，整体居中，基线在环心下 12
    char buf[STATUS_DETAIL_MAX + 8];
    if (value >= 0) snprintf(buf, sizeof(buf), "%ld", (long)value);
    else snprintf(buf, sizeof(buf), "--");
    lv_label_set_text(s_value, buf);
    lv_obj_set_hidden(s_unit, value < 0);
    const int32_t nw = ui_text_w(buf, UI_FONT_TITLE);
    const int32_t x0 = OTA_CX - (nw + (value < 0 ? 0 : ui_text_w("%", UI_FONT_SMALL) + 1)) / 2;
    ui_label_base(s_value, x0, OTA_CY + 12);
    ui_label_base(s_unit, x0 + nw + 1, OTA_CY + 12);

    lv_label_set_text(s_title, value < 0 ? L("准备更新", "Preparing") : L("正在更新", "Updating"));
    // 英文只写分区名（「Writing Rescue firmware」放不下 168 px）
    const char *slot = ui_detail_text(STATUS_OTA_RECEIVING, detail);
    if (slot[0]) snprintf(buf, sizeof(buf), L(UI_T20("写入 %s"), "%s"), slot);
    else buf[0] = 0;
    lv_label_set_text(s_detail, buf);
}

const ui_page_t ui_page_ota = {
    .view = {.name = "page.ota", .layer = UI_LAYER_TOP, .build = ota_build},
    .set = ota_set,
};
