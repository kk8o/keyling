// HID 监视页：应用区上方一层，左边画电脑正在收到的键盘 / 鼠标输入，右边画状态（docs/interfaces.md 第 8 节「监视页」）。
// 线程模型同 stick_ui.c：状态由应用 / 主机经 ui_monitor_set 写进内存（s_mux），输入快照在 LVGL 任务里向 stick_hid 取，
// 只在 LVGL 任务里画（mon_update，每 50 ms）。只更新变了的部件。
// 只在内核：stick_hid 登记数据源时经 ui_cover_set 挂进 UI_SLOT_MONITOR；恢复固件不登记，这个文件不链接。
// 画法照水晶样张（tools/ui_mockup.py --crystal 的 monitor、stopped）；动画只让小块区域重画。
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_timer.h"
#include "ui_priv.h"
#include "ui_view.h"

#define FLASH_MS        150     // 单击 / 点按后键帽、胶囊、鼠标键亮多久
#define RECENT_MS       400     // 最近多久内的鼠标动作算「正在」
#define LINGER_MS       3000    // 不再需要显示后再留多久（批次之间不闪）
#define STOP_SHOW_MS    4000    // 自动停止面板显示多久
#define STOP_REASON_MS  30000   // 停止原因在应用的停止面板上保留多久
#define TRAIL_N         16

#define KEY_RELEASE_MS  150     // 键帽松开回弹
#define BREATH_MS       700     // 状态点光晕：亮 → 暗各 700 ms（周期 1.4 s）
#define SWEEP_MS        1200    // 进度扫光：扫过一次
#define SWEEP_GAP_MS    800     // 两次之间停多久（合计 2 s）
#define SWEEP_W         16

#define HEX_KEY_UP      0x2A3548   // 键帽本色：松开
#define HEX_KEY_DN      0x1F8FD0   // 按下
#define C_KEY_UP        lv_color_hex(HEX_KEY_UP)
#define C_KEY_BASE      lv_color_hex(0x07090D)   // 键帽下的底座（键程）
#define C_WHEEL         lv_color_hex(0x3A465C)
#define C_READY         lv_color_hex(0xC8C8C8)

// 坐标都按整屏写（照样张），换算成各容器里的坐标
#define RY(y)   ((y) - UI_BAR_H)                 // s_root：整屏 y 减状态栏
#define CARD_X  10
#define CARD_Y  30
#define KX(x)   ((x) - CARD_X)                   // 左卡上的键盘 / 鼠标视图
#define KY(y)   ((y) - CARD_Y)
#define SIDE_X  158
#define RX(x)   ((x) - SIDE_X)                   // 右边容器
#define SIDE_R  308                              // 右边界（整屏）
#define TITLE_R (UI_W - 4)                       // 大字标题可以伸到这里（英文「Running」「Disarmed」）

// ---------- 状态（应用 / 主机写，LVGL 任务读） ----------
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static ui_mon_status_t s_st;
static ui_mon_owner_t s_owner;
static int64_t s_expire_us;          // 0 = 不过期
static uint32_t s_st_seq;

static ui_hid_source_t s_src;

static const char *const s_state_names[] = {"ready", "running", "stopped", "error"};

const char *ui_mon_state_name(ui_mon_state_t s) { return (unsigned)s < 4 ? s_state_names[s] : "ready"; }

bool ui_mon_state_parse(const char *name, ui_mon_state_t *out)
{
    for (int i = 0; name && i < 4; i++) {
        if (strcmp(name, s_state_names[i]) == 0) {
            *out = (ui_mon_state_t)i;
            return true;
        }
    }
    return false;
}

void ui_monitor_set(const ui_mon_status_t *st, ui_mon_owner_t owner, uint32_t ttl_ms)
{
    if (!st) return;
    taskENTER_CRITICAL(&s_mux);
    s_st = *st;
    s_owner = owner == UI_MON_NONE ? UI_MON_HOST : owner;
    s_expire_us = ttl_ms ? esp_timer_get_time() + (int64_t)ttl_ms * 1000 : 0;
    s_st_seq++;
    taskEXIT_CRITICAL(&s_mux);
    ui_activity();
}

void ui_monitor_clear(ui_mon_owner_t owner)
{
    taskENTER_CRITICAL(&s_mux);
    if (s_owner != UI_MON_NONE && (owner == UI_MON_NONE || owner == s_owner)) {
        s_owner = UI_MON_NONE;
        s_st_seq++;
    }
    taskEXIT_CRITICAL(&s_mux);
}

// 持 s_mux：过期就清
static bool status_live_locked(void)
{
    if (s_owner == UI_MON_NONE) return false;
    if (s_expire_us && esp_timer_get_time() >= s_expire_us) {
        s_owner = UI_MON_NONE;
        s_st_seq++;
        return false;
    }
    return true;
}

bool ui_monitor_get(ui_mon_status_t *st, ui_mon_owner_t *owner, uint32_t *ttl_left_ms)
{
    taskENTER_CRITICAL(&s_mux);
    const bool live = status_live_locked();
    if (live) {
        if (st) *st = s_st;
        if (owner) *owner = s_owner;
        if (ttl_left_ms)
            *ttl_left_ms = s_expire_us ? (uint32_t)((s_expire_us - esp_timer_get_time() + 999) / 1000) : 0;
    }
    taskEXIT_CRITICAL(&s_mux);
    return live;
}

