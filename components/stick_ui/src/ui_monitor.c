// HID 监视页：主屏上的一层，盖住应用区与主页（docs/interfaces.md 第 8 节「监视页」）。B 柔光版式（docs/ui-arch.md 第 0.1 节）：
// 整屏 320×172、不显示状态栏（由编排隐藏），一张大玻璃卡片按状态换排法——
//   就绪（样张 out/ui/directions/B2.png，tools/ui_directions.py 的 b2()）：渐变播放圆、大字名字、模式 · line1、分隔线
//     （有进度时换成进度条）、BOOT 键帽 + line2（应用设的就绪状态才带键帽：BOOT 手势归应用）；
//   输出中（B3.png，b3()）：进度环与百分比（没有进度时是状态圆 + 键盘 / 鼠标图标）、名字、line1、输入回显
//     （键帽：修饰键 + 最后一个键，后面接 line2 或最近按键；鼠标：机身、主屏缩略图、动作说明）、琥珀「按 BOOT 急停」；
//     HID 在输出时卡片琥珀边。四边琥珀柔光（安全标识）是 ui_border.c 画在 layer_sys 上的，这里不重复；
//   急停面板（out/ui/styles/B/09-stopped.png，tools/ui_styles.py 的 stopped()）：红边卡片、红色停止圆、标题、原因、
//     名字在右上、分隔线下两行说明。
// 线程模型同 stick_ui.c：状态由应用 / 主机经 ui_monitor_set 写进内存（s_mux），输入快照在 LVGL 任务里向 stick_hid 取，
// 只在 LVGL 任务里画（mon_update，每 50 ms）。只更新变了的部件；动画只让小块区域重画。
// 只在内核：stick_hid 登记数据源时经 ui_cover_set 挂进 UI_SLOT_MONITOR，第一次刷新时顺带把内核主页（ui_home.c 的
// ui_view_home_b）换进主页槽；恢复固件不登记，这个文件、内核主页与展示数字字库都不链接。
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_timer.h"
#include "ui_priv.h"
#include "ui_view.h"

// 内核主页（ui_home.c）。合并时并进 ui_view.h 的常驻视图声明

#define FLASH_MS        150     // 单击 / 点按后键帽、鼠标键亮多久
#define RECENT_MS       400     // 最近多久内的鼠标动作算「正在」
#define LINGER_MS       3000    // 不再需要显示后再留多久（批次之间不闪）
#define STOP_SHOW_MS    4000    // 自动停止面板显示多久
#define STOP_REASON_MS  30000   // 停止原因在应用的停止面板上保留多久
#define ACTIVE_MS       1500    // HID 停止输出后，就绪状态再留在「输出中」排法多久（逐键之间不来回跳）
#define TRAIL_N         16

#define KEY_RELEASE_MS  150     // 键帽松开回弹
#define BREATH_MS       700     // 状态点光晕：亮 → 暗各 700 ms（周期 1.4 s）

// ---------- 版式（整屏坐标，照样张；监视页本身是整屏） ----------
#define CARD_X      12
#define CARD_Y      12
#define CARD_W      296
#define CARD_H      148
#define CARD_R      22
#define IN_R        296     // 卡片里文字的右边界
#define CORNER_B    34      // 右上角小字（名字或模式）的基线
#define CORNER_MAX  130
// 就绪（B2）
#define R_HEAD_X    90
#define R_HEAD_B    56
#define R_SUB_X     91
#define R_SUB_B     82
#define R_RULE_X    28
#define R_RULE_Y    104
#define R_RULE_W    264
#define R_ROW_X     28
#define R_ROW_Y     116
#define R_ROW_B     137
// 输出中（B3）
#define RING_CX     62
#define RING_CY     84
#define RING_R      40
#define RING_W      8
#define MEDAL_R     32
#define A_HEAD_X    120
#define A_DOT_X     138     // 有呼吸点时标题让到这里
#define A_HEAD_B    54
#define A_X         121     // 其它行
#define A_SUB_B     80
#define A_BOT_B     148
#define DOT_CX      126
#define DOT_CY      46
#define ECHO_Y      92
#define ECHO_H      28
#define ECHO_B      113     // 键帽里字的基线
#define CAP_PAD     8
#define CAP_GAP     6
#define THUMB_X     147
#define THUMB_W     44
#define M_TXT_X     199
// 急停面板
#define S_X         8
#define S_Y         10
#define S_W         304
#define S_H         152
#define S_R         20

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

// 键帽上的字（方向键是 LVGL 图标）
static void key_label(uint8_t c, char *out, size_t n)
{
    if (c >= 0x04 && c <= 0x1D) snprintf(out, n, "%c", 'A' + (c - 0x04));
    else if (c >= 0x1E && c <= 0x26) snprintf(out, n, "%c", '1' + (c - 0x1E));
    else if (c == 0x27) snprintf(out, n, "0");
    else if (c >= 0x2D && c <= 0x38) snprintf(out, n, "%c", s_punct[c - 0x2D]);
    else if (c >= 0x3A && c <= 0x45) snprintf(out, n, "F%d", 1 + (c - 0x3A));
    else if (c >= 0x68 && c <= 0x73) snprintf(out, n, "F%d", 13 + (c - 0x68));
    else if (c >= 0xE0 && c <= 0xE7) snprintf(out, n, "%s", s_mod_names[c - 0xE0]);
    else if (c < sizeof(s_named) / sizeof(s_named[0]) && s_named[c]) snprintf(out, n, "%s", s_named[c]);
    else snprintf(out, n, "%02X", c);
}

// 最近按键里的短写（只用 ASCII）：可打印键原样，带 Ctrl 的写 ^X，其它键写短名
static void key_token(uint8_t c, uint8_t mods, char *out, size_t n)
{
    static const char *const arrows[] = {"Rt", "Lt", "Dn", "Up"};
    char base[8];
    if (c >= 0x4F && c <= 0x52) snprintf(base, sizeof(base), "%s", arrows[c - 0x4F]);
    else if (c == 0x28) snprintf(base, sizeof(base), "Ent");
    else if (c == 0x2C) snprintf(base, sizeof(base), "_");
    else if (c == 0x2A) snprintf(base, sizeof(base), "Bk");
    else key_label(c, base, sizeof(base));
    const char *pre = (mods & 0x11) ? "^" : (mods & 0x44) ? "A-" : (mods & 0x88) ? "W-" : "";
    snprintf(out, n, "%s%s", pre, base);
}

