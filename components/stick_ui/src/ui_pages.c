// 系统页：开机提示、配网、接收更新、找设备、正在重启；其它 PAGE 状态用通用页。
// 都在 layer_top 上、状态栏下方 320×148（开机页整屏 320×172），只在 LVGL 任务里调用。
// 画法照 tools/ui_mockup.py --crystal（out/ui/crystal/03–07）；样张是整屏坐标，页内坐标减 UI_BAR_H。
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "esp_app_desc.h"
#include "ui_priv.h"

static lv_obj_t *s_page;           // 页面容器（底色）
static lv_obj_t *s_body;           // 当前页内容，换页时整体滑入
static int s_cur = -1;              // 当前页的状态 id
static int32_t s_value = -2;
static char s_detail[STATUS_DETAIL_MAX] = "\x01";
static bool s_visible;

// 当前页的动态部件
static lv_obj_t *s_w_value, *s_w_unit;   // 百分比数字与「%」
static lv_obj_t *s_w_bar;                // 开机倒计时进度管
static lv_obj_t *s_w_arc, *s_w_arc_hi;   // 更新进度环与高光环
static lv_obj_t *s_w_glow;               // 进度环末端的靛紫光晕
static lv_obj_t *s_w_title, *s_w_detail;
static lv_obj_t *s_w_qr, *s_w_ssid, *s_w_pass, *s_w_wifi;
static lv_obj_t *s_w_hint_ic, *s_w_hint;  // 配网页底行：地址与「按住 5 秒退出」轮换
static int s_hint_ph;
static lv_obj_t *s_rings[3];             // 找设备的扩散环
static int32_t s_boot_total;             // 开机倒计时总秒数（第一次看到的）
const ui_page_hooks_t *g_ui_pair;          // 配对请求页（ui_pair.c，只在内核挂上）
static bool s_hook_page;                  // 当前页由钩子画
static int s_built_lang = -1;             // 当前页建的时候的语言（ui_lang() | 选过 ? 2 : 0），变了就重建
static bool s_quiet;                      // 换语言重建：不放入场动画、不重置开机倒计时
static bool s_prov_both;                  // 配网页中英都显示（还没人选过语言）

#define PAGE_Y(y) ((y) - UI_BAR_H)       // 样张整屏 y → 页内 y

void ui_pages_init(void)
{
    s_page = ui_box(lv_layer_top());
    lv_obj_set_size(s_page, UI_W, UI_AREA_H);
    lv_obj_set_pos(s_page, 0, UI_BAR_H);
    ui_bg(s_page, UI_BAR_H, UI_AREA_H);
    lv_obj_set_hidden(s_page, true);
}

bool ui_pages_visible(void) { return s_visible; }
bool ui_pages_fullscreen(void) { return s_visible && s_cur == STATUS_BOOT_HINT; }

void ui_pages_hide(void)
{
    if (!s_visible) return;
    s_visible = false;
    lv_obj_set_hidden(s_page, true);
    lv_obj_clean(s_page);
    if (s_hook_page && g_ui_pair) g_ui_pair->gone();
    s_hook_page = false;
    s_body = NULL;
    s_cur = -1;
}