// ---------- 键名（显示用；表见 docs/interfaces.md 第 8 节） ----------
static const char *const s_named[] = {
    [0x28] = "Enter", [0x29] = "Esc", [0x2A] = "Bksp", [0x2B] = "Tab", [0x2C] = "Space", [0x39] = "Caps",
    [0x46] = "PrtSc", [0x47] = "ScrLk", [0x48] = "Pause", [0x49] = "Ins", [0x4A] = "Home", [0x4B] = "PgUp",
    [0x4C] = "Del", [0x4D] = "End", [0x4E] = "PgDn", [0x4F] = LV_SYMBOL_RIGHT, [0x50] = LV_SYMBOL_LEFT,
    [0x51] = LV_SYMBOL_DOWN, [0x52] = LV_SYMBOL_UP, [0x53] = "Num", [0x65] = "Menu",
};
static const char s_punct[] = "-=[]\\#;'`,./";   // 0x2D–0x38
static const char *const s_mod_names[] = {"Ctrl", "Shift", "Alt", "Win", "Ctrl", "Shift", "Alt", "Win"};

// 键帽上的字；symbol 置位表示是 LVGL 图标
static void key_label(uint8_t c, char *out, size_t n, bool *symbol)
{
    *symbol = false;
    if (c >= 0x04 && c <= 0x1D) snprintf(out, n, "%c", 'A' + (c - 0x04));
    else if (c >= 0x1E && c <= 0x26) snprintf(out, n, "%c", '1' + (c - 0x1E));
    else if (c == 0x27) snprintf(out, n, "0");
    else if (c >= 0x2D && c <= 0x38) snprintf(out, n, "%c", s_punct[c - 0x2D]);
    else if (c >= 0x3A && c <= 0x45) snprintf(out, n, "F%d", 1 + (c - 0x3A));
    else if (c >= 0x68 && c <= 0x73) snprintf(out, n, "F%d", 13 + (c - 0x68));
    else if (c >= 0xE0 && c <= 0xE7) snprintf(out, n, "%s", s_mod_names[c - 0xE0]);
    else if (c < sizeof(s_named) / sizeof(s_named[0]) && s_named[c]) {
        snprintf(out, n, "%s", s_named[c]);
        *symbol = c >= 0x4F && c <= 0x52;
    } else snprintf(out, n, "%02X", c);
}

// 滚动条里的短写（只用 ASCII）：可打印键原样，带 Ctrl 的写 ^X，其它键写短名
static void key_token(uint8_t c, uint8_t mods, char *out, size_t n)
{
    static const char *const arrows[] = {"Rt", "Lt", "Dn", "Up"};
    char base[8];
    bool sym;
    if (c >= 0x4F && c <= 0x52) snprintf(base, sizeof(base), "%s", arrows[c - 0x4F]);
    else if (c == 0x28) snprintf(base, sizeof(base), "Ent");
    else if (c == 0x2C) snprintf(base, sizeof(base), "_");
    else if (c == 0x2A) snprintf(base, sizeof(base), "Bk");
    else key_label(c, base, sizeof(base), &sym);
    const char *pre = (mods & 0x11) ? "^" : (mods & 0x44) ? "A-" : (mods & 0x88) ? "W-" : "";
    snprintf(out, n, "%s%s", pre, base);
}

// ---------- 部件 ----------
static lv_obj_t *s_root, *s_left;
// 键盘
static lv_obj_t *s_kb, *s_cap, *s_cap_lbl, *s_cap_ic, *s_mod_chip[4], *s_mod_dot[4], *s_mod_lbl[4], *s_ticker;
// 鼠标
static lv_obj_t *s_ms, *s_m_l, *s_m_r, *s_m_wheel, *s_scr, *s_dot, *s_trail, *s_arrow, *s_m_txt;
// 右边
static lv_obj_t *s_right, *s_chip, *s_src_lbl, *s_halo, *s_ball, *s_title, *s_line1, *s_tube, *s_sweep, *s_pct,
    *s_line2;
// 停止面板
static lv_obj_t *s_stop, *s_stop_box, *s_stop_title, *s_stop_sub, *s_stop_l1, *s_stop_l2;

static int32_t s_press;          // 键帽当前画着的按下程度 0–255
static bool s_breath, s_sweep_on;

// 水晶的子对象从亮边 + 内距之内算起（同 ui_kit.c 的 xtl_inset）

static lv_obj_t *box(lv_obj_t *p, int x, int y, int w, int h, lv_color_t bg, int radius)
{
    lv_obj_t *o = ui_box(p);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_size(o, w, h);
    lv_obj_set_style_bg_color(o, bg, 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(o, radius, 0);
    return o;
}

// 单行标签，按基线摆；w > 0 时定宽、放不下加省略号
static lv_obj_t *text(lv_obj_t *p, int size, lv_color_t c, int x, int base, int w)
{
    lv_obj_t *l = ui_label(p, ui_font(size), c, "");
    if (w > 0) {
        lv_obj_set_width(l, w);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
    }
    ui_label_lines(l, 1);
    ui_label_base(l, x, base);
    return l;
}

// ---------- 动效 ----------
// 键帽按下程度：本色在松开 / 按下之间混合，下沉 3 px，投光跟着增强
static void cap_press(void *var, int32_t p)
{
    if (p < 0) p = 0;
    if (p > 255) p = 255;
    if (p == s_press) return;
    s_press = p;
    ui_crystal_set_color(var, ui_mix(lv_color_hex(HEX_KEY_UP), lv_color_hex(HEX_KEY_DN), (uint8_t)p));
    ui_crystal_set_glow(var, (lv_opa_t)(p * 110 / 255));
    lv_obj_set_y(var, KY(42) + (3 * p + 127) / 255);
}

static void breath_cb(void *var, int32_t v) { lv_obj_set_style_bg_opa(var, (lv_opa_t)v, 0); }

// 运行中状态点外圈的呼吸光晕
static void breath_set(bool on)
{
    if (on == s_breath) return;
    s_breath = on;
    lv_anim_delete(s_halo, breath_cb);
    if (!on) return;
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, s_halo);
    lv_anim_set_exec_cb(&a, breath_cb);
    lv_anim_set_values(&a, 115, 40);
    lv_anim_set_duration(&a, BREATH_MS);
    lv_anim_set_reverse_duration(&a, BREATH_MS);
    lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
    lv_anim_start(&a);
}