// ---------- 部件 ----------
static lv_obj_t *s_root, *s_main, *s_card, *s_corner;
// 就绪
static lv_obj_t *s_rdy, *s_r_head, *s_r_sub, *s_r_rule, *s_r_tube, *s_r_boot, *s_r_hint;
// 输出中
static lv_obj_t *s_act, *s_ring, *s_pct, *s_medal, *s_medal_ic, *s_halo, *s_ball, *s_a_head, *s_a_sub, *s_a_bot;
// 回显：键盘（四个修饰键帽 + 最后一个键）与鼠标
static lv_obj_t *s_kb, *s_mcap[4], *s_kcap, *s_tail;
static lv_obj_t *s_ms, *s_m_l, *s_m_r, *s_m_wheel, *s_thumb, *s_dot, *s_trail, *s_arrow, *s_m_txt;
// 急停面板
static lv_obj_t *s_stop, *s_stop_card, *s_stop_sq, *s_stop_ic, *s_stop_title, *s_stop_corner, *s_stop_sub, *s_stop_l1,
    *s_stop_l2;

static int32_t s_press;          // 键帽当前画着的按下程度 0–255
static int32_t s_boot_w;         // 就绪排法 BOOT 键帽宽
static int32_t s_ring_to = -1;   // 进度环的目标值（0–1000），-1 = 没显示
static bool s_breath;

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

