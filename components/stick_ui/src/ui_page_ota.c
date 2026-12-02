// 系统页：接收更新。左边进度环 + 百分比，右边标题、写入哪个分区、「请勿断电」琥珀胶囊。
// 样张 tools/ui_styles.py 的 ota()（out/ui/styles/{B,A,C}/05-ota）；样张是整屏坐标，页内坐标减 UI_BAR_H。
// 环：B 沿弧渐变（下面的纹理）；A 白色细弧、C 刻度环（ui_kit 的 ui_ring）。C 的百分比与短英文用等宽字体。
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"
#include "ui_view.h"

#define OTA_CX 74
#define OTA_CY UI_PAGE_Y(98)
#define OTA_R  46
#define OTA_W  8       // 环宽（向内）
#define OTA_X  140

static lv_obj_t *s_value, *s_unit;     // 百分比数字与「%」
static lv_obj_t *s_arc;                // B：lv_arc（渐变纹理）；A、C：ui_ring
static int32_t s_v;                    // 环现在的值（0–1000）
static lv_obj_t *s_title, *s_detail;

// 环沿弧渐变（样张：起点冰蓝 → 当前末端靛紫，末端总是靛紫）。弧用一张 2R×2R 的 RGB565 图当纹理
// （arc_image_src），图在 PSRAM（lv_malloc）：每个像素的角度只算一次，进度变了按 角度 / 末端角度 查色重填。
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
    const float r_in = OTA_R - OTA_W - 1, r_out = OTA_R + 1;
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

// v：0–1000（环的值）。只填末端以内的像素（环的端头是平的，末端以外不画）
static void grad_fill(int32_t v)
{
    uint16_t lut[GRAD_STEPS + 1];
    for (int i = 0; i <= GRAD_STEPS; i++)
        lut[i] = lv_color_to_u16(ui_mix(UI_C_ACCENT, UI_C_ACCENT2, (uint8_t)(i * 255 / GRAD_STEPS)));
    const int32_t end = LV_MAX(1, v * 36 / 10);   // 0.1°
    for (int i = 0; i < GRAD_D * GRAD_D; i++) {
        const uint16_t a = s_grad_ang[i];
        if (a != GRAD_SKIP && a <= end) s_grad_px[i] = lut[a * GRAD_STEPS / end];
    }
    // RGB565 内存图与屏幕同格式，解码器直接用这块数据不复制：改了像素只要重画环
}

static bool plain(void) { return g_ui_kit_ext && ui_theme()->surface >= UI_SURFACE_FLAT; }

static void ota_exec(void *a, int32_t v)
{
    s_v = v;
    if (plain()) {
        g_ui_kit_ext->ring_set(a, 0, v * 360 / 1000);
        return;
    }
    lv_arc_set_value(a, v);
    if (s_grad_px) {
        grad_fill(v);
        lv_obj_invalidate(a);
    }
}