// 进度扫光：在填充里从左扫到右，离两头近了就淡；扫光是填充的子对象，只重画进度条那一小块
static void sweep_cb(void *var, int32_t v)   // v: 0 → 1024
{
    lv_obj_t *sw = var;
    const int32_t fw = lv_obj_get_style_width(lv_obj_get_parent(sw), 0);
    const int32_t x = (fw + SWEEP_W) * v / 1024 - SWEEP_W;
    const int32_t edge = LV_MIN(x, fw - SWEEP_W - x);
    if (edge < 0) {
        if (!lv_obj_is_hidden(sw)) lv_obj_set_hidden(sw, true);
        return;
    }
    lv_obj_set_x(sw, x - 1);   // 填充的子对象从 1 px 亮边内算起
    lv_obj_set_style_bg_grad_opa(sw, (lv_opa_t)(130 * LV_MIN(edge, 6) / 6), 0);
    if (lv_obj_is_hidden(sw)) lv_obj_set_hidden(sw, false);
}

static void sweep_set(bool on)
{
    if (on == s_sweep_on) return;
    s_sweep_on = on;
    lv_anim_delete(s_sweep, sweep_cb);
    lv_obj_set_hidden(s_sweep, true);
    if (!on) return;
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, s_sweep);
    lv_anim_set_exec_cb(&a, sweep_cb);
    lv_anim_set_values(&a, 0, 1024);
    lv_anim_set_duration(&a, SWEEP_MS);
    lv_anim_set_repeat_delay(&a, SWEEP_GAP_MS);
    lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
    lv_anim_start(&a);
}

// ---------- 搭建 ----------
static void build_keyboard(void)
{
    // 大键帽：深色底座（键程）+ 水晶键面；键名居中
    s_kb = ui_box(s_left);
    lv_obj_set_pos(s_kb, CARD_X, RY(CARD_Y));
    lv_obj_set_size(s_kb, 146, 132);
    box(s_kb, KX(22), KY(47), 62, 62, C_KEY_BASE, 12);
    s_cap = ui_crystal(s_kb, KX(22), KY(42), 62, 62, 12, C_KEY_UP, UI_XTL_REFRACT);
    s_press = 0;
    s_cap_lbl = ui_label(s_cap, ui_font(UI_FONT_TITLE), UI_C_T1, "");
    s_cap_ic = ui_icon(s_cap, UI_IC_KEYBOARD, 24, UI_C_T2);   // 还没按过键：键帽上一个暗键盘
    lv_obj_center(s_cap_ic);

    // 修饰键四行：按住的那行亮冰蓝水晶小胶囊（先建胶囊，字和点在上面）
    static const char *const names[] = {"Ctrl", "Shift", "Alt", "Win"};
    for (int i = 0; i < 4; i++) {
        s_mod_chip[i] = ui_crystal(s_kb, KX(90), KY(41 + i * 18), 62, 18, 9, UI_C_ACCENT, UI_XTL_GLOW);
        lv_obj_set_hidden(s_mod_chip[i], true);
    }
    for (int i = 0; i < 4; i++) {
        const int y = 40 + i * 18;
        s_mod_dot[i] = box(s_kb, KX(95), KY(y + 7), 6, 6, UI_C_T3, LV_RADIUS_CIRCLE);
        s_mod_lbl[i] = text(s_kb, UI_FONT_SMALL, UI_C_T3, KX(106), KY(y + 17), 0);
        lv_label_set_text(s_mod_lbl[i], names[i]);
    }
    s_ticker = text(s_kb, UI_FONT_SMALL, UI_C_T2, KX(22), KY(146), 122);
}

static void build_mouse(void)
{
    // 机身（卡片色水晶，左右键、滚轮）、主屏缩略图（绝对位置与轨迹 / 相对移动方向）、动作说明
    s_ms = ui_box(s_left);
    lv_obj_set_pos(s_ms, CARD_X, RY(CARD_Y));
    lv_obj_set_size(s_ms, 146, 132);
    lv_obj_t *body = ui_crystal(s_ms, KX(22), KY(36), 52, 80, 26, UI_C_CARD, 0);
    const int32_t bo = ui_crystal_inset(80);
    s_m_l = ui_crystal(body, 6 - bo, 6 - bo, 19, 23, 9, C_KEY_UP, 0);
    s_m_r = ui_crystal(body, 27 - bo, 6 - bo, 19, 23, 9, C_KEY_UP, 0);
    s_m_wheel = ui_crystal(body, 22 - bo, 9 - bo, 8, 14, 4, C_WHEEL, 0);

    s_scr = ui_box(s_ms);
    lv_obj_set_pos(s_scr, KX(84), KY(58));
    lv_obj_set_size(s_scr, 62, 36);
    lv_obj_set_style_radius(s_scr, 6, 0);
    lv_obj_set_style_bg_color(s_scr, UI_C_BG_BOT, 0);
    lv_obj_set_style_bg_opa(s_scr, 160, 0);
    lv_obj_set_style_border_color(s_scr, UI_C_LINE, 0);
    lv_obj_set_style_border_width(s_scr, 1, 0);
    s_trail = lv_line_create(s_scr);
    lv_obj_set_style_line_color(s_trail, UI_C_ACCENT, 0);
    lv_obj_set_style_line_width(s_trail, 2, 0);
    lv_obj_set_style_line_rounded(s_trail, true, 0);
    s_arrow = lv_line_create(s_scr);
    lv_obj_set_style_line_color(s_arrow, UI_C_ACCENT, 0);
    lv_obj_set_style_line_width(s_arrow, 3, 0);
    lv_obj_set_style_line_rounded(s_arrow, true, 0);
    s_dot = box(s_scr, 0, 0, 7, 7, UI_C_T1, LV_RADIUS_CIRCLE);
    lv_obj_set_hidden(s_dot, true);
    s_m_txt = text(s_ms, UI_FONT_SMALL, UI_C_T2, KX(22), KY(146), 122);
}

