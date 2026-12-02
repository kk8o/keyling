// 系统页：配网。左边二维码（白底方块：B 圆角 + 投影，A 圆角，C 方角 + 一圈主色细框），右栏标题、热点名、密码、
// 配网页地址与退出提示轮换。样张 tools/ui_styles.py 的 provision()（out/ui/styles/{B,A,C}/04、04b）；样张是整屏坐标，
// 页内坐标减 UI_BAR_H。C 的密码与地址用等宽字体（ui_font_c / ui_font_tf），热点名与退出提示仍是 Noto。
// 右栏两种排法：选过语言只显示那一种；还没人选过（配网前设备不知道用户的语言）中英都显示：
// 标题下加一行 20 号英文，「密码」后跟「Password」，底行在地址、中文退出提示、英文退出提示三者间轮换
#include <stdio.h>
#include <string.h>
#include "libs/qrcode/qrcodegen.h"
#include "ui_priv.h"
#include "ui_view.h"

#define PROV_X 152
#define PROV_W (UI_W - PROV_X - 4)
#define PROV_ADDR "192.168.4.1"
#define PROV_HINT_MS 3000
#define PROV_EXIT_ZH UI_T20("按住 5 秒退出")
#define PROV_EXIT_EN "Hold 5s to exit"
#define QR_TILE 128   // 白底方块
#define QR_MAX  116   // 码最大边长：每边至少留 6 px（约 1.5 格）当静区

static lv_obj_t *s_qr, *s_ssid, *s_pass, *s_wifi;
static int32_t s_qr_size;              // 码画布边长
static lv_obj_t *s_hint_ic, *s_hint;   // 底行：地址与「按住 5 秒退出」轮换
static int32_t s_hint_base;            // 底行基线（页内）：轮换时按字体重摆
static int s_hint_ph;
static bool s_both;                    // 中英都显示（还没人选过语言）