// B：渐变环，0–1000 对应 0–100%，从正上方顺时针；底环白色淡圈
static void ota_arc(lv_obj_t *p)
{
    lv_obj_t *a = s_arc = lv_arc_create(p);
    lv_obj_remove_style_all(a);
    lv_obj_set_clickable(a, false);
    lv_obj_set_size(a, 2 * OTA_R, 2 * OTA_R);
    lv_obj_set_pos(a, OTA_CX - OTA_R, OTA_CY - OTA_R);
    lv_arc_set_rotation(a, 270);
    lv_arc_set_bg_angles(a, 0, 360);
    lv_arc_set_range(a, 0, 1000);
    lv_arc_set_value(a, 0);
    lv_obj_set_style_arc_width(a, OTA_W, LV_PART_MAIN);
    lv_obj_set_style_arc_color(a, lv_color_white(), LV_PART_MAIN);
    lv_obj_set_style_arc_opa(a, 30, LV_PART_MAIN);
    lv_obj_set_style_arc_width(a, OTA_W, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(a, UI_C_ACCENT, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(a, LV_OPA_COVER, LV_PART_INDICATOR);
    if (grad_init()) {   // 没内存就退回单色冰蓝
        grad_fill(0);
        lv_obj_set_style_arc_image_src(a, &s_grad_dsc, LV_PART_INDICATOR);
    }
}

static void ota_build(lv_obj_t *p)
{
    s_v = 0;
    if (plain()) s_arc = g_ui_kit_ext->ring(p, OTA_CX, OTA_CY, OTA_R, OTA_W, UI_C_ACCENT);   // A 白色细弧、C 刻度环
    else ota_arc(p);
    s_value = ui_label(p, ui_font_c(UI_FONT_TITLE), UI_C_T1, "");
    s_unit = ui_label(p, ui_font_c(UI_FONT_SMALL), UI_C_T2, "%");

    const int32_t w = UI_W - OTA_X - 4;
    s_title = ui_label_run(p, UI_FONT_TITLE, UI_C_T1, "", OTA_X, UI_PAGE_Y(70), w);
    s_detail = ui_label_run(p, UI_FONT_SMALL, UI_C_T2, "", OTA_X, UI_PAGE_Y(98), w);
    // 样张第三行是已收 / 总字节数（1.12 / 1.80 MB）：状态只带百分比与分区，没有字节数，这一行空着

    // 琥珀胶囊：闪电 + 请勿断电（安全色，不随主题改）。本体 1 px 亮边，子对象坐标从亮边内算
    const char *warn = L(UI_T20("请勿断电"), "Don't unplug");
    const lv_color_t on = ui_on_color(UI_C_AMBER);
    lv_obj_t *chip = ui_crystal(p, OTA_X, UI_PAGE_Y(134), ui_text_w(warn, UI_FONT_SMALL) + 40, 28, 14, UI_C_AMBER, 0);
    lv_obj_t *ic = ui_icon(chip, UI_IC_BOLT, 18, on);
    lv_obj_set_pos(ic, 15 - 9 - 1, 14 - 9 - 1);
    ui_label_at(chip, UI_FONT_SMALL, on, warn, 28 - 1, 21 - 1, 0);
}

static void ota_set(int32_t value, const char *detail, uint32_t now)
{
    (void)now;
    if (value > 100) value = 100;
    const int32_t to = value < 0 ? 0 : value * 10;
    lv_anim_delete(s_arc, ota_exec);
    const int32_t from = s_v;
    if (from != to) ui_anim_go(s_arc, ota_exec, from, to, UI_ANIM_VALUE, lv_anim_path_ease_out, NULL);

    // 数字 32 + % 20，中间空 2，整体居中，基线在环心下 11
    char buf[STATUS_DETAIL_MAX + 8];
    if (value >= 0) snprintf(buf, sizeof(buf), "%ld", (long)value);
    else snprintf(buf, sizeof(buf), "--");
    lv_label_set_text(s_value, buf);
    lv_obj_set_hidden(s_unit, value < 0);
    const lv_font_t *fu = lv_obj_get_style_text_font(s_unit, 0);
    const int32_t nw = ui_font_text_w(lv_obj_get_style_text_font(s_value, 0), buf, 0);
    const int32_t x0 = OTA_CX - (nw + (value < 0 ? 0 : ui_font_text_w(fu, "%", 0) + 2)) / 2;
    ui_label_base(s_value, x0, OTA_CY + 11);
    ui_label_base(s_unit, x0 + nw + 2, OTA_CY + 11);

    ui_run_text(s_title, value < 0 ? L("准备更新", "Preparing") : L("正在更新", "Updating"));
    // 英文只写分区名（「Writing Rescue firmware」放不下 176 px）
    const char *slot = ui_detail_text(STATUS_OTA_RECEIVING, detail);
    if (slot[0]) snprintf(buf, sizeof(buf), L(UI_T20("写入 %s"), "%s"), slot);
    else buf[0] = 0;
    ui_run_text(s_detail, buf);
    ui_label_font(s_detail, ui_font_tf(UI_FONT_SMALL, buf), OTA_X, UI_PAGE_Y(98));
}

// 渐变纹理（s_grad_*）留着下次用：进度变了按当前主题的颜色重填
static void ota_gone(void) { s_value = s_unit = s_arc = s_title = s_detail = NULL; }

const ui_page_t ui_page_ota = {
    .view = {.name = "page.ota", .layer = UI_LAYER_TOP, .build = ota_build, .destroy = ota_gone},
    .set = ota_set,
};