static void build_right(void)
{
    // 模式胶囊 + 来源、状态点（运行中）+ 大字状态、line1、进度管、百分比与 line2
    s_right = ui_box(s_root);
    lv_obj_set_pos(s_right, SIDE_X, 0);
    lv_obj_set_size(s_right, UI_W - SIDE_X, UI_AREA_H);
    s_chip = ui_chip(s_right, RX(166), RY(35), C_READY, "");
    s_src_lbl = text(s_right, UI_FONT_SMALL, UI_C_T3, RX(166), RY(52), SIDE_R - 166);
    s_halo = box(s_right, RX(172) - 8, RY(80) - 8, 16, 16, UI_C_OK, LV_RADIUS_CIRCLE);
    lv_obj_set_style_bg_opa(s_halo, 115, 0);
    s_ball = ui_ball(s_right, RX(172), RY(80), 5, UI_C_OK, 0);
    lv_obj_set_hidden(s_halo, true);
    lv_obj_set_hidden(s_ball, true);
    s_title = text(s_right, UI_FONT_TITLE, UI_C_T1, RX(166), RY(92), TITLE_R - 166);
    ui_label_marquee(s_title);   // 大字常是宏名：放不下就滚
    s_line1 = text(s_right, UI_FONT_SMALL, UI_C_T1, RX(166), RY(120), SIDE_R - 166);
    s_tube = ui_tube(s_right, RX(166), RY(130), SIDE_R - 166, 9, UI_C_OK);
    lv_obj_set_hidden(s_tube, true);
    s_sweep = box(ui_tube_fill(s_tube), 0, -1, SWEEP_W, 9, lv_color_white(), LV_RADIUS_CIRCLE);
    lv_obj_set_style_bg_grad_color(s_sweep, lv_color_white(), 0);
    lv_obj_set_style_bg_grad_dir(s_sweep, LV_GRAD_DIR_HOR, 0);
    lv_obj_set_style_bg_main_opa(s_sweep, 0, 0);
    lv_obj_set_style_bg_grad_opa(s_sweep, 0, 0);
    lv_obj_set_hidden(s_sweep, true);
    s_pct = text(s_right, UI_FONT_SMALL, UI_C_T3, RX(166), RY(158), 0);
    lv_obj_set_hidden(s_pct, true);
    s_line2 = text(s_right, UI_FONT_SMALL, UI_C_T3, RX(166), RY(158), SIDE_R - 166);
}

static void build_stop(void)
{
    // 红色水晶面板（盖住左右两边）+ 面板下两行
    s_stop = ui_box(s_root);
    lv_obj_set_size(s_stop, UI_W, UI_AREA_H);
    const lv_color_t base = ui_mix(ui_mix(UI_C_BG_TOP, UI_C_RED, 41), lv_color_white(), 15);   // 红 16%，再提亮 6%
    s_stop_box = ui_crystal(s_stop, 10, RY(30), UI_W - 20, 82, UI_R_CARD, base, UI_XTL_SOFT);
    ui_crystal_set_rim(s_stop_box, ui_mix(UI_C_SURF, UI_C_RED, 179), 230);
    const int32_t po = ui_crystal_inset(82);
    lv_obj_t *ball = ui_ball(s_stop_box, 34 - po, 41 - po, 20, UI_C_RED, UI_XTL_GLOW);
    lv_obj_center(ui_icon(ball, UI_IC_STOP, 18, UI_C_T1));
    s_stop_title = text(s_stop_box, UI_FONT_TITLE, UI_C_T1, 64 - po, 38 - po, UI_W - 20 - 64 - 12);
    ui_label_marquee(s_stop_title);
    s_stop_sub = text(s_stop_box, UI_FONT_SMALL, ui_mix(UI_C_T1, UI_C_RED, 191), 64 - po, 66 - po, UI_W - 20 - 64 - 12);
    s_stop_l1 = text(s_stop, UI_FONT_SMALL, UI_C_T2, 14, RY(140), UI_W - 28);
    s_stop_l2 = text(s_stop, UI_FONT_SMALL, UI_C_T1, 14, RY(164), UI_W - 28);
}

static void build(void)
{
    s_root = ui_box(ui_screen_area());
    lv_obj_set_pos(s_root, 0, UI_BAR_H);
    lv_obj_set_size(s_root, UI_W, UI_AREA_H);
    ui_bg(s_root, UI_BAR_H, UI_AREA_H);

    // 左边：输入卡（键盘、鼠标两种视图共用卡片与分隔线）
    s_left = ui_box(s_root);
    lv_obj_set_size(s_left, SIDE_X, UI_AREA_H);
    ui_card(s_left, CARD_X, RY(CARD_Y), 146, 132);
    box(s_left, 22, RY(118), 122, 1, UI_C_LINE, 0);
    build_keyboard();
    build_mouse();
    build_right();
    build_stop();

    lv_obj_set_hidden(s_ms, true);
    lv_obj_set_hidden(s_stop, true);
    lv_obj_set_hidden(s_root, true);
}

// ---------- 小工具：只在变了时改 ----------
typedef struct {
    char s[UI_MON_LINE_MAX + 16];
} txt_cache_t;

static void set_txt(lv_obj_t *l, txt_cache_t *c, const char *t)
{
    if (strcmp(c->s, t) == 0) return;
    snprintf(c->s, sizeof(c->s), "%s", t);
    lv_label_set_text(l, t);
}