static void prov_build(lv_obj_t *p)
{
    // 二维码放白底圆角方块里（方块当静区），方块下面一层淡投影
    const uint8_t sf = ui_theme()->surface;
    if (sf == UI_SURFACE_LINE && g_ui_kit_ext)   // 外面一圈主色细框（离方块 3 px）
        g_ui_kit_ext->frame(p, 12 - 3, UI_PAGE_Y(34) - 3, QR_TILE + 6, QR_TILE + 6);
    lv_obj_t *tile = ui_box(p);
    lv_obj_set_size(tile, QR_TILE, QR_TILE);
    lv_obj_set_pos(tile, 12, UI_PAGE_Y(34));
    lv_obj_set_style_bg_color(tile, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(tile, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(tile, sf == UI_SURFACE_LINE ? 1 : 12, 0);
    if (sf < UI_SURFACE_FLAT) {   // 投影只在 B（A、C 平的）
        lv_obj_set_style_shadow_color(tile, lv_color_black(), 0);
        lv_obj_set_style_shadow_opa(tile, 80, 0);
        lv_obj_set_style_shadow_width(tile, 12, 0);
        lv_obj_set_style_shadow_offset_y(tile, 3, 0);
    }
    s_qr = lv_qrcode_create(tile);
    s_qr_size = 0;   // 画布边长在 prov_set 里按码的格数定
    lv_qrcode_set_dark_color(s_qr, UI_C_INK);
    lv_qrcode_set_light_color(s_qr, lv_color_white());
    lv_obj_center(s_qr);

    // 右栏：标题、热点名、密码（最要紧，32 号）、配网页地址。底行字可以伸到屏幕右沿（英文退出提示约 139 px）
    const int32_t w = PROV_W;
    s_both = !ui_lang_chosen();
    int32_t y_ssid = 82, y_pass = 136, y_hint = 162;
    if (s_both) {
        ui_label_run(p, UI_FONT_BODY, UI_C_T1, UI_T24("扫码连接"), PROV_X, UI_PAGE_Y(50), w);
        ui_label_run(p, UI_FONT_SMALL, UI_C_T2, "Scan to join", PROV_X, UI_PAGE_Y(70), w);
        const char *pwd = UI_T20("密码");
        ui_label_at(p, UI_FONT_SMALL, UI_C_T3, pwd, PROV_X, UI_PAGE_Y(118), 0);
        ui_label_tf(p, UI_FONT_SMALL, UI_C_T3, "Password", PROV_X + ui_text_w(pwd, UI_FONT_SMALL) + 8, UI_PAGE_Y(118), 0);
        y_ssid = 94, y_pass = 147, y_hint = 167;
    } else {
        ui_label_run(p, UI_FONT_BODY, UI_C_T1, L(UI_T24("扫码连接"), "Scan to join"), PROV_X, UI_PAGE_Y(56), w);
        ui_label_run(p, UI_FONT_SMALL, UI_C_T3, L(UI_T20("密码"), "Password"), PROV_X, UI_PAGE_Y(106), w);
    }
    // 图标中心在 (PROV_X + 8, 基线 − 7)，字从 PROV_X + 22 起
    s_wifi = ui_icon(p, UI_IC_WIFI1, 18, UI_C_T2);
    lv_obj_set_pos(s_wifi, PROV_X + 8 - 9, UI_PAGE_Y(y_ssid - 7) - 9);
    s_ssid = ui_label_run(p, UI_FONT_SMALL, UI_C_T2, "", PROV_X + 22, UI_PAGE_Y(y_ssid), w - 22);
    s_pass = ui_label_run(p, UI_FONT_TITLE, UI_C_ACCENT, "", PROV_X - 1, UI_PAGE_Y(y_pass), w + 1);
    ui_label_font(s_pass, ui_font_c(UI_FONT_TITLE), PROV_X - 1, UI_PAGE_Y(y_pass));
    s_hint_ic = ui_icon(p, UI_IC_GLOBE, 18, UI_C_T3);
    lv_obj_set_pos(s_hint_ic, PROV_X + 8 - 9, UI_PAGE_Y(y_hint - 7) - 9);
    s_hint_base = UI_PAGE_Y(y_hint);
    s_hint = ui_label_run(p, UI_FONT_SMALL, UI_C_T3, PROV_ADDR, PROV_X + 22, s_hint_base, UI_W - PROV_X - 22);
    s_hint_ph = 0;
}

// 每个周期：Wi-Fi 图标 1 → 2 → 3 格循环，表示在等人连接；
// 底行每 3 秒轮换：配网页地址 ↔ 配网中再按住 BOOT 5 秒退出（stick_core 的 BUTTON_HOLD）；
// 中英都显示时三段轮换：地址 → 中文退出提示 → 英文退出提示
static void prov_tick(const ui_model_t *m, uint32_t now_ms)
{
    (void)m;
    ui_icon_set(s_wifi, (ui_icon_t)(UI_IC_WIFI1 + (now_ms / 400) % 3), UI_C_T2);
    const int n = s_both ? 3 : 2;
    const int ph = (int)(now_ms / PROV_HINT_MS % (uint32_t)n);
    if (ph == s_hint_ph) return;
    s_hint_ph = ph;
    const char *ex = s_both ? (ph == 1 ? PROV_EXIT_ZH : PROV_EXIT_EN) : L(PROV_EXIT_ZH, PROV_EXIT_EN);
    ui_icon_set(s_hint_ic, ph ? UI_IC_POWER : UI_IC_GLOBE, ph ? UI_C_ACCENT : UI_C_T3);
    ui_run_text(s_hint, ph ? ex : PROV_ADDR);
    lv_obj_set_style_text_color(s_hint, ph ? UI_C_T2 : UI_C_T3, 0);
    ui_label_font(s_hint, ph ? ui_font(UI_FONT_SMALL) : ui_font_tf(UI_FONT_SMALL, PROV_ADDR), PROV_X + 22, s_hint_base);
}

// Wi-Fi 二维码里 \ ; , : " 要转义
static size_t qr_escape(char *dst, size_t len, const char *src)
{
    size_t n = 0;
    for (; *src && n + 2 < len; src++) {
        if (strchr("\\;,:\"", *src)) dst[n++] = '\\';
        dst[n++] = *src;
    }
    dst[n] = 0;
    return n;
}

// detail 是「热点名\t密码」，没有 \t 是开放热点
static void prov_set(int32_t value, const char *detail, uint32_t now)
{
    (void)value;
    (void)now;
    char ssid[STATUS_DETAIL_MAX] = {0}, pass[STATUS_DETAIL_MAX] = {0};
    const char *tab = strchr(detail, '\t');
    if (tab) {
        size_t n = (size_t)(tab - detail);
        memcpy(ssid, detail, n < sizeof(ssid) - 1 ? n : sizeof(ssid) - 1);
        snprintf(pass, sizeof(pass), "%s", tab + 1);
    } else {
        snprintf(ssid, sizeof(ssid), "%s", detail);
    }
    ui_run_text(s_ssid, ssid);
    ui_run_text(s_pass, pass[0] ? pass : s_both ? "None" : L("无密码", "None"));
    lv_obj_set_style_text_color(s_pass, pass[0] ? UI_C_ACCENT : UI_C_T3, 0);

    char es[2 * STATUS_DETAIL_MAX], ep[2 * STATUS_DETAIL_MAX], qr[5 * STATUS_DETAIL_MAX];
    qr_escape(es, sizeof(es), ssid);
    qr_escape(ep, sizeof(ep), pass);
    int n = pass[0] ? snprintf(qr, sizeof(qr), "WIFI:T:WPA;S:%s;P:%s;;", es, ep)
                    : snprintf(qr, sizeof(qr), "WIFI:T:nopass;S:%s;;", es);
    if (n >= (int)sizeof(qr)) n = (int)sizeof(qr) - 1;
    // lv_qrcode 只按整数倍放大格子，余数成了码内留白：画布取「格数 × 放得下的最大整数倍」（29 格 × 4 = 116 px）。
    // 格数按 lv_qrcode 的编法算（ECC M、能装下的最小版本），配网串长短变了跟着变
    const int ver = qrcodegen_getMinFitVersion(qrcodegen_Ecc_MEDIUM, (size_t)n);
    const int mods = ver > 0 ? qrcodegen_version2size(ver) : 0;
    const int32_t size = mods > 0 && mods <= QR_MAX ? mods * (QR_MAX / mods) : QR_MAX;
    if (size != s_qr_size) {
        s_qr_size = size;
        lv_qrcode_set_size(s_qr, size);
    }
    lv_qrcode_update(s_qr, qr, (uint32_t)n);
}

static void prov_gone(void) { s_qr = s_ssid = s_pass = s_wifi = s_hint_ic = s_hint = NULL; }

const ui_page_t ui_page_prov = {
    .view = {.name = "page.prov", .layer = UI_LAYER_TOP, .build = prov_build, .update = prov_tick, .destroy = prov_gone},
    .set = prov_set,
};