// 玻璃小件（键帽、鼠标机身、状态圆）：本色淡底 + 1 px 本色细边。子对象从细边内算起
static lv_obj_t *glass_box(lv_obj_t *p, int x, int y, int w, int h, int radius, lv_color_t c, lv_opa_t fill, lv_opa_t rim)
{
    lv_obj_t *o = box(p, x, y, w, h, c, radius);
    lv_obj_set_style_bg_opa(o, fill, 0);
    lv_obj_set_style_border_color(o, c, 0);
    lv_obj_set_style_border_opa(o, rim, 0);
    lv_obj_set_style_border_width(o, 1, 0);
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
// 键帽的样子：p = 0 白色玻璃，255 冰蓝（按下 / 按住）
static void cap_look(lv_obj_t *cap, int32_t p)
{
    const lv_color_t c = ui_mix(lv_color_white(), UI_C_ACCENT, (uint8_t)p);
    lv_obj_set_style_bg_color(cap, c, 0);
    lv_obj_set_style_bg_opa(cap, (lv_opa_t)(30 + 60 * p / 255), 0);
    lv_obj_set_style_border_color(cap, c, 0);
    lv_obj_set_style_border_opa(cap, (lv_opa_t)(60 + 150 * p / 255), 0);
}

// 最后一个键的按下程度：变色并下沉 2 px（只动键帽这一小块）
static void cap_press(void *var, int32_t p)
{
    if (p < 0) p = 0;
    if (p > 255) p = 255;
    if (p == s_press) return;
    s_press = p;
    cap_look(var, p);
    lv_obj_set_style_translate_y(var, (2 * p + 127) / 255, 0);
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

static void ring_exec(void *var, int32_t v) { lv_arc_set_value(var, v); }

// 进度环：pct 0–100，过渡 UI_ANIM_VALUE；刚出现时直接到位
static void ring_set(int pct)
{
    const int32_t to = pct * 10;
    if (to == s_ring_to) return;
    lv_anim_delete(s_ring, ring_exec);
    if (s_ring_to < 0) lv_arc_set_value(s_ring, to);
    else ui_anim_go(s_ring, ring_exec, lv_arc_get_value(s_ring), to, UI_ANIM_VALUE, lv_anim_path_ease_out, NULL);
    s_ring_to = to;
}

// ---------- 搭建 ----------
static lv_obj_t *keycap(lv_obj_t *p)
{
    lv_obj_t *cap = glass_box(p, A_X, ECHO_Y, 2 * CAP_PAD, ECHO_H, 8, lv_color_white(), 30, 60);
    lv_obj_set_overflow_visible(cap, true);
    lv_obj_t *l = ui_label(cap, ui_font(UI_FONT_SMALL), UI_C_T1, "");
    const lv_font_t *f = ui_font(UI_FONT_SMALL);
    lv_obj_align(l, LV_ALIGN_TOP_MID, 0, (ECHO_B - ECHO_Y - 1) - (lv_font_get_line_height(f) - f->base_line));
    lv_obj_set_hidden(cap, true);
    return cap;
}

static void build_ready(void)
{
    s_rdy = ui_box(s_main);
    lv_obj_set_size(s_rdy, UI_W, UI_H);
    // 渐变播放圆（冰蓝 → 靛紫，同官网按钮）
    lv_obj_t *play = box(s_rdy, 52 - 24, 58 - 24, 48, 48, UI_C_ACCENT, LV_RADIUS_CIRCLE);
    lv_obj_set_style_bg_grad_color(play, UI_C_ACCENT2, 0);
    lv_obj_set_style_bg_grad_dir(play, LV_GRAD_DIR_VER, 0);
    lv_obj_t *tri = ui_label(play, ui_font(UI_FONT_BODY), lv_color_white(), LV_SYMBOL_PLAY);
    lv_obj_align(tri, LV_ALIGN_CENTER, 2, 0);   // 三角形重心偏左，往右挪一点看着才居中
    s_r_head = text(s_rdy, UI_FONT_TITLE, UI_C_T1, R_HEAD_X, R_HEAD_B, IN_R - R_HEAD_X);
    ui_label_marquee(s_r_head);   // 大字常是宏名：放不下就滚
    s_r_sub = text(s_rdy, UI_FONT_SMALL, UI_C_T2, R_SUB_X, R_SUB_B, IN_R - R_SUB_X);
    s_r_rule = box(s_rdy, R_RULE_X, R_RULE_Y, R_RULE_W, 1, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(s_r_rule, 30, 0);
    s_r_tube = ui_tube(s_rdy, R_RULE_X, R_RULE_Y - 1, R_RULE_W, 3, UI_C_ACCENT);
    lv_obj_set_hidden(s_r_tube, true);
    // BOOT 键帽 + 提示
    s_boot_w = ui_text_w("BOOT", UI_FONT_SMALL) + 2 * CAP_PAD;
    s_r_boot = glass_box(s_rdy, R_ROW_X, R_ROW_Y, s_boot_w, 28, 9, lv_color_white(), 30, 70);
    lv_obj_set_overflow_visible(s_r_boot, true);
    lv_obj_t *bl = text(s_r_boot, UI_FONT_SMALL, UI_C_T1, 0, R_ROW_B - R_ROW_Y - 1, 0);
    lv_label_set_text(bl, "BOOT");
    lv_obj_set_x(bl, (s_boot_w - 2 - ui_text_w("BOOT", UI_FONT_SMALL)) / 2);
    s_r_hint = text(s_rdy, UI_FONT_SMALL, UI_C_T2, R_ROW_X, R_ROW_B, IN_R - R_ROW_X);
}

static void build_keys(void)
{
    s_kb = ui_box(s_act);
    lv_obj_set_size(s_kb, UI_W, UI_H);
    for (int i = 0; i < 4; i++) {
        s_mcap[i] = keycap(s_kb);
        lv_label_set_text(lv_obj_get_child(s_mcap[i], 0), s_mod_names[i]);
        lv_obj_set_width(s_mcap[i], ui_text_w(s_mod_names[i], UI_FONT_SMALL) + 2 * CAP_PAD);
    }
    s_kcap = keycap(s_kb);
    s_press = 0;
    s_tail = text(s_kb, UI_FONT_SMALL, UI_C_T3, A_X, ECHO_B, IN_R - A_X);
}

static void build_mouse(void)
{
    // 机身（左右键、滚轮）、主屏缩略图（绝对位置与轨迹 / 相对移动方向）、动作说明
    s_ms = ui_box(s_act);
    lv_obj_set_size(s_ms, UI_W, UI_H);
    glass_box(s_ms, A_X, ECHO_Y, 20, ECHO_H, 10, lv_color_white(), 30, 60);
    s_m_l = box(s_ms, A_X + 2, ECHO_Y + 3, 6, 10, lv_color_white(), 3);
    s_m_wheel = box(s_ms, A_X + 9, ECHO_Y + 4, 2, 7, lv_color_white(), 1);
    s_m_r = box(s_ms, A_X + 12, ECHO_Y + 3, 6, 10, lv_color_white(), 3);

    s_thumb = glass_box(s_ms, THUMB_X, ECHO_Y, THUMB_W, ECHO_H, 5, lv_color_white(), 0, 40);
    lv_obj_set_style_bg_color(s_thumb, UI_C_BG_BOT, 0);
    lv_obj_set_style_bg_opa(s_thumb, 160, 0);
    s_trail = lv_line_create(s_thumb);
    lv_obj_set_style_line_color(s_trail, UI_C_ACCENT, 0);
    lv_obj_set_style_line_width(s_trail, 2, 0);
    lv_obj_set_style_line_rounded(s_trail, true, 0);
    s_arrow = lv_line_create(s_thumb);
    lv_obj_set_style_line_color(s_arrow, UI_C_ACCENT, 0);
    lv_obj_set_style_line_width(s_arrow, 2, 0);
    lv_obj_set_style_line_rounded(s_arrow, true, 0);
    s_dot = box(s_thumb, 0, 0, 5, 5, UI_C_T1, LV_RADIUS_CIRCLE);
    lv_obj_set_hidden(s_dot, true);
    s_m_txt = text(s_ms, UI_FONT_SMALL, UI_C_T2, M_TXT_X, ECHO_B, IN_R - M_TXT_X);
}

static void build_active(void)
{
    s_act = ui_box(s_main);
    lv_obj_set_size(s_act, UI_W, UI_H);
    // 进度环：0–1000 对应 0–100%，从正上方顺时针；底环白色淡
    s_ring = lv_arc_create(s_act);
    lv_obj_remove_style_all(s_ring);
    lv_obj_set_clickable(s_ring, false);
    lv_obj_set_size(s_ring, 2 * RING_R, 2 * RING_R);
    lv_obj_set_pos(s_ring, RING_CX - RING_R, RING_CY - RING_R);
    lv_arc_set_rotation(s_ring, 270);
    lv_arc_set_bg_angles(s_ring, 0, 360);
    lv_arc_set_range(s_ring, 0, 1000);
    lv_arc_set_value(s_ring, 0);
    lv_obj_set_style_arc_width(s_ring, RING_W, LV_PART_MAIN);
    lv_obj_set_style_arc_color(s_ring, lv_color_white(), LV_PART_MAIN);
    lv_obj_set_style_arc_opa(s_ring, 35, LV_PART_MAIN);
    lv_obj_set_style_arc_width(s_ring, RING_W, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(s_ring, UI_C_ACCENT, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(s_ring, LV_OPA_COVER, LV_PART_INDICATOR);
    s_pct = text(s_act, UI_FONT_BODY, UI_C_T1, RING_CX - RING_R, RING_CY + 8, 2 * RING_R);
    lv_obj_set_style_text_align(s_pct, LV_TEXT_ALIGN_CENTER, 0);
    // 没有进度时：状态色的玻璃圆 + 键盘 / 鼠标图标
    s_medal = glass_box(s_act, RING_CX - MEDAL_R, RING_CY - MEDAL_R, 2 * MEDAL_R, 2 * MEDAL_R, LV_RADIUS_CIRCLE, UI_C_OK, 46, 150);
    s_medal_ic = ui_icon(s_medal, UI_IC_KEYBOARD, 24, UI_C_OK);
    lv_obj_center(s_medal_ic);
    lv_obj_set_hidden(s_medal, true);
    // 运行中：标题前的呼吸点
    s_halo = box(s_act, DOT_CX - 8, DOT_CY - 8, 16, 16, UI_C_OK, LV_RADIUS_CIRCLE);
    lv_obj_set_style_bg_opa(s_halo, 115, 0);
    s_ball = ui_ball(s_act, DOT_CX, DOT_CY, 5, UI_C_OK, 0);
    lv_obj_set_hidden(s_halo, true);
    lv_obj_set_hidden(s_ball, true);
    s_a_head = text(s_act, UI_FONT_BODY, UI_C_T1, A_HEAD_X, A_HEAD_B, IN_R - A_HEAD_X);
    ui_label_marquee(s_a_head);
    s_a_sub = text(s_act, UI_FONT_SMALL, UI_C_T2, A_X, A_SUB_B, IN_R - A_X);
    build_keys();
    build_mouse();
    s_a_bot = text(s_act, UI_FONT_SMALL, UI_C_AMBER, A_X, A_BOT_B, IN_R - A_X);
}

static void build_stop(void)
{
    // 红边玻璃卡片；内容都挂在卡片上，入场动画整张一起滑
    s_stop = ui_box(s_root);
    lv_obj_set_size(s_stop, UI_W, UI_H);
    s_stop_card = ui_crystal(s_stop, S_X, S_Y, S_W, S_H, S_R, UI_C_CARD, UI_XTL_SOFT);
    ui_crystal_set_rim(s_stop_card, UI_C_RED, 110);
    const int32_t ox = S_X + lv_obj_get_style_space_left(s_stop_card, 0), oy = S_Y + lv_obj_get_style_space_top(s_stop_card, 0);
#define SX(x) ((x) - ox)
#define SY(y) ((y) - oy)
    ui_ball(s_stop_card, SX(40), SY(48), 18, UI_C_RED, 0);
    s_stop_sq = box(s_stop_card, SX(34), SY(42), 12, 12, lv_color_white(), 2);
    s_stop_ic = ui_icon(s_stop_card, UI_IC_ALERT, 18, lv_color_white());
    lv_obj_set_pos(s_stop_ic, SX(40 - 9), SY(48 - 9));
    lv_obj_set_hidden(s_stop_ic, true);
    s_stop_corner = text(s_stop_card, UI_FONT_SMALL, UI_C_T3, SX(IN_R - CORNER_MAX), SY(CORNER_B), CORNER_MAX);
    lv_obj_set_style_text_align(s_stop_corner, LV_TEXT_ALIGN_RIGHT, 0);
    s_stop_title = text(s_stop_card, UI_FONT_TITLE, UI_C_T1, SX(70), SY(58), IN_R - 70);
    ui_label_marquee(s_stop_title);
    s_stop_sub = text(s_stop_card, UI_FONT_SMALL, ui_mix(UI_C_RED, lv_color_white(), 64), SX(71), SY(84), IN_R - 71);
    lv_obj_t *rule = box(s_stop_card, SX(22), SY(98), 276, 1, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(rule, 28, 0);
    s_stop_l1 = text(s_stop_card, UI_FONT_SMALL, UI_C_T2, SX(22), SY(124), 276);
    s_stop_l2 = text(s_stop_card, UI_FONT_SMALL, UI_C_T1, SX(22), SY(150), 276);
#undef SX
#undef SY
}

static void build(void)
{
    // 整屏：主屏不显示状态栏，底同屏幕（柔光背景切片与 screen 共用一张）
    s_root = ui_box(ui_screen_area());
    lv_obj_set_size(s_root, UI_W, UI_H);
    ui_bg(s_root, 0, UI_H);

    s_main = ui_box(s_root);
    lv_obj_set_size(s_main, UI_W, UI_H);
    s_card = ui_crystal(s_main, CARD_X, CARD_Y, CARD_W, CARD_H, CARD_R, UI_C_CARD, UI_XTL_SOFT);
    s_corner = text(s_main, UI_FONT_SMALL, UI_C_T3, IN_R - CORNER_MAX, CORNER_B, CORNER_MAX);
    lv_obj_set_style_text_align(s_corner, LV_TEXT_ALIGN_RIGHT, 0);
    build_ready();
    build_active();
    build_stop();

    lv_obj_set_hidden(s_act, true);
    lv_obj_set_hidden(s_ms, true);
    lv_obj_set_hidden(s_stop, true);
    lv_obj_set_hidden(s_root, true);
}

// ---------- 小工具：只在变了时改 ----------
typedef struct {
    char s[UI_MON_LINE_MAX + 16];
} txt_cache_t;

static bool set_txt(lv_obj_t *l, txt_cache_t *c, const char *t)
{
    if (strcmp(c->s, t) == 0) return false;
    snprintf(c->s, sizeof(c->s), "%s", t);
    lv_label_set_text(l, t);
    return true;
}

static bool set_mq(lv_obj_t *l, txt_cache_t *c, const char *t)   // 跑马灯标签（ui_label_marquee）
{
    if (strcmp(c->s, t) == 0) return false;
    snprintf(c->s, sizeof(c->s), "%s", t);
    ui_marquee_text(l, t);
    return true;
}

static void set_hidden(lv_obj_t *o, bool *cache, bool hidden)
{
    if (*cache == hidden) return;
    *cache = hidden;
    lv_obj_set_hidden(o, hidden);
}

// 底色 + 不透明度（缓存初值 0 不会和用到的任何组合相等）
static void set_fill(lv_obj_t *o, uint32_t *cache, lv_color_t c, lv_opa_t opa)
{
    const uint32_t v = (lv_color_to_u32(c) & 0xFFFFFFu) | (uint32_t)opa << 24;
    if (*cache == v) return;
    *cache = v;
    lv_obj_set_style_bg_color(o, c, 0);
    lv_obj_set_style_bg_opa(o, opa, 0);
}

static void set_txt_color(lv_obj_t *l, uint32_t *cache, lv_color_t c)
{
    const uint32_t v = lv_color_to_u32(c);
    if (*cache == v) return;
    *cache = v;
    lv_obj_set_style_text_color(l, c, 0);
}

// 定宽标签改宽（宽度相同不动，免得重排）
static void set_w(lv_obj_t *o, int32_t w)
{
    if (w < 0) w = 0;
    if (lv_obj_get_style_width(o, 0) != w) lv_obj_set_width(o, w);
}

static bool recent(uint32_t t, uint32_t now, uint32_t win) { return t && (uint32_t)(now - t) < win; }

static bool held(const ui_hid_snap_t *h, uint8_t code)
{
    for (int i = 0; i < h->nkeys; i++)
        if (h->keys[i] == code) return true;
    return false;
}

// 用「 · 」把几段连起来：必需段总放（放不下靠标签的省略号），可选段放得下 room 才加、已经出现过的不加
#define SUB_MAX (UI_MON_MODE_MAX + UI_MON_LINE_MAX + UI_MON_SOURCE_MAX + 44)   // 四段 + 分隔
typedef struct {
    const char *s;
    bool opt;
} piece_t;

static void join_fit(char *out, size_t n, const piece_t *p, int np, int32_t room)
{
    static const char sep[] = " · ";
    size_t len = 0;
    out[0] = 0;
    for (int i = 0; i < np; i++) {
        const char *s = p[i].s;
        if (!s || !s[0]) continue;
        if (p[i].opt && strstr(out, s)) continue;
        const size_t add = (len ? sizeof(sep) - 1 : 0) + strlen(s);
        if (len + add >= n) continue;
        if (p[i].opt) {
            char next[SUB_MAX];
            if (len + add >= sizeof(next)) continue;
            memcpy(next, out, len);
            next[len] = 0;
            if (len) strcat(next, sep);
            strcat(next, s);
            if (ui_text_w(next, UI_FONT_SMALL) > room) continue;
        }
        if (len) strcat(out, sep);
        strcat(out, s);
        len += add;
    }
}

// 几段文字的指纹（FNV-1a）：判断「变了没有」，免得为比较再存一份长文字
static uint32_t hash_strs(const char *const *s, int n)
{
    uint32_t h = 2166136261u;
    for (int i = 0; i < n; i++) {
        for (const char *c = s[i]; *c; c++) h = (h ^ (uint8_t)*c) * 16777619u;
        h = (h ^ 0x1Fu) * 16777619u;
    }
    return h;
}

// ---------- 刷新 ----------
static ui_hid_snap_t s_h, s_prev;
static bool s_visible, s_built;
static uint32_t s_want_until, s_stop_until, s_stop_at, s_out_until;
static char s_stop_why[16];
static char s_bar_name[UI_MON_NAME_MAX + 1];

// 鼠标缩略图的状态
static lv_point_precise_t s_trail_pts[TRAIL_N];
static int s_trail_n;
static uint32_t s_trail_seq;
static float s_vx, s_vy;

// 右边要显示的内容：应用 / 主机设的状态，或网络来源的「实时控制」（这时字段由这里合成）
typedef struct {
    const char *name, *mode, *source, *title, *line1, *line2;
    ui_mon_state_t state;
    int progress;
    bool live, live_on;   // 实时控制；live_on = 已解锁或在执行
    bool app;             // 应用设的（BOOT 手势归应用）
} mon_view_t;

// 停止面板副标题里的原因（英文只写来源，后面跟「· Keys released」）
static const char *stop_reason(const char *why)
{
    if (strcmp(why, "boot") == 0) return L(UI_T20("BOOT 急停"), "BOOT");
    if (strcmp(why, "host") == 0) return L(UI_T20("主机急停"), "Host");
    if (strcmp(why, "lease") == 0) return L(UI_T20("租约到期"), "Lease");
    if (strcmp(why, "usb") == 0) return L(UI_T20("USB 断开"), "USB");
    return why[0] ? why : L(UI_T20("已急停"), "Stopped");
}

static const char *state_word(ui_mon_state_t s)
{
    switch (s) {
    case UI_MON_RUNNING: return L(UI_T24("运行中"), "Running");
    case UI_MON_STOPPED: return L("已停止", "Stopped");
    case UI_MON_ERROR: return L("出错", "Error");
    default: return L("就绪", "Ready");
    }
}

// 最近按键：单字符连写，多字符的（F13、^S、Ent）前后加空格；从新往旧取整个的，放得下 room 为止
static void ticker(const ui_hid_snap_t *h, char *line, size_t n, int32_t room)
{
    char tok[UI_MON_RECENT][12];
    for (int i = 0; i < h->nrecent; i++) key_token(h->recent_code[i], h->recent_mods[i], tok[i], sizeof(tok[i]));
    line[0] = 0;
    for (int from = h->nrecent - 1; from >= 0; from--) {
        char next[128];
        size_t k = 0;
        for (int i = from; i < h->nrecent && k < sizeof(next) - 1; i++) {
            const bool sep = i > from && (strlen(tok[i]) > 1 || strlen(tok[i - 1]) > 1);
            k += snprintf(next + k, sizeof(next) - k, "%s%s", sep ? " " : "", tok[i]);
        }
        if (ui_text_w(next, UI_FONT_SMALL) > room) break;
        snprintf(line, n, "%s", next);
    }
}

// 键盘回显：修饰键帽（按住或刚点按时冰蓝）+ 最后一个键（按下冰蓝、下沉，松开回弹）；后面接 alt（输出中的 line2）或最近按键
static void draw_keys(const ui_hid_snap_t *h, uint32_t now, const char *alt)
{
    static txt_cache_t kcap_c, tail_c;
    static uint32_t tail_col, mod_look[4];
    static int shown_code = -1, shown_mods = -1, cap_state = -1;
    static int32_t tail_x = A_X;
    static bool tail_hidden;

    const uint8_t code = h->nrecent ? h->recent_code[h->nrecent - 1] : 0;
    const uint8_t mods = h->nrecent ? h->recent_mods[h->nrecent - 1] : 0;
    const bool flash = recent(h->key_ms, now, FLASH_MS);
    uint8_t mh = 0;
    for (int i = 0; i < h->nkeys; i++)
        if (h->keys[i] >= 0xE0 && h->keys[i] <= 0xE7) mh |= 1u << (h->keys[i] - 0xE0);
    // 修饰键四组（左右合并）：显示 = 最后一个键带的 + 正在按住的；亮 = 按住或刚点按
    int show = 0, lit = 0;
    for (int i = 0; i < 4; i++) {
        const uint8_t g = (uint8_t)((1u << i) | (1u << (i + 4)));
        if ((mods | mh) & g) show |= 1 << i;
        if ((mh | (flash ? mods : 0)) & g) lit |= 1 << i;
    }
    if (code >= 0xE0 && code <= 0xE7) show &= ~(1 << ((code - 0xE0) & 3));   // 最后一个键就是修饰键：不重复

    // 内容变了才重排：从左往右排，放不下先丢最左边的修饰键（最后一个键总留着）
    if (code != shown_code || show != shown_mods) {
        shown_code = code;
        shown_mods = show;
        char lbl[16] = "";
        if (code) key_label(code, lbl, sizeof(lbl));
        const int32_t kw = code ? ui_text_w(lbl, UI_FONT_SMALL) + 2 * CAP_PAD : 0;
        int32_t total = kw;
        for (int i = 0; i < 4; i++)
            if (show & (1 << i)) total += (total ? CAP_GAP : 0) + lv_obj_get_style_width(s_mcap[i], 0);
        for (int i = 0; i < 4 && total > IN_R - A_X; i++) {
            if (!(show & (1 << i))) continue;
            show &= ~(1 << i);
            total -= lv_obj_get_style_width(s_mcap[i], 0) + CAP_GAP;
        }
        int32_t x = A_X;
        for (int i = 0; i < 4; i++) {
            lv_obj_set_hidden(s_mcap[i], !(show & (1 << i)));
            if (!(show & (1 << i))) continue;
            lv_obj_set_x(s_mcap[i], x);
            x += lv_obj_get_style_width(s_mcap[i], 0) + CAP_GAP;
        }
        lv_obj_set_hidden(s_kcap, !code);
        if (code) {
            set_txt(lv_obj_get_child(s_kcap, 0), &kcap_c, lbl);
            lv_obj_set_width(s_kcap, kw);
            lv_obj_set_x(s_kcap, x);
            x += kw + CAP_GAP;
        }
        tail_x = x > A_X ? x + 10 - CAP_GAP : A_X;
        lv_obj_set_x(s_tail, tail_x);
        set_w(s_tail, IN_R - tail_x);
    }
    for (int i = 0; i < 4; i++) {
        const int on = (lit >> i) & 1;
        if (mod_look[i] == (uint32_t)on + 1) continue;
        mod_look[i] = (uint32_t)on + 1;
        cap_look(s_mcap[i], on ? 255 : 0);
    }

    // 最后一个键：按下立即到位，松开回弹
    const int pressed = code && (flash || held(h, code)) ? 1 : 0;
    if (pressed != cap_state) {
        cap_state = pressed;
        lv_anim_delete(s_kcap, cap_press);
        if (pressed || s_press == 0) {
            s_press = -1;   // 强制重画（键帽可能刚换了字）
            cap_press(s_kcap, pressed ? 255 : 0);
        } else {
            ui_anim_go(s_kcap, cap_press, s_press, 0, KEY_RELEASE_MS, lv_anim_path_ease_out, NULL);
        }
    }

    // 尾巴：输出中的 line2，或最近按键（还没按过键时「等待按键」）
    const int32_t room = IN_R - tail_x;
    set_hidden(s_tail, &tail_hidden, room < 24);
    char line[128];
    if (alt && alt[0]) snprintf(line, sizeof(line), "%s", alt);
    else if (!h->nrecent) snprintf(line, sizeof(line), "%s", L(UI_T20("等待按键"), "No keys yet"));
    else ticker(h, line, sizeof(line), room);
    set_txt(s_tail, &tail_c, line);
    set_txt_color(s_tail, &tail_col, h->nrecent && !(alt && alt[0]) ? UI_C_T2 : UI_C_T3);
}

static void draw_mouse(const ui_hid_snap_t *h, uint32_t now, const char *alt)
{
    static uint32_t c_l, c_r, c_w, txt_col;
    static txt_cache_t txt_c;
    static bool dot_hidden = true, trail_hidden, arrow_hidden;

    const uint8_t btn = h->btn | (recent(h->btn_ms, now, FLASH_MS) ? h->btn_last : 0);
    set_fill(s_m_l, &c_l, (btn & 0x01) ? UI_C_ACCENT : lv_color_white(), (btn & 0x01) ? LV_OPA_COVER : 50);
    set_fill(s_m_r, &c_r, (btn & 0x02) ? UI_C_ACCENT : lv_color_white(), (btn & 0x02) ? LV_OPA_COVER : 50);
    const bool wheel = recent(h->wheel_ms, now, RECENT_MS);
    const bool w_on = wheel || (btn & 0x04);
    set_fill(s_m_wheel, &c_w, w_on ? UI_C_AMBER : lv_color_white(), w_on ? LV_OPA_COVER : 70);

    // 绝对：缩略图里的点与最近轨迹；相对：从中心指向最近的移动方向
    const bool abs_mode = h->abs_ms && h->abs_ms >= h->rel_ms;
    const int W = THUMB_W - 2, H = ECHO_H - 2;   // 缩略图内部（减 1 px 细边）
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
            lv_obj_set_pos(s_dot, (int32_t)x - 2, (int32_t)y - 2);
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
            float k = 4.0f + 1.5f * log2f(r);   // 箭头长度随速度慢慢变长，4–9 px（横向按缩略图比例拉长）
            if (k > 9.0f) k = 9.0f;
            arrow[0] = (lv_point_precise_t){W / 2, H / 2};
            arrow[1] = (lv_point_precise_t){(lv_value_precise_t)(W / 2 + s_vx / r * k * 1.6f),
                                            (lv_value_precise_t)(H / 2 + s_vy / r * k)};
            lv_line_set_points(s_arrow, arrow, 2);
            lv_obj_set_pos(s_dot, (int32_t)arrow[1].x - 2, (int32_t)arrow[1].y - 2);
        }
        set_hidden(s_arrow, &arrow_hidden, !show);
        set_hidden(s_dot, &dot_hidden, !show);
        set_hidden(s_trail, &trail_hidden, true);
    }

    const bool moving = recent(h->rel_ms, now, RECENT_MS) || recent(h->abs_ms, now, RECENT_MS);
    const char *t = "";
    if (h->btn && moving) t = L(UI_T20("拖动中"), "Dragging");
    else if (btn & 0x01) t = L(UI_T20("左键"), "Left click");
    else if (btn & 0x02) t = L(UI_T20("右键"), "Right click");
    else if (btn & 0x04) t = L(UI_T20("中键"), "Middle click");
    else if (btn & 0x18) t = L(UI_T20("侧键"), "Side click");
    else if (wheel) t = h->wheel_sum >= s_prev.wheel_sum ? L(UI_T20("滚轮 上"), "Wheel up") : L(UI_T20("滚轮 下"), "Wheel down");
    else if (recent(h->abs_ms, now, RECENT_MS)) t = L(UI_T20("绝对定位"), "Absolute");
    else if (recent(h->rel_ms, now, RECENT_MS)) t = L(UI_T20("移动"), "Moving");
    const bool act = t[0];
    if (!act && alt) t = alt;   // 没在动作时显示输出中的 line2
    set_txt(s_m_txt, &txt_c, t);
    set_txt_color(s_m_txt, &txt_col, act ? UI_C_T2 : UI_C_T3);
}

// 卡片右上角小字与标题宽度：有右上角字时标题让开
static int32_t corner_set(lv_obj_t *l, txt_cache_t *c, const char *t)
{
    static int32_t w_main = -1, w_stop = -1;
    int32_t *w = l == s_corner ? &w_main : &w_stop;
    if (set_txt(l, c, t) || *w < 0) *w = t[0] ? LV_MIN(ui_text_w(t, UI_FONT_SMALL), CORNER_MAX) : 0;
    return *w ? IN_R - *w - 10 : IN_R;
}

static void draw_main(const mon_view_t *v, const ui_hid_snap_t *h, const ui_model_t *m, bool active, uint32_t now)
{
    static txt_cache_t corner_c, rh_c, rhint_c, ah_c, abot_c, pct_c;
    static uint32_t ah_col, abot_col, medal_col, sub_key;
    static int layout = -1, rim = -1, boot_on = -1, medal_ic = -1;
    static int32_t head_r = -1, head_x = -1;
    static bool rule_hidden, tube_hidden = true, ring_hidden, pct_hidden, medal_hidden = true, dot_hidden = true;
    static bool kb_hidden, ms_hidden = true;

    if (layout != (int)active) {
        layout = active;
        lv_obj_set_hidden(s_rdy, active);
        lv_obj_set_hidden(s_act, !active);
        head_r = -1;
        sub_key = 0;   // 副标题按新排法重拼
    }
    // HID 在输出：卡片琥珀边（四边柔光由 ui_border.c 画）
    const int r = m->hid.border ? 1 : 0;
    if (r != rim) {
        rim = r;
        if (r) ui_crystal_set_rim(s_card, UI_C_AMBER, 90);
        else ui_crystal_set_rim(s_card, lv_color_white(), ui_theme()->glass_rim);
    }

    const char *head = v->title[0] ? v->title : v->name[0] ? v->name : state_word(v->state);
    // 右上角：标题不是名字时放名字，否则（输出中排法）放模式
    const bool name_corner = v->name[0] && strcmp(head, v->name) != 0;
    const char *corner = name_corner ? v->name : active ? v->mode : "";
    const int32_t right = corner_set(s_corner, &corner_c, corner);

    // 副标题：就绪 = 模式 · line1（· 来源 · 状态，放得下才加）；输出中 = （模式 ·）line1（· 来源）
    const char *in[] = {v->mode, v->line1, v->source, head, ui_lang() == UI_LANG_EN ? "en" : "zh"};
    const uint32_t key = hash_strs(in, 5) | 1u;   // 0 留给「要重拼」
    char sub[SUB_MAX];
    const bool sub_changed = key != sub_key;
    if (sub_changed) {
        sub_key = key;
        const char *word = state_word(v->state);
        const piece_t rp[] = {{v->mode, false}, {v->line1, false}, {v->source, true}, {strcmp(head, word) ? word : "", true}};
        const piece_t ap[] = {{corner == v->mode ? "" : v->mode, false}, {v->line1, false}, {v->source, true}};
        if (active) join_fit(sub, sizeof(sub), ap, 3, IN_R - A_X);
        else join_fit(sub, sizeof(sub), rp, 4, IN_R - R_SUB_X);
    }

    if (!active) {
        // 就绪（B2）
        if (right != head_r) {
            head_r = right;
            set_w(s_r_head, right - R_HEAD_X);
        }
        set_mq(s_r_head, &rh_c, head);
        if (sub_changed) lv_label_set_text(s_r_sub, sub);
        set_hidden(s_r_rule, &rule_hidden, v->progress >= 0);
        set_hidden(s_r_tube, &tube_hidden, v->progress < 0);
        ui_tube_set(s_r_tube, v->progress, true);
        // 应用设的就绪状态：BOOT 键帽 + line2（BOOT 手势归应用）；其它只有 line2
        const int b = v->app && v->line2[0] ? 1 : 0;
        if (b != boot_on) {
            boot_on = b;
            lv_obj_set_hidden(s_r_boot, !b);
            const int32_t x = b ? R_ROW_X + s_boot_w + 10 : R_ROW_X;
            lv_obj_set_x(s_r_hint, x);
            set_w(s_r_hint, IN_R - x);
        }
        set_txt(s_r_hint, &rhint_c, v->line2);
        breath_set(false);
        return;
    }

    // 输出中（B3）：进度环 + 百分比，没有进度时状态圆 + 键盘 / 鼠标图标
    const bool prog = v->progress >= 0;
    set_hidden(s_ring, &ring_hidden, !prog);
    set_hidden(s_pct, &pct_hidden, !prog);
    set_hidden(s_medal, &medal_hidden, prog);
    if (prog) {
        ring_set(v->progress);
        char pct[8];
        snprintf(pct, sizeof(pct), "%d%%", v->progress);
        set_txt(s_pct, &pct_c, pct);
    } else {
        lv_anim_delete(s_ring, ring_exec);
        s_ring_to = -1;
    }
    uint32_t mouse_ms = h->btn_ms;
    if (h->wheel_ms > mouse_ms) mouse_ms = h->wheel_ms;
    if (h->rel_ms > mouse_ms) mouse_ms = h->rel_ms;
    if (h->abs_ms > mouse_ms) mouse_ms = h->abs_ms;
    const bool mouse = mouse_ms > h->key_ms;
    if (!prog) {
        const lv_color_t c = v->live ? (v->live_on ? UI_C_AMBER : UI_C_T3)
                             : v->state == UI_MON_RUNNING ? UI_C_OK : UI_C_T2;
        const uint32_t cu = lv_color_to_u32(c);
        if (cu != medal_col) {
            medal_col = cu;
            lv_obj_set_style_bg_color(s_medal, c, 0);
            lv_obj_set_style_border_color(s_medal, c, 0);
            medal_ic = -1;
        }
        if (medal_ic != (int)mouse) {
            medal_ic = mouse;
            ui_icon_set(s_medal_ic, mouse ? UI_IC_MOUSE : UI_IC_KEYBOARD, ui_mix(c, lv_color_white(), 120));
        }
    }

    // 运行中：标题前呼吸的绿点；实时控制的标题琥珀（解锁、执行中）或灰（已上锁）
    const bool running = !v->live && v->state == UI_MON_RUNNING;
    if (dot_hidden == running) {
        dot_hidden = !running;
        lv_obj_set_hidden(s_halo, dot_hidden);
        lv_obj_set_hidden(s_ball, dot_hidden);
    }
    breath_set(running);
    const int32_t hx = running ? A_DOT_X : A_HEAD_X;
    if (hx != head_x || right != head_r) {
        head_x = hx;
        head_r = right;
        lv_obj_set_x(s_a_head, hx);
        set_w(s_a_head, right - hx);
    }
    set_mq(s_a_head, &ah_c, head);
    set_txt_color(s_a_head, &ah_col, v->live ? (v->live_on ? UI_C_AMBER : UI_C_T2) : UI_C_T1);
    if (sub_changed) lv_label_set_text(s_a_sub, sub);

    // 回显：键盘或鼠标，跟着最近的输入。HID 在输出时底行是「按 BOOT 急停」，line2 挪到回显后面
    const bool out = m->hid.border;
    const char *alt = out ? v->line2 : "";
    set_hidden(s_kb, &kb_hidden, mouse);
    set_hidden(s_ms, &ms_hidden, !mouse);
    if (mouse) draw_mouse(h, now, alt);
    else draw_keys(h, now, alt);
    // 底行放不下（英文「Press BOOT to stop」）就往左伸到进度环下面（环底在 y=124，字顶约 133，不碰）
    if (set_txt(s_a_bot, &abot_c, out ? L(UI_T20("按 BOOT 急停"), "Press BOOT to stop") : v->line2)) {
        const int32_t x = LV_MAX(RING_CX - RING_R, LV_MIN(A_X, IN_R - ui_text_w(abot_c.s, UI_FONT_SMALL)));
        lv_obj_set_x(s_a_bot, x);
        set_w(s_a_bot, IN_R - x);
    }
    set_txt_color(s_a_bot, &abot_col, out ? UI_C_AMBER : UI_C_T2);
}

static void draw_stop(const ui_mon_status_t *st, bool app_stop, uint32_t now)
{
    static txt_cache_t t_c, s_c, l1_c, l2_c, corner_c;
    static int32_t title_r = -1;
    static int err = -1;
    const bool why_recent = s_stop_at && (uint32_t)(now - s_stop_at) < STOP_REASON_MS;
    char sub[64] = "";
    if (why_recent) snprintf(sub, sizeof(sub), L(UI_T20("%s · 键已松开"), "%s · Keys released"), stop_reason(s_stop_why));
    const char *stopped = L("已停止", "Stopped");
    const char *title = stopped, *name = s_bar_name;
    const int e = app_stop && st->state == UI_MON_ERROR;
    if (app_stop) {
        title = st->title[0] ? st->title : e ? L("出错", "Error") : stopped;
        set_txt(s_stop_l1, &l1_c, st->line1);
        set_txt(s_stop_l2, &l2_c, st->line2);
    } else {
        set_txt(s_stop_l1, &l1_c, L(UI_T20("队列已清空"), "Queue cleared"));
        set_txt(s_stop_l2, &l2_c, strcmp(s_stop_why, "lease") == 0 ? L(UI_T20("主机没有续租约"), "Host didn't renew lease") : "");
    }
    // 右上角放名字（宏名；网络来源是「实时控制」），和标题一样就不放
    const int32_t right = corner_set(s_stop_corner, &corner_c, strcmp(name, title) ? name : "");
    if (right != title_r) {
        title_r = right;
        set_w(s_stop_title, right - 70);
    }
    set_mq(s_stop_title, &t_c, title);
    set_txt(s_stop_sub, &s_c, sub);
    if (e != err) {   // 停止：白色方块；出错：感叹号
        err = e;
        lv_obj_set_hidden(s_stop_sq, e);
        lv_obj_set_hidden(s_stop_ic, !e);
    }
}

static void anims_off(void)
{
    breath_set(false);
    if (s_ring) lv_anim_delete(s_ring, ring_exec);
    s_ring_to = -1;
}

// 合成「实时控制」：批次之间（分批续传的空档）沿用上一批的标签与进度，不闪「空闲」
static void live_view(mon_view_t *v, const ui_hid_snap_t *h)
{
    static char last_tag[33], src[40], l1[UI_MON_LINE_MAX + 1], l2[UI_MON_LINE_MAX + 1];
    static uint16_t last_done, last_count;
    if (h->batch_on && h->batch_src == 0) {
        snprintf(last_tag, sizeof(last_tag), "%s", h->batch_tag);
        last_done = h->batch_done;
        last_count = h->batch_count;
    } else if (!h->active) {
        last_count = 0;
    }
    snprintf(src, sizeof(src), "%s", last_count && last_tag[0] ? last_tag : L(UI_T20("网络"), "Network"));
    if (last_count) snprintf(l1, sizeof(l1), L(UI_T20("批次 %u/%u"), "Batch %u/%u"), last_done, last_count);
    else if (h->queue) snprintf(l1, sizeof(l1), L(UI_T20("队列 %lu"), "Queue %lu"), (unsigned long)h->queue);
    else snprintf(l1, sizeof(l1), "%s", L(UI_T20("空闲"), "Idle"));
    if (h->armed) snprintf(l2, sizeof(l2), L(UI_T20("租约 %ld s"), "Lease %ld s"), (long)h->armed_left_s);
    else l2[0] = 0;
    v->name = L(UI_T20("实时控制"), "Live control");
    v->mode = "MCP";
    v->source = src;
    v->title = h->active ? L(UI_T24("执行中"), "Active") : h->armed ? L(UI_T24("已解锁"), "Armed") : L(UI_T24("已上锁"), "Disarmed");
    v->line1 = l1;
    v->line2 = l2;
    v->state = UI_MON_RUNNING;
    v->progress = last_count ? (int)(last_done * 100u / last_count) : -1;
    v->live = true;
    v->live_on = h->armed || h->active;
    v->app = false;
}

// 第一次刷新（已登记数据源 = 内核）：把内核主页换进主页槽。别人换过（以后的表盘）就不动
static void home_swap_once(void)
{
    static bool done;
    if (done) return;
    done = true;
    if (ui_view_get(UI_SLOT_HOME) == &ui_view_home) ui_view_set(UI_SLOT_HOME, &ui_view_home_b);
}

// 每个刷新周期（stick_ui.c 在 ui_model_update 之后、ui_model_finish 之前调）：急停事件取这一轮快照里的
static void mon_update(const ui_model_t *m, uint32_t now)
{
    const bool stopped_new = m->hid.stop_new;
    const char *stop_why = m->hid.stop_why;
    if (!s_src) return;
    home_swap_once();
    s_prev = s_h;
    s_src(&s_h);
    const ui_hid_snap_t *h = &s_h;

    ui_mon_status_t st;
    ui_mon_owner_t owner = UI_MON_NONE;
    const bool have = ui_monitor_get(&st, &owner, NULL);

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
    snprintf(s_bar_name, sizeof(s_bar_name), "%s",
             have ? st.name : net || auto_stop ? L(UI_T20("实时控制"), "Live control") : "");
    if (!show) {
        anims_off();
        return;
    }

    static bool stop_hidden = true, main_hidden;
    const bool stop = auto_stop || app_stop;
    if (stop && stop_hidden) ui_anim_enter(s_stop_card, -10, 0);   // 停止面板从上方滑入
    set_hidden(s_stop, &stop_hidden, !stop);
    set_hidden(s_main, &main_hidden, stop);
    if (stop) {
        anims_off();
        draw_stop(&st, app_stop, now);   // 应用说了停止就用它的文字，否则用自动的
        return;
    }

    mon_view_t v;
    if (have) {
        v = (mon_view_t){.name = st.name, .mode = st.mode, .source = st.source, .title = st.title, .line1 = st.line1,
                         .line2 = st.line2, .state = st.state, .progress = st.progress, .app = owner == UI_MON_APP};
    } else {
        live_view(&v, h);
    }
    if (v.progress > 100) v.progress = 100;
    // 排法：运行中、实时控制、HID 在输出（含刚停 ACTIVE_MS 内）用「输出中」，其它（就绪）用「就绪」
    if (m->hid.border) s_out_until = now + ACTIVE_MS;
    const bool out_recent = m->hid.border || (s_out_until && (int32_t)(now - s_out_until) < 0);
    const bool active = !have || st.state == UI_MON_RUNNING || out_recent;
    draw_main(&v, h, m, active, now);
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