static void set_mq(lv_obj_t *l, txt_cache_t *c, const char *t)   // 跑马灯标签（ui_label_marquee）
{
    if (strcmp(c->s, t) == 0) return;
    snprintf(c->s, sizeof(c->s), "%s", t);
    ui_marquee_text(l, t);
}

static void set_hidden(lv_obj_t *o, bool *cache, bool hidden)
{
    if (*cache == hidden) return;
    *cache = hidden;
    lv_obj_set_hidden(o, hidden);
}

// 水晶换本色（缓存是 lv_color_to_u32，初值 0 不会和任何颜色相等）
static void set_xtl(lv_obj_t *o, uint32_t *cache, lv_color_t c)
{
    const uint32_t v = lv_color_to_u32(c);
    if (*cache == v) return;
    *cache = v;
    ui_crystal_set_color(o, c);
}

static void set_txt_color(lv_obj_t *l, uint32_t *cache, lv_color_t c)
{
    const uint32_t v = lv_color_to_u32(c);
    if (*cache == v) return;
    *cache = v;
    lv_obj_set_style_text_color(l, c, 0);
}

static bool recent(uint32_t t, uint32_t now, uint32_t win) { return t && (uint32_t)(now - t) < win; }

static bool held(const ui_hid_snap_t *h, uint8_t code)
{
    for (int i = 0; i < h->nkeys; i++)
        if (h->keys[i] == code) return true;
    return false;
}

// ---------- 刷新 ----------
static ui_hid_snap_t s_h, s_prev;
static bool s_visible, s_built;
static uint32_t s_want_until, s_stop_until, s_stop_at;
static char s_stop_why[16];
static char s_bar_name[UI_MON_NAME_MAX + 1];

// 鼠标缩略图的状态
static lv_point_precise_t s_trail_pts[TRAIL_N];
static int s_trail_n;
static uint32_t s_trail_seq;
static float s_vx, s_vy;

// 停止面板副标题里的原因（英文只写来源，后面跟「· Keys released」要放进 224 px）
static const char *stop_reason(const char *why)
{
    if (strcmp(why, "boot") == 0) return L("BOOT 急停", "BOOT");
    if (strcmp(why, "host") == 0) return L("主机急停", "Host");
    if (strcmp(why, "lease") == 0) return L("租约到期", "Lease");
    if (strcmp(why, "usb") == 0) return L("USB 断开", "USB");
    return why[0] ? why : L("已急停", "Stopped");
}

static lv_color_t state_color(ui_mon_state_t s)
{
    switch (s) {
    case UI_MON_RUNNING: return UI_C_OK;
    case UI_MON_STOPPED:
    case UI_MON_ERROR: return UI_C_RED;
    default: return C_READY;
    }
}

// 键名的字号：3 个字符以内与方向键 32 号，更长 24 号；24 号还放不下（如 PrtSc）退到 20 号
#define CAP_TEXT_W  56
static int cap_font_for(const char *lbl, bool sym)
{
    if (sym || strlen(lbl) <= 3) return UI_FONT_TITLE;
    return ui_text_w(lbl, UI_FONT_BODY) <= CAP_TEXT_W ? UI_FONT_BODY : UI_FONT_SMALL;
}

static void cap_label_place(int font)
{
    const lv_font_t *f = ui_font(font);
    const int32_t base = font == UI_FONT_TITLE ? 44 : font == UI_FONT_BODY ? 40 : 38;   // 键面里的基线
    lv_obj_align(s_cap_lbl, LV_ALIGN_TOP_MID, 0, base - (lv_font_get_line_height(f) - f->base_line) - ui_crystal_inset(62));
}

static void draw_keyboard(const ui_hid_snap_t *h, uint32_t now)
{
    static txt_cache_t cap_c, tick_c;
    static uint32_t tick_col;
    static bool idle_ic = false;
    static int cap_font = -1;
    static int cap_state = -1;
    static int mod_on[4] = {-1, -1, -1, -1};

    const uint8_t code = h->nrecent ? h->recent_code[h->nrecent - 1] : 0;
    const uint8_t mods = h->nrecent ? h->recent_mods[h->nrecent - 1] : 0;
    const bool flash = recent(h->key_ms, now, FLASH_MS);

    char lbl[16] = "";
    bool sym = false;
    if (code) key_label(code, lbl, sizeof(lbl), &sym);
    set_hidden(s_cap_ic, &idle_ic, code != 0);
    if (cap_font < 0 || strcmp(cap_c.s, lbl) != 0) {
        const int font = cap_font_for(lbl, sym);
        if (font != cap_font) {
            cap_font = font;
            lv_obj_set_style_text_font(s_cap_lbl, ui_font(font), 0);
            cap_label_place(font);
        }
        set_txt(s_cap_lbl, &cap_c, lbl);
    }

    // 按下立即到位，松开回弹
    const int pressed = code && (flash || held(h, code)) ? 1 : 0;
    if (pressed != cap_state) {
        cap_state = pressed;
        lv_anim_delete(s_cap, cap_press);
        if (pressed || s_press == 0) {
            cap_press(s_cap, pressed ? 255 : 0);
        } else {
            lv_anim_t a;
            lv_anim_init(&a);
            lv_anim_set_var(&a, s_cap);
            lv_anim_set_exec_cb(&a, cap_press);
            lv_anim_set_values(&a, s_press, 0);
            lv_anim_set_duration(&a, KEY_RELEASE_MS);
            lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
            lv_anim_start(&a);
        }
    }

    uint8_t mh = 0;
    for (int i = 0; i < h->nkeys; i++)
        if (h->keys[i] >= 0xE0 && h->keys[i] <= 0xE7) mh |= 1u << (h->keys[i] - 0xE0);
    if (flash) mh |= mods;
    for (int i = 0; i < 4; i++) {
        const int on = (mh & ((1u << i) | (1u << (i + 4)))) ? 1 : 0;
        if (on == mod_on[i]) continue;
        mod_on[i] = on;
        const lv_color_t c = on ? UI_C_INK : UI_C_T3;
        lv_obj_set_hidden(s_mod_chip[i], !on);
        lv_obj_set_style_bg_color(s_mod_dot[i], c, 0);
        lv_obj_set_style_text_color(s_mod_lbl[i], c, 0);
    }

    // 最近按键：单字符连写，多字符的（F13、^S、Ent）前后加空格；从新往旧取整个的，放得下 122 px 为止
    char tok[UI_MON_RECENT][12];
    for (int i = 0; i < h->nrecent; i++) key_token(h->recent_code[i], h->recent_mods[i], tok[i], sizeof(tok[i]));
    char line[128] = "";
    for (int from = h->nrecent - 1; from >= 0; from--) {
        char next[128];
        size_t n = 0;
        for (int i = from; i < h->nrecent && n < sizeof(next) - 1; i++) {
            const bool sep = i > from && (strlen(tok[i]) > 1 || strlen(tok[i - 1]) > 1);
            n += snprintf(next + n, sizeof(next) - n, "%s%s", sep ? " " : "", tok[i]);
        }
        if (ui_text_w(next, UI_FONT_SMALL) > 122) break;
        snprintf(line, sizeof(line), "%s", next);
    }
    if (!h->nrecent) snprintf(line, sizeof(line), "%s", L("等待按键", "No keys yet"));
    set_txt(s_ticker, &tick_c, line);
    set_txt_color(s_ticker, &tick_col, h->nrecent ? UI_C_T2 : UI_C_T3);
}