// ---------- 小工具 ----------
static int32_t text_w(const char *s, int size)
{
    lv_point_t p;
    lv_text_get_size(&p, s, ui_font(size), 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

// 单行标签，按基线摆；w > 0 时定宽、超长加省略号
static lv_obj_t *label_at(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w)
{
    lv_obj_t *l = ui_label(p, ui_font(size), c, txt);
    if (w > 0) {
        lv_obj_set_width(l, w);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
        ui_label_lines(l, 1);
    }
    ui_label_base(l, x, base);
    return l;
}

static lv_obj_t *center_at(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t base)
{
    lv_obj_t *l = label_at(p, size, c, txt, UI_M, base, UI_W - 2 * UI_M);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    return l;
}

static lv_anim_t *anim_go(void *var, lv_anim_exec_xcb_t cb, int32_t from, int32_t to, uint32_t ms)
{
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, var);
    lv_anim_set_exec_cb(&a, cb);
    lv_anim_set_values(&a, from, to);
    lv_anim_set_duration(&a, ms);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
    return lv_anim_start(&a);
}

// ---------- 开机提示（整屏坐标） ----------
#define LOGO_S   42
#define LOGO_GAP 9
#define LOGO_CY  62
static int32_t s_logo_cx;   // 标志 42 + 间隔 9 + 字标（「键灵」64 / 「Keyling」约 114），整组居中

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

static void build_boot_hint(lv_obj_t *p)
{
    const char *mark = L("键灵", "Keyling");
    s_logo_cx = UI_W / 2 - (LOGO_S + LOGO_GAP + text_w(mark, UI_FONT_TITLE)) / 2 + LOGO_S / 2;
    lv_obj_t *logo = build_logo(p);
    lv_obj_t *word = label_at(p, UI_FONT_TITLE, UI_C_T1, mark, s_logo_cx + LOGO_S / 2 + LOGO_GAP, 74, 0);
    center_at(p, UI_FONT_SMALL, UI_C_T2, ui_status_text(STATUS_BOOT_HINT), 118);
    s_w_bar = ui_tube(p, (UI_W - 150) / 2, 128, 150, 8, UI_C_ACCENT);
    char ver[48];
    snprintf(ver, sizeof(ver), "%s %s", ui_mode() == UI_MODE_RESCUE ? L("恢复固件", "Rescue") : L("内核", "Kernel"),
             esp_app_get_description()->version);
    center_at(p, UI_FONT_SMALL, UI_C_T3, ver, 162);
    if (s_quiet) return;   // 换语言重建：倒计时接着走，不再放入场
    s_boot_total = 0;

    // 入场：标志 85% → 100%，字标淡入
    lv_obj_set_style_transform_scale(logo, 218, 0);
    anim_go(logo, scale_exec, 218, 256, 300);
    lv_obj_set_style_text_opa(word, LV_OPA_TRANSP, 0);
    anim_go(word, text_opa_exec, 0, 255, 300);
}

static void update_boot_hint(int32_t value)
{
    if (value > s_boot_total) s_boot_total = value;
    ui_tube_set(s_w_bar, value < 0 || s_boot_total <= 0 ? -1 : value * 100 / s_boot_total, true);
}

// ---------- 配网 ----------
// 右栏两种排法（样张 04 / 04c）：选过语言只显示那一种；还没人选过（配网前设备不知道用户的语言）中英都显示：
// 标题下加一行 20 号英文，「密码」后跟「Password」，底行在地址、中文退出提示、英文退出提示三者间轮换
#define PROV_X 156
#define PROV_W (UI_W - PROV_X - 4)
#define PROV_ADDR "192.168.4.1"
#define PROV_HINT_MS 3000
#define PROV_EXIT_ZH UI_T20("按住 5 秒退出")
#define PROV_EXIT_EN "Hold 5s to exit"

static void build_provisioning(lv_obj_t *p)
{
    // 二维码放白底方块里（方块当静区）
    lv_obj_t *tile = ui_box(p);
    lv_obj_set_size(tile, 128, 128);
    lv_obj_set_pos(tile, 12, PAGE_Y(32));
    lv_obj_set_style_bg_color(tile, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(tile, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(tile, 12, 0);
    s_w_qr = lv_qrcode_create(tile);
    lv_qrcode_set_size(s_w_qr, 108);
    lv_qrcode_set_dark_color(s_w_qr, lv_color_black());
    lv_qrcode_set_light_color(s_w_qr, lv_color_white());
    lv_obj_center(s_w_qr);

    // 右栏：标题、热点名、密码（最要紧，32 号）、配网页地址。底行字可以伸到屏幕右沿（英文退出提示约 139 px）
    const int32_t w = PROV_W;
    s_prov_both = !ui_lang_chosen();
    int32_t y_ssid = 81, y_pass = 140, y_hint = 163;
    if (s_prov_both) {
        label_at(p, UI_FONT_BODY, UI_C_T1, UI_T24("扫码连接"), PROV_X, PAGE_Y(50), w);
        label_at(p, UI_FONT_SMALL, UI_C_T2, "Scan to join", PROV_X, PAGE_Y(70), w);
        const char *pwd = UI_T20("密码");
        label_at(p, UI_FONT_SMALL, UI_C_T3, pwd, PROV_X, PAGE_Y(118), 0);
        label_at(p, UI_FONT_SMALL, UI_C_T3, "Password", PROV_X + text_w(pwd, UI_FONT_SMALL) + 8, PAGE_Y(118), 0);
        y_ssid = 94, y_pass = 147, y_hint = 167;
    } else {
        label_at(p, UI_FONT_BODY, UI_C_T1, L(UI_T24("扫码连接"), "Scan to join"), PROV_X, PAGE_Y(54), w);
        label_at(p, UI_FONT_SMALL, UI_C_T3, L(UI_T20("密码"), "Password"), PROV_X, PAGE_Y(106), w);
    }
    s_w_wifi = ui_icon(p, UI_IC_WIFI1, 18, UI_C_ACCENT);
    lv_obj_set_pos(s_w_wifi, PROV_X + 10 - 9, PAGE_Y(y_ssid - 7) - 9);
    s_w_ssid = label_at(p, UI_FONT_SMALL, UI_C_T2, "", PROV_X + 26, PAGE_Y(y_ssid), w - 26);
    s_w_pass = label_at(p, UI_FONT_TITLE, UI_C_ACCENT, "", PROV_X, PAGE_Y(y_pass), w);
    s_w_hint_ic = ui_icon(p, UI_IC_GLOBE, 18, UI_C_T3);
    lv_obj_set_pos(s_w_hint_ic, PROV_X + 9 - 9, PAGE_Y(y_hint - 7) - 9);
    s_w_hint = label_at(p, UI_FONT_SMALL, UI_C_T3, PROV_ADDR, PROV_X + 24, PAGE_Y(y_hint), UI_W - PROV_X - 24);
    s_hint_ph = 0;
}

// 底行每 3 秒轮换：配网页地址 ↔ 配网中再按住 BOOT 5 秒退出（stick_core 的 BUTTON_HOLD）；
// 中英都显示时三段轮换：地址 → 中文退出提示 → 英文退出提示
static void tick_provisioning(uint32_t now_ms)
{
    const int n = s_prov_both ? 3 : 2;
    const int ph = (int)(now_ms / PROV_HINT_MS % (uint32_t)n);
    if (ph == s_hint_ph) return;
    s_hint_ph = ph;
    const char *ex = s_prov_both ? (ph == 1 ? PROV_EXIT_ZH : PROV_EXIT_EN) : L(PROV_EXIT_ZH, PROV_EXIT_EN);
    ui_icon_set(s_w_hint_ic, ph ? UI_IC_POWER : UI_IC_GLOBE, ph ? UI_C_ACCENT : UI_C_T3);
    lv_label_set_text(s_w_hint, ph ? ex : PROV_ADDR);
    lv_obj_set_style_text_color(s_w_hint, ph ? UI_C_T2 : UI_C_T3, 0);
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
static void update_provisioning(const char *detail)
{
    char ssid[STATUS_DETAIL_MAX] = {0}, pass[STATUS_DETAIL_MAX] = {0};
    const char *tab = strchr(detail, '\t');
    if (tab) {
        size_t n = (size_t)(tab - detail);
        memcpy(ssid, detail, n < sizeof(ssid) - 1 ? n : sizeof(ssid) - 1);
        snprintf(pass, sizeof(pass), "%s", tab + 1);
    } else {
        snprintf(ssid, sizeof(ssid), "%s", detail);
    }
    lv_label_set_text(s_w_ssid, ssid);
    lv_label_set_text(s_w_pass, pass[0] ? pass : s_prov_both ? "None" : L("无密码", "None"));
    lv_obj_set_style_text_color(s_w_pass, pass[0] ? UI_C_ACCENT : UI_C_T3, 0);

    char es[2 * STATUS_DETAIL_MAX], ep[2 * STATUS_DETAIL_MAX], qr[5 * STATUS_DETAIL_MAX];
    qr_escape(es, sizeof(es), ssid);
    qr_escape(ep, sizeof(ep), pass);
    int n = pass[0] ? snprintf(qr, sizeof(qr), "WIFI:T:WPA;S:%s;P:%s;;", es, ep)
                    : snprintf(qr, sizeof(qr), "WIFI:T:nopass;S:%s;;", es);
    lv_qrcode_update(s_w_qr, qr, (uint32_t)n);
}

// ---------- 接收更新 ----------
#define OTA_CX 74
#define OTA_CY PAGE_Y(98)
#define OTA_R  56
#define OTA_X  148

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
    if (!s_w_glow) return;
    lv_obj_set_hidden(s_w_glow, v <= 0);
    const int32_t deg = v * 360 / 1000;
    const int32_t rr = OTA_R - 5;
    const int32_t x = OTA_CX + ((rr * lv_trigo_sin((int16_t)deg)) >> LV_TRIGO_SHIFT);
    const int32_t y = OTA_CY - ((rr * lv_trigo_cos((int16_t)deg)) >> LV_TRIGO_SHIFT);
    lv_obj_set_pos(s_w_glow, x - 7, y - 7);
}

static void ota_exec(void *a, int32_t v)
{
    lv_arc_set_value(a, v);
    lv_arc_set_value(s_w_arc_hi, v);
    if (s_grad_px) {
        grad_fill(v);
        lv_obj_invalidate(a);
    }
    glow_place(v);
}

static void build_ota(lv_obj_t *p)
{
    // 末端光晕先建，压在环下面（样张：靛紫、模糊 4、透明度 0.8）
    s_w_glow = ui_box(p);
    lv_obj_set_size(s_w_glow, 14, 14);
    lv_obj_set_style_radius(s_w_glow, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_w_glow, UI_C_ACCENT2, 0);
    lv_obj_set_style_bg_opa(s_w_glow, 150, 0);
    lv_obj_set_style_shadow_color(s_w_glow, UI_C_ACCENT2, 0);
    lv_obj_set_style_shadow_width(s_w_glow, 12, 0);
    lv_obj_set_style_shadow_opa(s_w_glow, 170, 0);
    lv_obj_set_hidden(s_w_glow, true);

    s_w_arc = ota_arc(p, OTA_R, 9, UI_C_ACCENT, LV_OPA_COVER);
    lv_obj_set_style_arc_color(s_w_arc, UI_C_SURF2, LV_PART_MAIN);
    lv_obj_set_style_arc_opa(s_w_arc, LV_OPA_COVER, LV_PART_MAIN);
    if (grad_init()) {   // 没内存就退回单色冰蓝
        grad_fill(0);
        lv_obj_set_style_arc_image_src(s_w_arc, &s_grad_dsc, LV_PART_INDICATOR);
    }
    s_w_arc_hi = ota_arc(p, OTA_R - 1, 2, lv_color_white(), 110);
    s_w_value = ui_label(p, ui_font(UI_FONT_TITLE), UI_C_T1, "");
    s_w_unit = ui_label(p, ui_font(UI_FONT_SMALL), UI_C_T2, "%");

    const int32_t w = UI_W - OTA_X - 4;
    s_w_title = label_at(p, UI_FONT_TITLE, UI_C_T1, "", OTA_X, PAGE_Y(66), w);
    s_w_detail = label_at(p, UI_FONT_SMALL, UI_C_T2, "", OTA_X, PAGE_Y(98), w);

    // 琥珀胶囊：闪电 + 请勿断电（本体 1 px 亮边，子对象坐标从亮边内算）
    const char *warn = L(UI_T20("请勿断电"), "Don't unplug");
    const lv_color_t on = ui_on_color(UI_C_AMBER);
    lv_obj_t *chip = ui_crystal(p, OTA_X, PAGE_Y(116), text_w(warn, UI_FONT_SMALL) + 36, 26, 13, UI_C_AMBER,
                                UI_XTL_GLOW);
    lv_obj_t *ic = ui_icon(chip, UI_IC_BOLT, 18, on);
    lv_obj_align(ic, LV_ALIGN_LEFT_MID, 5, 0);
    label_at(chip, UI_FONT_SMALL, on, warn, 27, 19, 0);
}

static void update_ota(int32_t value, const char *detail)
{
    if (value > 100) value = 100;
    const int32_t to = value < 0 ? 0 : value * 10;
    lv_anim_delete(s_w_arc, ota_exec);
    const int32_t from = lv_arc_get_value(s_w_arc);
    if (from != to) anim_go(s_w_arc, ota_exec, from, to, UI_ANIM_VALUE);

    // 数字 + %，整体居中，基线在环心下 12
    char buf[STATUS_DETAIL_MAX + 8];
    if (value >= 0) snprintf(buf, sizeof(buf), "%ld", (long)value);
    else snprintf(buf, sizeof(buf), "--");
    lv_label_set_text(s_w_value, buf);
    lv_obj_set_hidden(s_w_unit, value < 0);
    const int32_t nw = text_w(buf, UI_FONT_TITLE);
    const int32_t x0 = OTA_CX - (nw + (value < 0 ? 0 : text_w("%", UI_FONT_SMALL) + 1)) / 2;
    ui_label_base(s_w_value, x0, OTA_CY + 12);
    ui_label_base(s_w_unit, x0 + nw + 1, OTA_CY + 12);

    lv_label_set_text(s_w_title, value < 0 ? L("准备更新", "Preparing") : L("正在更新", "Updating"));
    // 英文只写分区名（「Writing Rescue firmware」放不下 168 px）
    const char *slot = ui_detail_text(STATUS_OTA_RECEIVING, detail);
    if (slot[0]) snprintf(buf, sizeof(buf), L(UI_T20("写入 %s"), "%s"), slot);
    else buf[0] = 0;
    lv_label_set_text(s_w_detail, buf);
}

// ---------- 找设备 ----------
#define ID_CY   PAGE_Y(98)
#define ID_T    1600    // 扩散一圈的周期（ms）

// t 0–ID_T：三个环错开 1/3 周期，半径 14 → 109，透明度 150 → 0
static void rings_exec(void *var, int32_t t)
{
    (void)var;
    for (int i = 0; i < 3; i++) {
        const int32_t ph = (t + i * ID_T / 3) % ID_T, q = ID_T - ph;
        const int32_t r = 14 + ph * 95 / ID_T;
        lv_obj_set_pos(s_rings[i], UI_W / 2 - r, ID_CY - r);
        lv_obj_set_size(s_rings[i], 2 * r, 2 * r);
        lv_obj_set_style_border_opa(s_rings[i], (lv_opa_t)(150 * q / ID_T * q / ID_T), 0);
    }
}

static void build_identify(lv_obj_t *p)
{
    for (int i = 0; i < 3; i++) {
        lv_obj_t *o = s_rings[i] = ui_box(p);
        lv_obj_set_style_radius(o, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_border_width(o, 2, 0);
        lv_obj_set_style_border_color(o, UI_C_ACCENT, 0);
    }
    rings_exec(NULL, 0);
    lv_anim_t *a = anim_go(s_rings[0], rings_exec, 0, ID_T - 1, ID_T);
    if (a) {
        lv_anim_set_path_cb(a, lv_anim_path_linear);
        lv_anim_set_repeat_count(a, LV_ANIM_REPEAT_INFINITE);
    }

    // 样张里字下有一块模糊垫底；设备上没有模糊只剩硬边，光环又每帧重画，不做垫底
    center_at(p, UI_FONT_SMALL, UI_C_T2, ui_status_text(STATUS_IDENTIFY), PAGE_Y(74));
    center_at(p, UI_FONT_TITLE, UI_C_T1, ui_name(), PAGE_Y(116));
    center_at(p, UI_FONT_SMALL, UI_C_T3, L(UI_T20("设备正在闪灯"), "LED is flashing"), PAGE_Y(150));
}

// ---------- 正在重启 ----------
static void build_rebooting(lv_obj_t *p)
{
    lv_obj_t *sp = lv_spinner_create(p);
    lv_obj_remove_style_all(sp);
    lv_obj_set_clickable(sp, false);
    lv_obj_set_size(sp, 48, 48);
    lv_obj_set_pos(sp, UI_W / 2 - 24, PAGE_Y(82) - 24);
    lv_obj_set_style_arc_width(sp, 4, LV_PART_MAIN);
    lv_obj_set_style_arc_color(sp, UI_C_SURF2, LV_PART_MAIN);
    lv_obj_set_style_arc_opa(sp, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_arc_width(sp, 4, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(sp, UI_C_ACCENT, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(sp, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_arc_rounded(sp, true, LV_PART_INDICATOR);
    center_at(p, UI_FONT_BODY, UI_C_T1, ui_status_text(STATUS_REBOOTING), PAGE_Y(140));
}

// ---------- 通用页：水晶球图标 + 标题 + 说明 ----------
static void build_generic(lv_obj_t *p, status_id_t id)
{
    const lv_color_t c = ui_color_of(id);
    lv_obj_t *ball = ui_ball(p, UI_W / 2, 36, 20, c, UI_XTL_GLOW);
    lv_obj_center(ui_icon(ball, ui_icon_of(id), 24, ui_on_color(c)));
    center_at(p, UI_FONT_TITLE, UI_C_T1, ui_status_text(id), 94);
    s_w_detail = center_at(p, UI_FONT_BODY, UI_C_T2, "", 128);
}

// ---------- 入口 ----------
void ui_pages_relang(uint32_t now_ms)
{
    if (!s_visible || s_cur < 0) return;
    char detail[STATUS_DETAIL_MAX];
    snprintf(detail, sizeof(detail), "%s", s_detail);   // ui_pages_show 会改写 s_detail，先拷出来
    s_built_lang = -1;
    ui_pages_show((status_id_t)s_cur, s_value, detail, now_ms);
}

void ui_pages_show(status_id_t id, int32_t value, const char *detail, uint32_t now_ms)
{
    bool rebuilt = false;
    // 语言变了（或配网页上第一次有人选了语言）就重建同一页
    const int lang = (int)ui_lang() | (ui_lang_chosen() ? 2 : 0);
    if ((int)id != s_cur || lang != s_built_lang) {
        s_quiet = (int)id == s_cur;
        // 开机页整屏（盖住状态栏位置），其它页在状态栏下方
        const bool full = id == STATUS_BOOT_HINT;
        const int32_t y0 = full ? 0 : UI_BAR_H, h = full ? UI_H : UI_AREA_H;
        lv_obj_clean(s_page);
        if (s_hook_page && g_ui_pair) g_ui_pair->gone();
        s_hook_page = id == STATUS_PAIRING && g_ui_pair;
        lv_obj_set_pos(s_page, 0, y0);
        lv_obj_set_size(s_page, UI_W, h);
        ui_bg(s_page, y0, h);
        s_body = ui_box(s_page);
        lv_obj_set_size(s_body, UI_W, h);
        s_w_value = s_w_unit = s_w_bar = s_w_arc = s_w_arc_hi = s_w_glow = s_w_title = s_w_detail = NULL;
        s_w_qr = s_w_ssid = s_w_pass = s_w_wifi = s_w_hint_ic = s_w_hint = NULL;
        switch (id) {
        case STATUS_BOOT_HINT:     build_boot_hint(s_body); break;
        case STATUS_PROVISIONING:  build_provisioning(s_body); break;
        case STATUS_OTA_RECEIVING: build_ota(s_body); break;
        case STATUS_IDENTIFY:      build_identify(s_body); break;
        case STATUS_REBOOTING:     build_rebooting(s_body); break;
        case STATUS_PAIRING:
            if (s_hook_page) { g_ui_pair->build(s_body); break; }
            build_generic(s_body, id);
            break;
        default:                   build_generic(s_body, id); break;
        }
        if (!full && !s_quiet) ui_anim_enter(s_body, 8, 0);   // 开机页有自己的入场
        s_cur = id;
        s_built_lang = lang;
        s_quiet = false;
        rebuilt = true;
    }
    if (!s_visible) {
        s_visible = true;
        lv_obj_set_hidden(s_page, false);
    }
    // 配网：Wi-Fi 图标 1 → 2 → 3 格循环，表示在等人连接
    if (s_w_wifi) ui_icon_set(s_w_wifi, (ui_icon_t)(UI_IC_WIFI1 + (now_ms / 400) % 3), UI_C_ACCENT);
    if (s_w_hint) tick_provisioning(now_ms);
    if (s_hook_page && !rebuilt) g_ui_pair->tick(now_ms);
    if (!rebuilt && value == s_value && strcmp(detail, s_detail) == 0) return;
    s_value = value;
    snprintf(s_detail, sizeof(s_detail), "%s", detail);
    switch (id) {
    case STATUS_BOOT_HINT:     update_boot_hint(value); break;
    case STATUS_PROVISIONING:  update_provisioning(detail); break;
    case STATUS_OTA_RECEIVING: update_ota(value, detail); break;
    case STATUS_PAIRING:
        if (s_hook_page) { g_ui_pair->update(detail, now_ms); g_ui_pair->tick(now_ms); break; }
        if (s_w_detail) lv_label_set_text(s_w_detail, ui_detail_text(id, detail));
        break;
    default:
        if (s_w_detail) lv_label_set_text(s_w_detail, ui_detail_text(id, detail));
        break;
    }
}