static void draw_mouse(const ui_hid_snap_t *h, uint32_t now)
{
    static uint32_t c_l, c_r, c_w;
    static txt_cache_t txt_c;
    static bool dot_hidden = true, trail_hidden, arrow_hidden;

    const uint8_t btn = h->btn | (recent(h->btn_ms, now, FLASH_MS) ? h->btn_last : 0);
    set_xtl(s_m_l, &c_l, (btn & 0x01) ? UI_C_ACCENT : C_KEY_UP);
    set_xtl(s_m_r, &c_r, (btn & 0x02) ? UI_C_ACCENT : C_KEY_UP);
    const bool wheel = recent(h->wheel_ms, now, RECENT_MS);
    set_xtl(s_m_wheel, &c_w, (wheel || (btn & 0x04)) ? UI_C_AMBER : C_WHEEL);

    // 绝对：缩略图里的点与最近轨迹；相对：从中心指向最近的移动方向
    const bool abs_mode = h->abs_ms && h->abs_ms >= h->rel_ms;
    const int W = 60, H = 34;   // 缩略图内部（62×36 减 1 px 边框）
    if (abs_mode) {
        const lv_value_precise_t x = (lv_value_precise_t)((uint32_t)h->abs_x * (W - 1) / 0x7FFF);
        const lv_value_precise_t y = (lv_value_precise_t)((uint32_t)h->abs_y * (H - 1) / 0x7FFF);
        if (h->abs_seq != s_trail_seq) {
            s_trail_seq = h->abs_seq;
            if (!recent(s_prev.abs_ms, now, 2000)) s_trail_n = 0;
            if (s_trail_n == TRAIL_N) {
                memmove(s_trail_pts, s_trail_pts + 1, sizeof(s_trail_pts[0]) * (TRAIL_N - 1));
                s_trail_n--;
            }
            s_trail_pts[s_trail_n++] = (lv_point_precise_t){x, y};
            lv_line_set_points(s_trail, s_trail_pts, s_trail_n);
            lv_obj_set_pos(s_dot, (int32_t)x - 3, (int32_t)y - 3);
        }
        set_hidden(s_dot, &dot_hidden, false);
        set_hidden(s_trail, &trail_hidden, s_trail_n < 2);
        set_hidden(s_arrow, &arrow_hidden, true);
    } else {
        const float dx = (float)(h->rel_x - s_prev.rel_x), dy = (float)(h->rel_y - s_prev.rel_y);
        s_vx = s_vx * 0.6f + dx;
        s_vy = s_vy * 0.6f + dy;
        const float mag = s_vx * s_vx + s_vy * s_vy;
        static lv_point_precise_t arrow[2];
        const bool show = mag > 1.0f && recent(h->rel_ms, now, RECENT_MS);
        if (show) {
            const float r = sqrtf(mag);
            float k = 6.0f + 2.0f * log2f(r);   // 箭头长度随速度慢慢变长，6–13 px
            if (k > 13.0f) k = 13.0f;
            arrow[0] = (lv_point_precise_t){W / 2, H / 2};
            arrow[1] = (lv_point_precise_t){(lv_value_precise_t)(W / 2 + s_vx / r * k * 1.6f),
                                            (lv_value_precise_t)(H / 2 + s_vy / r * k)};
            lv_line_set_points(s_arrow, arrow, 2);
            lv_obj_set_pos(s_dot, (int32_t)arrow[1].x - 3, (int32_t)arrow[1].y - 3);
        }
        set_hidden(s_arrow, &arrow_hidden, !show);
        set_hidden(s_dot, &dot_hidden, !show);
        set_hidden(s_trail, &trail_hidden, true);
    }

    const bool moving = recent(h->rel_ms, now, RECENT_MS) || recent(h->abs_ms, now, RECENT_MS);
    const char *t = "";
    if (h->btn && moving) t = L("拖动中", "Dragging");
    else if (btn & 0x01) t = L("左键", "Left click");
    else if (btn & 0x02) t = L("右键", "Right click");
    else if (btn & 0x04) t = L("中键", "Middle click");
    else if (btn & 0x18) t = L("侧键", "Side click");
    else if (wheel) t = h->wheel_sum >= s_prev.wheel_sum ? L("滚轮 上", "Wheel up") : L("滚轮 下", "Wheel down");
    else if (recent(h->abs_ms, now, RECENT_MS)) t = L("绝对定位", "Absolute");
    else if (recent(h->rel_ms, now, RECENT_MS)) t = L("移动", "Moving");
    set_txt(s_m_txt, &txt_c, t);
}

static void draw_right(const ui_mon_status_t *st, bool have, const ui_hid_snap_t *h)
{
    static txt_cache_t src_c, title_c, l1_c, l2_c, pct_c;
    static uint32_t title_col, tube_col;
    static int src_x = -1, title_x = -1, l2_key = -1;
    static bool chip_hidden, dot_hidden = true, tube_hidden = true, pct_hidden = true;
    static int32_t pct_reserve;

    char mode[UI_MON_MODE_MAX + 1], src[UI_MON_SOURCE_MAX + 12], title[UI_MON_TITLE_MAX + 1];
    char l1[UI_MON_LINE_MAX + 1], l2[UI_MON_LINE_MAX + 1];
    lv_color_t color, title_color;
    int progress;
    bool running = false;
    if (have) {
        snprintf(mode, sizeof(mode), "%s", st->mode);
        snprintf(src, sizeof(src), "%s", st->source);
        static const char *const def[] = {"就绪", "运行中", "已停止", "出错"};
        static const char *const def_en[] = {"Ready", "Running", "Stopped", "Error"};
        snprintf(title, sizeof(title), "%s", st->title[0] ? st->title : L(def[st->state & 3], def_en[st->state & 3]));
        snprintf(l1, sizeof(l1), "%s", st->line1);
        snprintf(l2, sizeof(l2), "%s", st->line2);
        color = state_color(st->state);
        title_color = st->state == UI_MON_ERROR ? color : UI_C_T1;   // 运行中靠绿点表态，标题白字（样张）
        progress = st->progress;
        running = st->state == UI_MON_RUNNING;
    } else {   // 网络来源实时控制。批次之间（分批续传的空档）沿用上一批的标签与进度，不闪「空闲」
        static char last_tag[33];
        static uint16_t last_done, last_count;
        if (h->batch_on && h->batch_src == 0) {
            snprintf(last_tag, sizeof(last_tag), "%s", h->batch_tag);
            last_done = h->batch_done;
            last_count = h->batch_count;
        } else if (!h->active) {
            last_count = 0;
        }
        snprintf(mode, sizeof(mode), "MCP");
        snprintf(src, sizeof(src), "%s", last_count && last_tag[0] ? last_tag : L("网络", "Network"));
        snprintf(title, sizeof(title), "%s", h->active ? L("执行中", "Active") : h->armed ? L("已解锁", "Armed")
                                                                                         : L("已上锁", "Disarmed"));
        if (last_count) snprintf(l1, sizeof(l1), L("批次 %u/%u", "Batch %u/%u"), last_done, last_count);
        else if (h->queue) snprintf(l1, sizeof(l1), L("队列 %lu", "Queue %lu"), (unsigned long)h->queue);
        else snprintf(l1, sizeof(l1), "%s", L("空闲", "Idle"));
        if (h->armed) snprintf(l2, sizeof(l2), L("租约 %ld s", "Lease %ld s"), (long)h->armed_left_s);
        else l2[0] = 0;
        color = UI_C_AMBER;
        title_color = h->armed || h->active ? UI_C_AMBER : UI_C_T2;
        progress = last_count ? (int)(last_done * 100u / last_count) : -1;
    }
    if (progress > 100) progress = 100;

    // 模式胶囊 + 来源
    ui_chip_set(s_chip, color, mode);
    set_hidden(s_chip, &chip_hidden, !mode[0]);
    const int sx = mode[0] ? 166 + (int)ui_chip_width(mode) + 8 : 166;
    if (sx != src_x) {
        src_x = sx;
        ui_label_base(s_src_lbl, RX(sx), RY(52));
        lv_obj_set_width(s_src_lbl, LV_MAX(0, SIDE_R - sx));
    }
    set_txt(s_src_lbl, &src_c, src);

    // 状态点（只在运行中）与标题
    if (dot_hidden == running) {
        dot_hidden = !running;
        lv_obj_set_hidden(s_halo, dot_hidden);
        lv_obj_set_hidden(s_ball, dot_hidden);
    }
    breath_set(running);
    const int tx = running ? 184 : 166;
    if (tx != title_x) {
        title_x = tx;
        ui_label_base(s_title, RX(tx), RY(92));
        lv_obj_set_width(s_title, TITLE_R - tx);
    }
    set_mq(s_title, &title_c, title);
    set_txt_color(s_title, &title_col, title_color);
    set_txt(s_line1, &l1_c, l1);

    // 进度管 + 百分比；line2 有进度时右对齐，没进度时左对齐
    set_hidden(s_tube, &tube_hidden, progress < 0);
    if (lv_color_to_u32(color) != tube_col) {
        tube_col = lv_color_to_u32(color);
        ui_tube_set_color(s_tube, color);
    }
    ui_tube_set(s_tube, progress, true);
    sweep_set(running && progress > 0);
    set_hidden(s_pct, &pct_hidden, progress < 0);
    if (progress >= 0) {
        char pct[8];
        snprintf(pct, sizeof(pct), "%d%%", progress);
        set_txt(s_pct, &pct_c, pct);
    }
    if (!pct_reserve) pct_reserve = ui_text_w("100%", UI_FONT_SMALL) + 8;
    const int lx = progress >= 0 ? 166 + (int)pct_reserve : 166;
    const int key = lx * 2 + (progress >= 0);
    if (key != l2_key) {
        l2_key = key;
        ui_label_base(s_line2, RX(lx), RY(158));
        lv_obj_set_width(s_line2, SIDE_R - lx);
        lv_obj_set_style_text_align(s_line2, progress >= 0 ? LV_TEXT_ALIGN_RIGHT : LV_TEXT_ALIGN_LEFT, 0);
    }
    set_txt(s_line2, &l2_c, l2);
}

static void draw_stop(const ui_mon_status_t *st, bool app_stop, uint32_t now)
{
    static txt_cache_t t_c, s_c, l1_c, l2_c;
    static int title_base = -1;
    const bool why_recent = s_stop_at && (uint32_t)(now - s_stop_at) < STOP_REASON_MS;
    char sub[64] = "";
    if (why_recent) snprintf(sub, sizeof(sub), L("%s · 键已松开", "%s · Keys released"), stop_reason(s_stop_why));
    const char *stopped = L("已停止", "Stopped");
    if (app_stop) {
        set_mq(s_stop_title, &t_c, st->title[0] ? st->title : st->state == UI_MON_ERROR ? L("出错", "Error") : stopped);
        set_txt(s_stop_l1, &l1_c, st->line1);
        set_txt(s_stop_l2, &l2_c, st->line2);
    } else {
        set_mq(s_stop_title, &t_c, stopped);
        set_txt(s_stop_l1, &l1_c, L("队列已清空", "Queue cleared"));
        set_txt(s_stop_l2, &l2_c, strcmp(s_stop_why, "lease") == 0 ? L("主机没有续租约", "Host didn't renew lease") : "");
    }
    set_txt(s_stop_sub, &s_c, sub);
    // 没有副标题时标题在面板里竖直居中
    const int base = sub[0] ? 38 : 52;
    if (base != title_base) {
        title_base = base;
        ui_label_base(s_stop_title, 64 - ui_crystal_inset(82), base - ui_crystal_inset(82));
    }
}

static void side_anims_off(void)
{
    breath_set(false);
    sweep_set(false);
}

// 每个刷新周期（stick_ui.c 在 ui_model_update 之后、ui_model_finish 之前调）：急停事件取这一轮快照里的
static void mon_update(const ui_model_t *m, uint32_t now)
{
    const bool stopped_new = m->hid.stop_new;
    const char *stop_why = m->hid.stop_why;
    if (!s_src) return;
    s_prev = s_h;
    s_src(&s_h);
    const ui_hid_snap_t *h = &s_h;

    ui_mon_status_t st;
    const bool have = ui_monitor_get(&st, NULL, NULL);

    // 急停：只有停下前确实在干活（在输出、队列不空、有按住）才弹停止面板；空闲时的 disarm 是正常收尾
    if (stopped_new) {
        snprintf(s_stop_why, sizeof(s_stop_why), "%s", stop_why ? stop_why : "");
        s_stop_at = now ? now : 1;
        const bool busy = s_prev.active || s_prev.queue || s_prev.nkeys || s_prev.btn;
        if (busy && (s_visible || have)) s_stop_until = now + STOP_SHOW_MS;
    }
    const bool auto_stop = s_stop_until && (int32_t)(now - s_stop_until) < 0;
    const bool app_stop = have && (st.state == UI_MON_STOPPED || st.state == UI_MON_ERROR);
    const bool net = h->armed || (h->batch_on && h->batch_src == 0);
    const bool want = have || net || auto_stop;
    if (want) s_want_until = now + LINGER_MS;
    const bool show = want || (s_want_until && (int32_t)(now - s_want_until) < 0);

    if (show && !s_built) {
        build();
        s_built = true;
    }
    if (!s_built) return;
    if (show != s_visible) {
        s_visible = show;
        lv_obj_set_hidden(s_root, !show);
        if (show) lv_obj_move_foreground(s_root);
    }
    snprintf(s_bar_name, sizeof(s_bar_name), "%s", have ? st.name : net || auto_stop ? L("实时控制", "Live control") : "");
    if (!show) {
        side_anims_off();
        return;
    }

    static bool stop_hidden = true, kb_hidden, ms_hidden = true, side_hidden, left_hidden;
    const bool stop = auto_stop || app_stop;
    if (stop && stop_hidden) ui_anim_enter(s_stop_box, -10, 0);   // 停止面板从上方滑入
    set_hidden(s_stop, &stop_hidden, !stop);
    set_hidden(s_right, &side_hidden, stop);
    set_hidden(s_left, &left_hidden, stop);
    if (stop) {
        side_anims_off();
        draw_stop(&st, app_stop, now);   // 应用说了停止就用它的文字，否则用自动的
        return;
    }
    // 左边跟着最近的输入：键盘或鼠标
    uint32_t mouse_ms = h->btn_ms;
    if (h->wheel_ms > mouse_ms) mouse_ms = h->wheel_ms;
    if (h->rel_ms > mouse_ms) mouse_ms = h->rel_ms;
    if (h->abs_ms > mouse_ms) mouse_ms = h->abs_ms;
    const bool mouse = mouse_ms > h->key_ms;
    set_hidden(s_kb, &kb_hidden, mouse);
    set_hidden(s_ms, &ms_hidden, !mouse);
    if (mouse) draw_mouse(h, now);
    else draw_keyboard(h, now);
    draw_right(&st, have, h);
}

static bool mon_visible(void) { return s_visible; }
static const char *mon_bar_name(void) { return s_bar_name; }

// 第一次要显示时才建对象（build 空），文字每个周期按语言重算（rebuild 空）
static const ui_cover_t s_view = {
    .view = {.name = "monitor", .layer = UI_LAYER_SCREEN, .update = mon_update},
    .shown = mon_visible,
    .bar_name = mon_bar_name,
};

bool ui_monitor_visible(void) { return s_visible; }

void ui_monitor_source(ui_hid_source_t fn)
{
    s_src = fn;
    ui_cover_set(UI_SLOT_MONITOR, fn ? &s_view : NULL);
}
