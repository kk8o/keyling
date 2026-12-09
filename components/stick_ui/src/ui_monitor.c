// HID 监视页：主屏上的一层，盖住应用区与主页（docs/interfaces.md 第 8 节「监视页」）。整屏 320×172、不显示状态栏
// （由编排隐藏）。三种界面风格各一套版式（docs/ui-arch.md 第 0.1 节），数据、缓存、显示规则共用，只有搭建与摆放分开：
// build 时按当前主题的 surface 选一组（mon_layout_t：水晶、玻璃 → B；扁平 → A；线描 → C），换风格 destroy 后再按新风格建。
//
// B 柔光版式：一张大玻璃卡片按状态换排法——
//   就绪（样张 out/ui/directions/B2.png，tools/ui_directions.py 的 b2()）：渐变播放圆、大字名字、模式 · line1、分隔线
//     （有进度时换成进度条）、BOOT 键帽 + line2（应用设的就绪状态才带键帽：BOOT 手势归应用）；
//     完成（state done）也用这个排法，播放圆换成成功色（令牌 ok）的对勾圆；A、C 顶行状态字「完成」/ DONE 用成功色；
//   输出中（B3.png，b3()）：进度环与百分比（没有进度时是状态圆 + 键盘 / 鼠标图标）、名字、line1、输入回显
//     （键帽：修饰键 + 最后一个键，后面接 line2 或最近按键；鼠标：机身、主屏缩略图、动作说明）、琥珀「按 BOOT 急停」；
//     HID 在输出时卡片琥珀边。四边琥珀柔光（安全标识）是 ui_border.c 画在 layer_sys 上的，这里不重复；
//   急停面板（out/ui/styles/B/09-stopped.png，tools/ui_styles.py 的 stopped()）：红边卡片、红色停止圆、标题、原因、
//     名字在右上、分隔线下两行说明。
//
// A 极简、C 仪器（无框留白 / 线框读数；字段安排沿用 B 定下的规则，见 ac_draw_main、ac_draw_stop 前的说明）：
//   就绪（A2.png / C2.png，a2() / c2()）：A 顶行状态字、32 号大字、模式 · line1、细分隔线（有进度时是细进度线）、
//     「BOOT」+ line2（按「 · 」拆成左右两半）；C 顶行 READY、细线、32 号大字、MODE / INFO / SRC 三栏读数、细线、
//     [BOOT] + line2；
//   输出中（A3.png / C3.png，a3() / c3()）：顶行状态点 + 状态（HID 在输出时琥珀「正在运行」/「LIVE」）与右边
//     「按 BOOT 停止」/「BOOT = 急停」；line1 里有「数/数」或有进度时是大号步数（A 展示数字、C 等宽 48 号）+ 总数，
//     A 底部白色细进度线、C 百分比 + 48 格分段进度；都没有时大字是标题、下一行是 line1。回显只用文字：
//     A「Ctrl + S」在名字行右边，C「> KEY  Ctrl+S」/「> PTR  L-CLICK」在底行；
//   急停面板：A 红点 + 原因、32 号标题、两行说明、红色细线；C 红点 STOP / ERROR、红线、标题、原因、两行说明。
//   A、C 的安全标识（琥珀细框 / 四角括号）同样由 ui_border.c 画，这里不画。
//
// 线程模型同 stick_ui.c：状态由应用 / 主机经 ui_monitor_set 写进内存（s_mux），输入快照在 LVGL 任务里向 stick_hid 取，
// 只在 LVGL 任务里画（mon_update，每 50 ms）。只更新变了的部件；动画只让小块区域重画。
// 只在内核：stick_hid 登记数据源时经 ui_cover_set 挂进 UI_SLOT_MONITOR，每次刷新顺带让主页槽跟着当前风格（ui_home.c 的
// ui_view_home_a / _b / _c，home_follow_theme）；恢复固件不登记，这个文件、内核主页与展示数字、等宽字库都不链接。
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_timer.h"
#include "ui_priv.h"
#include "ui_view.h"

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

// A 极简（A2、A3）：无框，左边 18–20，右边 300 / 302
#define XA_L        20
#define XA_R        300     // 就绪的右边
#define XA_R3       302     // 输出中、急停的右边
#define XA_ROOM     150     // 顶行右边的字最宽多少
#define XA_DOT_CX   26      // 顶行状态点（样张「● 正在运行」的点）
#define XA_DOT_CY   26
#define XA_DOT_R    6
#define XA_KX       44      // 状态点后的字
#define XA_KICK_B   36      // 就绪：顶行
#define XA_HEAD_X   18
#define XA_HEAD_B   86      // 就绪：32 号大字
#define XA_SUB_B    122
#define XA_RULE_Y   136
#define XA_ROW_B    160
#define XA_K_B      34      // 输出中：顶行
#define XA_NUM_X    14
#define XA_NUM_B    112     // 大号步数（展示数字）与「/ 总数」
#define XA_BIG_B    92      // 没有步数时的 32 号大字
#define XA_NAME_B   142     // 名字行（右边是回显）
#define XA_BAR_Y    154     // 底部细进度线
#define XA_BAR_W    284
#define XA_BAR_H    3
// C 仪器（C2、C3）：线框读数，左边 12 / 14，右边 308 / 306
#define XC_L        12
#define XC_R        308     // 就绪
#define XC_L3       14      // 输出中、急停
#define XC_R3       306
#define XC_ROOM     150
#define XC_HEAD_B   24      // 就绪：标签行、细线
#define XC_RULE_Y   32
#define XC_TITLE_B  72      // 就绪：32 号大字
#define XC_COL_DX   100     // 三栏读数：间距、宽、标签与值的基线
#define XC_COL_W    92
#define XC_COL_KB   100
#define XC_COL_VB   124
#define XC_RULE2_Y  134
#define XC_ROW_B    160
#define XC_HINT_X   90      // [BOOT] 后面的提示
#define XC_DOT_CX   20      // 输出中、急停：顶行状态点（样张「● LIVE」）
#define XC_DOT_CY   20
#define XC_DOT_R    5
#define XC_KX       38
#define XC_K_B      26
#define XC_K_RULE_Y 34
#define XC_NAME_B   62      // 名字（24 号）
#define XC_NUM_B    112     // 等宽 48 号步数、「/总数」、百分比
#define XC_SUB_B    100     // 没有步数时的 line1
#define XC_SEG_N    48      // 分段进度：48 格，每格 4 px、间隔 2 px，在 14–306 里居中
#define XC_SEG_W    4
#define XC_SEG_GAP  2
#define XC_SEG_X    (XC_L3 + (XC_R3 - XC_L3 - (XC_SEG_N * (XC_SEG_W + XC_SEG_GAP) - XC_SEG_GAP)) / 2)
#define XC_SEG_Y    124
#define XC_SEG_H    9
#define XC_ECHO_B   158     // 回显行
#define XC_S_TITLE_B 70     // 急停：标题、原因、两行说明
#define XC_S_WHY_B  98
#define XC_S_L1_B   124
#define XC_S_L2_B   160

// ---------- 状态（应用 / 主机写，LVGL 任务读） ----------
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static ui_mon_status_t s_st;
static ui_mon_owner_t s_owner;
static int64_t s_expire_us;          // 0 = 不过期
static uint32_t s_st_seq;

static bool s_cut;                   // 状态被清掉或过期了、显示还没跟上：不留 LINGER_MS，ui_monitor_visible 立即按没有算
static volatile bool s_keep;         // 上一轮刷新时有状态以外要显示的理由（实时控制、急停面板）；LVGL 任务写

static ui_hid_source_t s_src;

// 「完成」（UI_MON_DONE）：任务做完，用成功色画，不是停止面板

static const char *const s_state_names[] = {"ready", "running", "stopped", "error", "done"};
#define N_STATES ((int)(sizeof(s_state_names) / sizeof(s_state_names[0])))

const char *ui_mon_state_name(ui_mon_state_t s) { return (unsigned)s < N_STATES ? s_state_names[s] : "ready"; }

bool ui_mon_state_parse(const char *name, ui_mon_state_t *out)
{
    for (int i = 0; name && i < N_STATES; i++) {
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
    s_cut = false;
    taskEXIT_CRITICAL(&s_mux);
    ui_activity();
}

// 清掉或过期：不再留 LINGER_MS（那是给网络批次之间不闪用的），下一轮刷新立即收起；
// 收起之前 ui_monitor_visible 已按收起算（除非还有别的理由要显示：网络来源解锁 / 批次、急停面板）
void ui_monitor_clear(ui_mon_owner_t owner)
{
    taskENTER_CRITICAL(&s_mux);
    if (s_owner != UI_MON_NONE && (owner == UI_MON_NONE || owner == s_owner)) {
        s_owner = UI_MON_NONE;
        s_st_seq++;
        s_cut = true;
    }
    taskEXIT_CRITICAL(&s_mux);
}

// 持 s_mux：过期就清（同 ui_monitor_clear）
static bool status_live_locked(void)
{
    if (s_owner == UI_MON_NONE) return false;
    if (s_expire_us && esp_timer_get_time() >= s_expire_us) {
        s_owner = UI_MON_NONE;
        s_st_seq++;
        s_cut = true;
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
static lv_obj_t *s_r_play, *s_r_tri, *s_r_check;   // B 就绪的圆：播放三角（就绪），完成时换成绿色对勾
// 输出中
static lv_obj_t *s_act, *s_ring, *s_pct, *s_medal, *s_medal_ic, *s_halo, *s_ball, *s_a_head, *s_a_sub, *s_a_bot;
// 回显：键盘（四个修饰键帽 + 最后一个键）与鼠标
static lv_obj_t *s_kb, *s_mcap[4], *s_kcap, *s_tail;
static lv_obj_t *s_ms, *s_m_l, *s_m_r, *s_m_wheel, *s_thumb, *s_dot, *s_trail, *s_arrow, *s_m_txt;
// 急停面板
static lv_obj_t *s_stop, *s_stop_card, *s_stop_sq, *s_stop_ic, *s_stop_title, *s_stop_corner, *s_stop_sub, *s_stop_l1,
    *s_stop_l2;

// A、C：与 B 同职的对象沿用上面的指针（s_rdy s_act s_stop s_stop_card s_corner s_r_head s_r_sub s_r_rule s_r_boot
// s_r_hint s_a_head s_a_sub s_a_bot s_pct s_stop_title s_stop_corner s_stop_sub s_stop_l1 s_stop_l2），下面是多出来的
static lv_obj_t *s_r_kick, *s_r_fill, *s_r_hint2, *s_col[3];                       // 就绪：顶行字、进度、右半提示、C 三栏
static lv_obj_t *s_k_dot, *s_k_txt, *s_k_right, *s_num, *s_tot, *s_big, *s_echo;   // 输出中：顶行、步数、回显
static lv_obj_t *s_bar, *s_bar_fill, *s_segs;                                      // A 细进度线、C 分段进度（48 个子对象）
static lv_obj_t *s_stop_dot, *s_stop_tag;                                          // 急停：顶行红点与字
static char s_style = 'b';       // 当前这套对象是哪种版式：'a' 'b' 'c'（build 时按主题的 surface 定）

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

// 单行标签，按基线摆；w > 0 时定宽。text_f 用指定字体（展示数字、等宽）。
// 主屏上的单行字放不下一律循环滚动、不加省略号（站长 12-02）：都设成跑马灯（ui_label_marquee），改字一律走
// ui_marquee_text（按字宽算时长）；放得下就不动。宽度随字的标签（w = 0）也设成跑马灯，以后定了宽照样会滚
static lv_obj_t *text_f(lv_obj_t *p, const lv_font_t *f, lv_color_t c, int x, int base, int w)
{
    lv_obj_t *l = ui_label(p, f, c, "");
    if (w > 0) lv_obj_set_width(l, w);
    ui_label_marquee(l);
    ui_label_lines(l, 1);
    ui_label_base(l, x, base);
    return l;
}

static lv_obj_t *text(lv_obj_t *p, int size, lv_color_t c, int x, int base, int w)
{
    return text_f(p, ui_font(size), c, x, base, w);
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
    // 渐变播放圆（冰蓝 → 靛紫，同官网按钮）；完成时换成成功色（令牌 ok）的圆 + 对勾（draw_main 换）
    s_r_play = box(s_rdy, 52 - 24, 58 - 24, 48, 48, UI_C_ACCENT, LV_RADIUS_CIRCLE);
    lv_obj_set_style_bg_grad_color(s_r_play, UI_C_ACCENT2, 0);
    lv_obj_set_style_bg_grad_dir(s_r_play, LV_GRAD_DIR_VER, 0);
    s_r_tri = ui_label(s_r_play, ui_font(UI_FONT_BODY), lv_color_white(), LV_SYMBOL_PLAY);
    lv_obj_align(s_r_tri, LV_ALIGN_CENTER, 2, 0);   // 三角形重心偏左，往右挪一点看着才居中
    s_r_check = ui_icon(s_r_play, UI_IC_CHECK, 24, lv_color_white());
    lv_obj_center(s_r_check);
    lv_obj_set_hidden(s_r_check, true);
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

// B 的整套对象（s_root、s_main 已建好）
static void b_build(void)
{
    s_card = ui_crystal(s_main, CARD_X, CARD_Y, CARD_W, CARD_H, CARD_R, UI_C_CARD, UI_XTL_SOFT);
    s_corner = text(s_main, UI_FONT_SMALL, UI_C_T3, IN_R - CORNER_MAX, CORNER_B, CORNER_MAX);
    lv_obj_set_style_text_align(s_corner, LV_TEXT_ALIGN_RIGHT, 0);
    build_ready();
    build_active();
    build_stop();
    lv_obj_set_hidden(s_act, true);
    lv_obj_set_hidden(s_ms, true);
}

// ---------- 小工具：只在变了时改 ----------
typedef struct {
    char s[UI_MON_LINE_MAX + 16];
} txt_cache_t;

static bool set_txt(lv_obj_t *l, txt_cache_t *c, const char *t)
{
    if (strcmp(c->s, t) == 0) return false;
    snprintf(c->s, sizeof(c->s), "%s", t);
    ui_marquee_text(l, t);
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

// 截止时刻还没到就为真；到了就清零。不清零的话约 24.8 天（2^31 ms）后有符号差翻回负数，旧的停止面板等会复活
static bool live_until(uint32_t *until, uint32_t now)
{
    if (*until && (int32_t)(now - *until) >= 0) *until = 0;
    return *until != 0;
}
static uint32_t deadline(uint32_t now, uint32_t ms)   // 0 留给「没有」
{
    const uint32_t u = now + ms;
    return u ? u : 1;
}

static bool held(const ui_hid_snap_t *h, uint8_t code)
{
    for (int i = 0; i < h->nkeys; i++)
        if (h->keys[i] == code) return true;
    return false;
}

// 用「 · 」把几段连起来：必需段总放（放不下靠跑马灯滚动），可选段放得下 room 才加、已经出现过的不加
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
static uint32_t s_want_until, s_stop_until, s_stop_at, s_out_until;   // 毫秒时刻，0 = 没有；过期即清零（live_until）
static char s_stop_why[16];
static char s_bar_name[UI_MON_NAME_MAX + 1];

// 鼠标缩略图的状态
static lv_point_precise_t s_trail_pts[TRAIL_N];
static int s_trail_n;
static uint32_t s_trail_seq;
static float s_vx, s_vy;

// 「只在变了时改」的缓存：都对着当前这套对象，build（第一次显示、换主题后再显示）时整体复位成 cache_reset 的样子，
// 新对象才会被刷新。初值对应 build 刚建好时对象的样子（藏着的部件记成 hidden = true）
static struct {
    // draw_keys：键帽字、尾巴字与颜色、修饰键帽亮暗、排过的内容
    txt_cache_t kcap_c, tail_c;
    uint32_t tail_col, mod_look[4];
    int shown_code, shown_mods, cap_state;
    int32_t tail_x;
    bool tail_hidden;
    // draw_mouse
    uint32_t c_l, c_r, c_w, m_txt_col;
    txt_cache_t m_txt_c;
    bool m_dot_hidden, trail_hidden, arrow_hidden;
    // corner_set：右上角字宽
    int32_t w_main, w_stop;
    // draw_main
    txt_cache_t corner_c, rh_c, rhint_c, ah_c, abot_c, pct_c;
    uint32_t ah_col, abot_col, medal_col, sub_key;
    int layout, rim, boot_on, medal_ic, r_done;   // r_done：就绪的圆画成完成（0 = 播放，建好时的样子）
    int32_t head_r, head_x;
    bool rule_hidden, tube_hidden, ring_hidden, pct_hidden, medal_hidden, a_dot_hidden, kb_hidden, ms_hidden;
    // draw_stop
    txt_cache_t st_t_c, st_s_c, st_l1_c, st_l2_c, st_corner_c;
    int32_t title_r;
    int err;
    // mon_update：停止面板与主卡片谁在显示（三种版式共用）
    bool stop_hidden, main_hidden;
} s_mc;

// A、C 的「只在变了时改」：文字按指纹记（0 = 还没设过），省内部内存。-2 = 还没设过的数值
static struct {
    uint32_t r_kick, r_kick_col, corner, r_head, r_sub, r_hint, col[3];
    int r_pct;
    uint32_t k_txt, k_right, k_col, k_dot, num, tot, big, big_col, a_head, a_head_col, a_sub, echo, echo_col, a_bot, pct;
    int mode, bar_pct, seg_on;
    int32_t corner_w, k_right_w, echo_w, a_bot_w, st_corner_w, name_res;
    uint32_t st_tag, st_corner, st_title, st_sub, st_l1, st_l2;
} s_ac;

static void cache_reset(void)
{
    memset(&s_mc, 0, sizeof(s_mc));
    s_mc.shown_code = s_mc.shown_mods = s_mc.cap_state = -1;
    s_mc.tail_x = A_X;
    s_mc.m_dot_hidden = true;
    s_mc.w_main = s_mc.w_stop = -1;
    s_mc.layout = s_mc.rim = s_mc.boot_on = s_mc.medal_ic = -1;
    s_mc.head_r = s_mc.head_x = -1;
    s_mc.tube_hidden = s_mc.medal_hidden = s_mc.a_dot_hidden = s_mc.ms_hidden = true;
    s_mc.title_r = s_mc.err = -1;
    s_mc.stop_hidden = true;
    memset(&s_ac, 0, sizeof(s_ac));
    s_ac.r_pct = s_ac.mode = s_ac.bar_pct = -2;   // seg_on 0：分段建好时全暗
    s_ac.echo_w = s_ac.st_corner_w = s_ac.name_res = -1;
    // 文件里其它跟着对象走的状态
    s_press = 0;
    s_ring_to = -1;
    s_breath = false;
    s_trail_n = 0;
    s_trail_seq = 0;
}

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
    if (strcmp(why, "idle") == 0) return L(UI_T20("主机无响应"), "Host");
    if (strcmp(why, "usb") == 0) return L(UI_T20("USB 断开"), "USB");
    return why[0] ? why : L(UI_T20("已急停"), "Stopped");
}

static const char *state_word(ui_mon_state_t s)
{
    if (s == UI_MON_DONE) return L("完成", "Done");   // 不标字号（同下）
    switch (s) {
    case UI_MON_RUNNING: return L("运行中", "Running");   // A 的 32 号大字位会放它（没有标题、名字时），不标字号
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

// 键盘回显：修饰键帽（按住或刚点按时冰蓝）+ 最后一个键（按下冰蓝、下沉，松开回弹）；后面接 alt（输出中的 line2）或最近按键。
// hint：还没按过键时放「等待按键」占位——只给实时控制（这页就是在等主机发键）；应用 / 主机设的状态留空，
// 免得像是它的 line2（12-02 MCP 实测：没给 line2 的进度页显示「等待按键」，误导）
static void draw_keys(const ui_hid_snap_t *h, uint32_t now, const char *alt, bool hint)
{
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
    if (code != s_mc.shown_code || show != s_mc.shown_mods) {
        s_mc.shown_code = code;
        s_mc.shown_mods = show;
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
            set_txt(lv_obj_get_child(s_kcap, 0), &s_mc.kcap_c, lbl);
            lv_obj_set_width(s_kcap, kw);
            lv_obj_set_x(s_kcap, x);
            x += kw + CAP_GAP;
        }
        s_mc.tail_x = x > A_X ? x + 10 - CAP_GAP : A_X;
        lv_obj_set_x(s_tail, s_mc.tail_x);
        set_w(s_tail, IN_R - s_mc.tail_x);
    }
    for (int i = 0; i < 4; i++) {
        const int on = (lit >> i) & 1;
        if (s_mc.mod_look[i] == (uint32_t)on + 1) continue;
        s_mc.mod_look[i] = (uint32_t)on + 1;
        cap_look(s_mcap[i], on ? 255 : 0);
    }

    // 最后一个键：按下立即到位，松开回弹
    const int pressed = code && (flash || held(h, code)) ? 1 : 0;
    if (pressed != s_mc.cap_state) {
        s_mc.cap_state = pressed;
        lv_anim_delete(s_kcap, cap_press);
        if (pressed || s_press == 0) {
            s_press = -1;   // 强制重画（键帽可能刚换了字）
            cap_press(s_kcap, pressed ? 255 : 0);
        } else {
            ui_anim_go(s_kcap, cap_press, s_press, 0, KEY_RELEASE_MS, lv_anim_path_ease_out, NULL);
        }
    }

    // 尾巴：输出中的 line2，或最近按键（还没按过键时：实时控制「等待按键」，其它留空）
    const int32_t room = IN_R - s_mc.tail_x;
    set_hidden(s_tail, &s_mc.tail_hidden, room < 24);
    char line[128];
    if (alt && alt[0]) snprintf(line, sizeof(line), "%s", alt);
    else if (h->gamepad) snprintf(line, sizeof(line), "%s", L(UI_T20("手柄模式"), "Gamepad mode"));   // 键盘回显不适用（12-09）
    else if (!h->nrecent) snprintf(line, sizeof(line), "%s", hint ? L(UI_T20("等待按键"), "No keys yet") : "");
    else ticker(h, line, sizeof(line), room);
    set_txt(s_tail, &s_mc.tail_c, line);
    set_txt_color(s_tail, &s_mc.tail_col, h->nrecent && !(alt && alt[0]) ? UI_C_T2 : UI_C_T3);
}

// 鼠标正在做什么（三种版式的动作说明共用）
typedef enum { MA_NONE, MA_DRAG, MA_LEFT, MA_RIGHT, MA_MID, MA_SIDE, MA_WHEEL_UP, MA_WHEEL_DOWN, MA_ABS, MA_MOVE } mouse_act_t;

static mouse_act_t mouse_act(const ui_hid_snap_t *h, uint32_t now)
{
    const uint8_t btn = h->btn | (recent(h->btn_ms, now, FLASH_MS) ? h->btn_last : 0);
    const bool moving = recent(h->rel_ms, now, RECENT_MS) || recent(h->abs_ms, now, RECENT_MS);
    if (h->btn && moving) return MA_DRAG;
    if (btn & 0x01) return MA_LEFT;
    if (btn & 0x02) return MA_RIGHT;
    if (btn & 0x04) return MA_MID;
    if (btn & 0x18) return MA_SIDE;
    if (recent(h->wheel_ms, now, RECENT_MS)) return h->wheel_sum >= s_prev.wheel_sum ? MA_WHEEL_UP : MA_WHEEL_DOWN;
    if (recent(h->abs_ms, now, RECENT_MS)) return MA_ABS;
    if (recent(h->rel_ms, now, RECENT_MS)) return MA_MOVE;
    return MA_NONE;
}

// B、A 的说明（中英）
static const char *mouse_act_text(mouse_act_t a)
{
    switch (a) {
    case MA_DRAG: return L(UI_T20("拖动中"), "Dragging");
    case MA_LEFT: return L(UI_T20("左键"), "Left click");
    case MA_RIGHT: return L(UI_T20("右键"), "Right click");
    case MA_MID: return L(UI_T20("中键"), "Middle click");
    case MA_SIDE: return L(UI_T20("侧键"), "Side click");
    case MA_WHEEL_UP: return L(UI_T20("滚轮 上"), "Wheel up");
    case MA_WHEEL_DOWN: return L(UI_T20("滚轮 下"), "Wheel down");
    case MA_ABS: return L(UI_T20("绝对定位"), "Absolute");
    case MA_MOVE: return L(UI_T20("移动"), "Moving");
    default: return "";
    }
}

// 最后一个输入是鼠标（不是键盘）
static bool mouse_last(const ui_hid_snap_t *h)
{
    uint32_t ms = h->btn_ms;
    if (h->wheel_ms > ms) ms = h->wheel_ms;
    if (h->rel_ms > ms) ms = h->rel_ms;
    if (h->abs_ms > ms) ms = h->abs_ms;
    return ms > h->key_ms;
}

static void draw_mouse(const ui_hid_snap_t *h, uint32_t now, const char *alt)
{
    const uint8_t btn = h->btn | (recent(h->btn_ms, now, FLASH_MS) ? h->btn_last : 0);
    set_fill(s_m_l, &s_mc.c_l, (btn & 0x01) ? UI_C_ACCENT : lv_color_white(), (btn & 0x01) ? LV_OPA_COVER : 50);
    set_fill(s_m_r, &s_mc.c_r, (btn & 0x02) ? UI_C_ACCENT : lv_color_white(), (btn & 0x02) ? LV_OPA_COVER : 50);
    const bool wheel = recent(h->wheel_ms, now, RECENT_MS);
    const bool w_on = wheel || (btn & 0x04);
    set_fill(s_m_wheel, &s_mc.c_w, w_on ? UI_C_AMBER : lv_color_white(), w_on ? LV_OPA_COVER : 70);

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
        set_hidden(s_dot, &s_mc.m_dot_hidden, false);
        set_hidden(s_trail, &s_mc.trail_hidden, s_trail_n < 2);
        set_hidden(s_arrow, &s_mc.arrow_hidden, true);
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
        set_hidden(s_arrow, &s_mc.arrow_hidden, !show);
        set_hidden(s_dot, &s_mc.m_dot_hidden, !show);
        set_hidden(s_trail, &s_mc.trail_hidden, true);
    }

    const char *t = mouse_act_text(mouse_act(h, now));
    const bool act = t[0];
    if (!act && alt) t = alt;   // 没在动作时显示输出中的 line2
    set_txt(s_m_txt, &s_mc.m_txt_c, t);
    set_txt_color(s_m_txt, &s_mc.m_txt_col, act ? UI_C_T2 : UI_C_T3);
}

// 卡片右上角小字与标题宽度：有右上角字时标题让开
static int32_t corner_set(lv_obj_t *l, txt_cache_t *c, const char *t)
{
    int32_t *w = l == s_corner ? &s_mc.w_main : &s_mc.w_stop;
    if (set_txt(l, c, t) || *w < 0) *w = t[0] ? LV_MIN(ui_text_w(t, UI_FONT_SMALL), CORNER_MAX) : 0;
    return *w ? IN_R - *w - 10 : IN_R;
}

static void draw_main(const mon_view_t *v, const ui_hid_snap_t *h, const ui_model_t *m, bool active, uint32_t now)
{
    if (s_mc.layout != (int)active) {
        s_mc.layout = active;
        lv_obj_set_hidden(s_rdy, active);
        lv_obj_set_hidden(s_act, !active);
        s_mc.head_r = -1;
        s_mc.sub_key = 0;   // 副标题按新排法重拼
    }
    // HID 在输出：卡片琥珀边（四边柔光由 ui_border.c 画）
    const int r = m->hid.border ? 1 : 0;
    if (r != s_mc.rim) {
        s_mc.rim = r;
        if (r) ui_crystal_set_rim(s_card, UI_C_AMBER, 90);
        else ui_crystal_set_rim(s_card, lv_color_white(), ui_theme()->glass_rim);
    }

    const char *head = v->title[0] ? v->title : v->name[0] ? v->name : state_word(v->state);
    // 右上角：标题不是名字时放名字，否则（输出中排法）放模式
    const bool name_corner = v->name[0] && strcmp(head, v->name) != 0;
    const char *corner = name_corner ? v->name : active ? v->mode : "";
    const int32_t right = corner_set(s_corner, &s_mc.corner_c, corner);

    // 副标题：就绪 = 模式 · line1（· 来源 · 状态，放得下才加）；输出中 = （模式 ·）line1（· 来源）
    // 状态字也算进指纹：就绪 → 完成时名字不变，副标题里的状态字也要换
    const char *in[] = {v->mode, v->line1, v->source, head, state_word(v->state), ui_lang() == UI_LANG_EN ? "en" : "zh"};
    const uint32_t key = hash_strs(in, 6) | 1u;   // 0 留给「要重拼」
    char sub[SUB_MAX];
    const bool sub_changed = key != s_mc.sub_key;
    if (sub_changed) {
        s_mc.sub_key = key;
        const char *word = state_word(v->state);
        const piece_t rp[] = {{v->mode, false}, {v->line1, false}, {v->source, true}, {strcmp(head, word) ? word : "", true}};
        const piece_t ap[] = {{corner == v->mode ? "" : v->mode, false}, {v->line1, false}, {v->source, true}};
        if (active) join_fit(sub, sizeof(sub), ap, 3, IN_R - A_X);
        else join_fit(sub, sizeof(sub), rp, 4, IN_R - R_SUB_X);
    }

    if (!active) {
        // 就绪（B2）；完成也用这个排法，圆换成成功色（令牌 ok）+ 对勾
        const int done = v->state == UI_MON_DONE;
        if (done != s_mc.r_done) {
            s_mc.r_done = done;
            lv_obj_set_style_bg_color(s_r_play, done ? UI_C_OK : UI_C_ACCENT, 0);
            lv_obj_set_style_bg_grad_dir(s_r_play, done ? LV_GRAD_DIR_NONE : LV_GRAD_DIR_VER, 0);
            lv_obj_set_hidden(s_r_tri, done);
            lv_obj_set_hidden(s_r_check, !done);
        }
        if (right != s_mc.head_r) {
            s_mc.head_r = right;
            set_w(s_r_head, right - R_HEAD_X);
        }
        set_mq(s_r_head, &s_mc.rh_c, head);
        if (sub_changed) ui_marquee_text(s_r_sub, sub);
        set_hidden(s_r_rule, &s_mc.rule_hidden, v->progress >= 0);
        set_hidden(s_r_tube, &s_mc.tube_hidden, v->progress < 0);
        ui_tube_set(s_r_tube, v->progress, true);
        // 应用设的就绪状态：BOOT 键帽 + line2（BOOT 手势归应用）；其它只有 line2
        const int b = v->app && v->line2[0] ? 1 : 0;
        if (b != s_mc.boot_on) {
            s_mc.boot_on = b;
            lv_obj_set_hidden(s_r_boot, !b);
            const int32_t x = b ? R_ROW_X + s_boot_w + 10 : R_ROW_X;
            lv_obj_set_x(s_r_hint, x);
            set_w(s_r_hint, IN_R - x);
        }
        set_txt(s_r_hint, &s_mc.rhint_c, v->line2);
        breath_set(false);
        return;
    }

    // 输出中（B3）：进度环 + 百分比，没有进度时状态圆 + 键盘 / 鼠标图标
    const bool prog = v->progress >= 0;
    set_hidden(s_ring, &s_mc.ring_hidden, !prog);
    set_hidden(s_pct, &s_mc.pct_hidden, !prog);
    set_hidden(s_medal, &s_mc.medal_hidden, prog);
    if (prog) {
        ring_set(v->progress);
        char pct[8];
        snprintf(pct, sizeof(pct), "%d%%", v->progress);
        set_txt(s_pct, &s_mc.pct_c, pct);
    } else {
        lv_anim_delete(s_ring, ring_exec);
        s_ring_to = -1;
    }
    const bool mouse = mouse_last(h);
    if (!prog) {
        const lv_color_t c = v->live ? (v->live_on ? UI_C_AMBER : UI_C_T3)
                             : v->state == UI_MON_RUNNING || v->state == UI_MON_DONE ? UI_C_OK : UI_C_T2;
        const uint32_t cu = lv_color_to_u32(c);
        if (cu != s_mc.medal_col) {
            s_mc.medal_col = cu;
            lv_obj_set_style_bg_color(s_medal, c, 0);
            lv_obj_set_style_border_color(s_medal, c, 0);
            s_mc.medal_ic = -1;
        }
        const ui_icon_t mic = h->gamepad ? UI_IC_GAMEPAD : mouse ? UI_IC_MOUSE : UI_IC_KEYBOARD;   // 手柄模式只画手柄
        if (s_mc.medal_ic != (int)mic) {
            s_mc.medal_ic = mic;
            ui_icon_set(s_medal_ic, mic, ui_mix(c, lv_color_white(), 120));
        }
    }

    // 运行中：标题前呼吸的绿点；实时控制的标题琥珀（解锁、执行中）或灰（已上锁）
    const bool running = !v->live && v->state == UI_MON_RUNNING;
    if (s_mc.a_dot_hidden == running) {
        s_mc.a_dot_hidden = !running;
        lv_obj_set_hidden(s_halo, s_mc.a_dot_hidden);
        lv_obj_set_hidden(s_ball, s_mc.a_dot_hidden);
    }
    breath_set(running);
    const int32_t hx = running ? A_DOT_X : A_HEAD_X;
    if (hx != s_mc.head_x || right != s_mc.head_r) {
        s_mc.head_x = hx;
        s_mc.head_r = right;
        lv_obj_set_x(s_a_head, hx);
        set_w(s_a_head, right - hx);
    }
    set_mq(s_a_head, &s_mc.ah_c, head);
    set_txt_color(s_a_head, &s_mc.ah_col, v->live ? (v->live_on ? UI_C_AMBER : UI_C_T2) : UI_C_T1);
    if (sub_changed) ui_marquee_text(s_a_sub, sub);

    // 回显：键盘或鼠标，跟着最近的输入。HID 在输出时底行是「按 BOOT 急停」，line2 挪到回显后面
    const bool out = m->hid.border;
    const char *alt = out ? v->line2 : "";
    set_hidden(s_kb, &s_mc.kb_hidden, mouse);
    set_hidden(s_ms, &s_mc.ms_hidden, !mouse);
    if (mouse) draw_mouse(h, now, alt);
    else draw_keys(h, now, alt, v->live);
    // 底行放不下（英文「Press BOOT to stop」）就往左伸到进度环下面（环底在 y=124，字顶约 133，不碰）
    if (set_txt(s_a_bot, &s_mc.abot_c, out ? L(UI_T20("按 BOOT 急停"), "Press BOOT to stop") : v->line2)) {
        const int32_t x = LV_MAX(RING_CX - RING_R, LV_MIN(A_X, IN_R - ui_text_w(s_mc.abot_c.s, UI_FONT_SMALL)));
        lv_obj_set_x(s_a_bot, x);
        set_w(s_a_bot, IN_R - x);
    }
    set_txt_color(s_a_bot, &s_mc.abot_col, out ? UI_C_AMBER : UI_C_T2);
}

// 停止面板的字（三种版式共用）：应用说了停止就用它的文字，否则用自动的
typedef struct {
    const char *title, *corner, *l1, *l2;
    char sub[64];   // 原因（30 秒内的急停）：「BOOT 急停 · 键已松开」
    int err;        // 应用报的是出错
} stop_txt_t;

static void stop_texts(const ui_mon_status_t *st, bool app_stop, uint32_t now, stop_txt_t *t)
{
    const bool why_recent = s_stop_at != 0;   // 过了 STOP_REASON_MS 由 mon_update 清零
    t->sub[0] = 0;
    if (why_recent) snprintf(t->sub, sizeof(t->sub), L(UI_T20("%s · 键已松开"), "%s · Keys released"), stop_reason(s_stop_why));
    const char *stopped = L("已停止", "Stopped");
    t->title = stopped;
    t->err = app_stop && st->state == UI_MON_ERROR;
    if (app_stop) {
        t->title = st->title[0] ? st->title : t->err ? L("出错", "Error") : stopped;
        t->l1 = st->line1;
        t->l2 = st->line2;
    } else {
        t->l1 = L(UI_T20("队列已清空"), "Queue cleared");
        t->l2 = strcmp(s_stop_why, "lease") == 0  ? L(UI_T20("主机没有续租约"), "Host didn't renew lease")
                : strcmp(s_stop_why, "idle") == 0 ? L(UI_T20("按着键 30 秒没有新动作"), "Keys held 30 s with no new action")
                                                  : "";
    }
    // 名字（宏名；网络来源是「实时控制」），和标题一样就不放
    t->corner = strcmp(s_bar_name, t->title) ? s_bar_name : "";
}

static void draw_stop(const ui_mon_status_t *st, bool app_stop, uint32_t now)
{
    stop_txt_t t;
    stop_texts(st, app_stop, now, &t);
    const int e = t.err;
    set_txt(s_stop_l1, &s_mc.st_l1_c, t.l1);
    set_txt(s_stop_l2, &s_mc.st_l2_c, t.l2);
    // 右上角放名字
    const int32_t right = corner_set(s_stop_corner, &s_mc.st_corner_c, t.corner);
    if (right != s_mc.title_r) {
        s_mc.title_r = right;
        set_w(s_stop_title, right - 70);
    }
    set_mq(s_stop_title, &s_mc.st_t_c, t.title);
    set_txt(s_stop_sub, &s_mc.st_s_c, t.sub);
    if (e != s_mc.err) {   // 停止：白色方块；出错：感叹号
        s_mc.err = e;
        lv_obj_set_hidden(s_stop_sq, e);
        lv_obj_set_hidden(s_stop_ic, !e);
    }
}

// ======================= A 极简、C 仪器 =======================
// 字段安排沿用 B（上面 draw_main 的说明）：大字 = title，没有用 name，再没有用状态；名字和大字不同时放在一边（就绪的顶行右边、
// 急停的顶行右边）；HID 在输出时顶行是琥珀的状态与「按 BOOT 停止」，line2 让到回显旁边。A、C 之间只差摆法与字体：
// A 全用正文字体；C 的标签、数字、回显用等宽（只含 ASCII），带中文的字段（名字、line1、line2、来源）自动换回正文字体。

static bool is_ascii(const char *s)
{
    for (; *s; s++)
        if ((uint8_t)*s >= 0x80) return false;
    return true;
}

// C 的字段按内容选字体：纯 ASCII 用等宽（字号取 20 / 24 / 48），带中文用正文字体（等宽字库没有中文）
static const lv_font_t *c_font(int size, const char *s) { return is_ascii(s) ? ui_font_mono(size) : ui_font(size); }

static int32_t font_w(const char *s, const lv_font_t *f, int32_t track)
{
    lv_point_t p;
    lv_text_get_size(&p, s, f, track, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

static int32_t label_w(lv_obj_t *l, const char *s) { return font_w(s, lv_obj_get_style_text_font(l, 0), 0); }

// 换字体、按原来的基线重摆（ui_label_base 摆的；位置读样式值，不等布局刷新）
static void font_fit(lv_obj_t *l, int size, const char *t)
{
    const lv_font_t *f = c_font(size, t), *old = lv_obj_get_style_text_font(l, 0);
    if (f == old) return;
    const int32_t base = lv_obj_get_style_y(l, 0) + lv_font_get_line_height(old) - old->base_line;
    lv_obj_set_style_text_font(l, f, 0);
    ui_label_lines(l, 1);
    ui_label_base(l, lv_obj_get_style_x(l, 0), base);
}

static uint32_t key_of(const char *t) { return hash_strs(&t, 1) | 1u; }

// 改字（按指纹比，不用再存一份长文字）；csize > 0 时按内容换字体（C）。改了返回 true
static bool ac_set(lv_obj_t *l, uint32_t *key, const char *t, int csize)
{
    const uint32_t k = key_of(t);
    if (*key == k) return false;
    *key = k;
    if (csize > 0) font_fit(l, csize, t);
    ui_marquee_text(l, t);
    return true;
}

// 右对齐到 right 的单行字：宽度随字、最宽 room（放不下循环滚动）；*w 记下现在的宽（空字 0）
static bool ac_right(lv_obj_t *l, uint32_t *key, const char *t, int csize, int32_t right, int32_t room, int32_t *w)
{
    if (!ac_set(l, key, t, csize)) return false;
    *w = t[0] ? LV_MIN(label_w(l, t) + 1, room) : 0;
    set_w(l, LV_MAX(*w, 1));
    lv_obj_set_x(l, right - *w);
    return true;
}

static void ac_mq(lv_obj_t *l, uint32_t *key, const char *t)   // 跑马灯标签
{
    const uint32_t k = key_of(t);
    if (*key == k) return;
    *key = k;
    ui_marquee_text(l, t);
}

static lv_obj_t *full_box(lv_obj_t *p)
{
    lv_obj_t *o = ui_box(p);
    lv_obj_set_size(o, UI_W, UI_H);
    return o;
}

static lv_obj_t *round_dot(lv_obj_t *p, int cx, int cy, int r, lv_color_t c)
{
    return box(p, cx - r, cy - r, 2 * r, 2 * r, c, LV_RADIUS_CIRCLE);
}

// 右对齐的单行字（宽度、位置由 ac_right 定）
static lv_obj_t *text_r(lv_obj_t *p, const lv_font_t *f, lv_color_t c, int right, int base)
{
    return text_f(p, f, c, right - 1, base, 1);
}

static lv_color_t seg_dim(void) { return ui_mix(UI_C_T3, UI_C_BG_BOT, 90); }   // 分段进度的暗格（同 C 主页的秒刻度）

// line1 里最后一个「数/数」（「第 12/271 步」「第 3 轮 · 第 12/271 步」「批次 3/5」）：输出中的大号步数
static bool frac_parse(const char *s, unsigned *n, unsigned *d)
{
    bool ok = false;
    for (const char *p = strchr(s, '/'); p; p = strchr(p + 1, '/')) {
        const char *ae = p;
        while (ae > s && ae[-1] == ' ') ae--;
        const char *a = ae;
        while (a > s && a[-1] >= '0' && a[-1] <= '9') a--;
        const char *b = p + 1;
        while (*b == ' ') b++;
        const char *be = b;
        while (*be >= '0' && *be <= '9') be++;
        if (a == ae || b == be || ae - a > 6 || be - b > 6) continue;
        *n = (unsigned)strtoul(a, NULL, 10);
        *d = (unsigned)strtoul(b, NULL, 10);
        ok = true;
    }
    return ok;
}

// line1 末尾的「 · 来源」去掉（C 就绪的 INFO 栏：来源单独一栏）
static void strip_src(const char *line1, const char *src, char *out, size_t n)
{
    static const char sep[] = " · ";
    snprintf(out, n, "%s", line1);
    const size_t a = strlen(out), b = strlen(src), k = sizeof(sep) - 1;
    if (b && a > b + k && strcmp(out + a - b, src) == 0 && strncmp(out + a - b - k, sep, k) == 0) out[a - b - k] = 0;
}

// 回显（A、C 只用文字）：最后一个键连同它带的与正在按住的修饰键（A「Ctrl + S」，C「> KEY  Ctrl+S」）；
// 最后的输入是鼠标时是动作说明（C 用英文短词）。lit = 正按着 / 正在动作（字亮一档）
// hint：还没按过键时 C 放「> KEY  --」占位，只给实时控制（同 B 的 draw_keys）；应用 / 主机设的状态留空
static void echo_text(const ui_hid_snap_t *h, uint32_t now, bool c, bool hint, char *out, size_t n, bool *lit)
{
    static const char *const ptr[] = {"--", "DRAG", "L-CLICK", "R-CLICK", "M-CLICK", "SIDE", "WHEEL +", "WHEEL -", "ABS", "MOVE"};
    static const char *const arrows[] = {"Right", "Left", "Down", "Up"};
    out[0] = 0;
    *lit = false;
    if (h->gamepad) {   // USB 模式 xinput：没有键盘鼠标可回显，只写模式（12-09）
        snprintf(out, n, "%s", c ? "> PAD" : L(UI_T20("手柄模式"), "Gamepad mode"));
        return;
    }
    if (mouse_last(h)) {
        const mouse_act_t a = mouse_act(h, now);
        *lit = a != MA_NONE;
        if (c) snprintf(out, n, "> PTR  %s", ptr[a]);
        else snprintf(out, n, "%s", mouse_act_text(a));
        return;
    }
    if (!h->nrecent) {
        if (c && hint) snprintf(out, n, "> KEY  --");
        return;
    }
    const uint8_t code = h->recent_code[h->nrecent - 1], mods = h->recent_mods[h->nrecent - 1];
    uint8_t mh = 0;
    for (int i = 0; i < h->nkeys; i++)
        if (h->keys[i] >= 0xE0 && h->keys[i] <= 0xE7) mh |= 1u << (h->keys[i] - 0xE0);
    size_t k = c ? (size_t)snprintf(out, n, "> KEY  ") : 0;
    for (int i = 0; i < 4 && k < n; i++) {   // Ctrl、Shift、Alt、Win（左右合并）；最后一个键就是修饰键时不重复
        if (!((mods | mh) & ((1u << i) | (1u << (i + 4))))) continue;
        if (code >= 0xE0 && code <= 0xE7 && ((code - 0xE0) & 3) == i) continue;
        k += (size_t)snprintf(out + k, n - k, "%s%s", s_mod_names[i], c ? "+" : " + ");
    }
    char lbl[16];
    if (c && code >= 0x4F && code <= 0x52) snprintf(lbl, sizeof(lbl), "%s", arrows[code - 0x4F]);   // 等宽字库没有箭头图标
    else key_label(code, lbl, sizeof(lbl));
    if (k < n) snprintf(out + k, n - k, "%s", lbl);
    *lit = recent(h->key_ms, now, FLASH_MS) || held(h, code);
}

// ---------- 搭建 ----------
// A 的大字（宏名、标题）：32 号内置字（站长 12-02 看真机：48 号偏大，且 48 号中文要走完整字库，字顶被裁）
static const lv_font_t *a_big_font(void) { return ui_font(UI_FONT_TITLE); }

static void a_build(void)
{
    const lv_font_t *f20 = ui_font(UI_FONT_SMALL), *f24 = ui_font(UI_FONT_BODY), *big = a_big_font();
    // 就绪（A2）：顶行状态字、32 号大字、模式 · line1、细分隔线（有进度时换成细进度线）、BOOT + line2
    s_rdy = full_box(s_main);
    s_r_kick = text(s_rdy, UI_FONT_SMALL, UI_C_T2, XA_L, XA_KICK_B, XA_ROOM);
    s_corner = text_r(s_rdy, f20, UI_C_T3, XA_R, XA_KICK_B);
    s_r_head = text_f(s_rdy, big, UI_C_T1, XA_HEAD_X, XA_HEAD_B, XA_R - XA_HEAD_X);
    ui_label_marquee(s_r_head);   // 宏名：放不下就滚
    s_r_sub = text(s_rdy, UI_FONT_SMALL, UI_C_T2, XA_L, XA_SUB_B, XA_R - XA_L);
    s_r_rule = box(s_rdy, XA_L, XA_RULE_Y, XA_R - XA_L, 1, UI_C_SURF2, 1);
    s_r_fill = box(s_rdy, XA_L, XA_RULE_Y - 1, 0, XA_BAR_H, UI_C_T1, 1);
    s_r_boot = text(s_rdy, UI_FONT_SMALL, UI_C_ACCENT, XA_L, XA_ROW_B, 0);
    lv_label_set_text(s_r_boot, "BOOT");
    s_r_hint = text(s_rdy, UI_FONT_SMALL, UI_C_T2, XA_L, XA_ROW_B, XA_R - XA_L);
    s_r_hint2 = text_r(s_rdy, f20, UI_C_T3, XA_R, XA_ROW_B);

    // 输出中（A3）：顶行状态点 + 状态与右边提示、大号步数 / 总数（或 32 号大字）、名字行 + 回显、底部细进度线
    s_act = full_box(s_main);
    s_k_dot = round_dot(s_act, XA_DOT_CX, XA_DOT_CY, XA_DOT_R, UI_C_T3);
    s_k_txt = text(s_act, UI_FONT_SMALL, UI_C_T2, XA_KX, XA_K_B, XA_ROOM);
    s_k_right = text_r(s_act, f20, UI_C_T2, XA_R3, XA_K_B);
    s_num = text_f(s_act, ui_font_display(), UI_C_T1, XA_NUM_X, XA_NUM_B, 0);
    lv_obj_set_style_text_letter_space(s_num, -1, 0);   // 样张 track=-2（92 号）；72 号取 -1，同主页时钟
    s_tot = text(s_act, UI_FONT_BODY, UI_C_T2, XA_NUM_X, XA_NUM_B, 0);
    s_big = text_f(s_act, big, UI_C_T1, XA_HEAD_X, XA_BIG_B, XA_R3 - XA_HEAD_X);
    ui_label_marquee(s_big);
    s_a_head = text_f(s_act, f24, UI_C_T1, XA_HEAD_X, XA_NAME_B, XA_R3 - XA_HEAD_X);
    ui_label_marquee(s_a_head);
    s_echo = text_r(s_act, f20, UI_C_T2, XA_R3, XA_NAME_B);
    s_bar = box(s_act, XA_HEAD_X, XA_BAR_Y, XA_BAR_W, XA_BAR_H, UI_C_SURF2, 2);
    s_bar_fill = box(s_bar, 0, 0, 0, XA_BAR_H, UI_C_T1, 2);

    // 急停：红点 + 原因（或「已停止」）、名字在右、32 号标题、line1、红色细线、line2
    s_stop = s_stop_card = full_box(s_root);
    s_stop_dot = round_dot(s_stop, XA_DOT_CX, XA_DOT_CY, XA_DOT_R, UI_C_RED);
    s_stop_tag = text(s_stop, UI_FONT_SMALL, UI_C_RED, XA_KX, XA_K_B, XA_R3 - XA_KX);
    s_stop_corner = text_r(s_stop, f20, UI_C_T3, XA_R3, XA_K_B);
    s_stop_title = text_f(s_stop, big, UI_C_T1, XA_HEAD_X, XA_HEAD_B, XA_R3 - XA_HEAD_X);
    ui_label_marquee(s_stop_title);
    s_stop_l1 = text(s_stop, UI_FONT_SMALL, UI_C_T2, XA_L, XA_SUB_B, XA_R3 - XA_L);
    box(s_stop, XA_L, XA_RULE_Y, XA_R3 - XA_L, 1, UI_C_RED, 0);
    s_stop_l2 = text(s_stop, UI_FONT_SMALL, UI_C_T1, XA_L, XA_ROW_B, XA_R3 - XA_L);
}

static void c_build(void)
{
    const lv_font_t *m20 = ui_font_mono(UI_FONT_SMALL), *m24 = ui_font_mono(UI_FONT_BODY);
    const lv_color_t dim = seg_dim();
    // 就绪（C2）：READY + 名字、细线、32 号大字、MODE / INFO / SRC 三栏、细线（有进度时冰蓝填一段）、[BOOT] + line2
    s_rdy = full_box(s_main);
    s_r_kick = text_f(s_rdy, m20, UI_C_T2, XC_L, XC_HEAD_B, 0);
    lv_label_set_text(s_r_kick, "READY");
    s_corner = text_r(s_rdy, m20, UI_C_T2, XC_R, XC_HEAD_B);
    box(s_rdy, XC_L, XC_RULE_Y, XC_R - XC_L, 1, UI_C_LINE, 0);
    s_r_head = text(s_rdy, UI_FONT_TITLE, UI_C_T1, XC_L, XC_TITLE_B, XC_R - XC_L);
    ui_label_marquee(s_r_head);
    static const char *const keys[3] = {"MODE", "INFO", "SRC"};
    for (int i = 0; i < 3; i++) {
        lv_label_set_text(text_f(s_rdy, m20, UI_C_T3, XC_L + i * XC_COL_DX, XC_COL_KB, 0), keys[i]);
        s_col[i] = text_f(s_rdy, m20, UI_C_T1, XC_L + i * XC_COL_DX, XC_COL_VB, XC_COL_W);
    }
    s_r_rule = box(s_rdy, XC_L, XC_RULE2_Y, XC_R - XC_L, 1, UI_C_LINE, 0);
    s_r_fill = box(s_rdy, XC_L, XC_RULE2_Y - 1, 0, 2, UI_C_ACCENT, 0);
    s_r_boot = text_f(s_rdy, m20, UI_C_ACCENT, XC_L, XC_ROW_B, 0);
    lv_label_set_text(s_r_boot, "[BOOT]");
    s_r_hint = text_f(s_rdy, m20, UI_C_T2, XC_L, XC_ROW_B, XC_R - XC_L);

    // 输出中（C3）：● LIVE 与「BOOT = 急停」、细线、名字、等宽步数 / 总数与百分比（或 line1）、48 格分段进度、回显 + line2
    s_act = full_box(s_main);
    s_k_dot = round_dot(s_act, XC_DOT_CX, XC_DOT_CY, XC_DOT_R, UI_C_T3);
    s_k_txt = text_f(s_act, m20, UI_C_T2, XC_KX, XC_K_B, XC_ROOM);
    s_k_right = text_r(s_act, m20, UI_C_T2, XC_R3, XC_K_B);
    box(s_act, XC_L3, XC_K_RULE_Y, XC_R3 - XC_L3, 1, UI_C_LINE, 0);
    s_a_head = text(s_act, UI_FONT_BODY, UI_C_T1, XC_L3, XC_NAME_B, XC_R3 - XC_L3);
    ui_label_marquee(s_a_head);
    s_num = text_f(s_act, ui_font_mono(UI_FONT_HUGE), UI_C_T1, XC_L3, XC_NUM_B, 0);
    s_tot = text_f(s_act, m24, UI_C_T2, XC_L3, XC_NUM_B, 0);
    s_pct = text_r(s_act, m24, UI_C_ACCENT, XC_R3, XC_NUM_B);
    s_a_sub = text_f(s_act, m24, UI_C_T2, XC_L3, XC_SUB_B, XC_R3 - XC_L3);
    s_segs = ui_box(s_act);
    lv_obj_set_pos(s_segs, XC_SEG_X, XC_SEG_Y);
    lv_obj_set_size(s_segs, XC_SEG_N * (XC_SEG_W + XC_SEG_GAP) - XC_SEG_GAP, XC_SEG_H);
    for (int i = 0; i < XC_SEG_N; i++) box(s_segs, i * (XC_SEG_W + XC_SEG_GAP), 0, XC_SEG_W, XC_SEG_H, dim, 0);
    s_echo = text_f(s_act, m20, UI_C_T2, XC_L3, XC_ECHO_B, XC_R3 - XC_L3);
    s_a_bot = text_r(s_act, m20, UI_C_T3, XC_R3, XC_ECHO_B);

    // 急停：红点 STOP / ERROR、名字在右、红线、标题、原因、line1、细线、line2
    s_stop = s_stop_card = full_box(s_root);
    s_stop_dot = round_dot(s_stop, XC_DOT_CX, XC_DOT_CY, XC_DOT_R, UI_C_RED);
    s_stop_tag = text_f(s_stop, m20, UI_C_RED, XC_KX, XC_K_B, 0);
    s_stop_corner = text_r(s_stop, m20, UI_C_T2, XC_R3, XC_K_B);
    box(s_stop, XC_L3, XC_K_RULE_Y, XC_R3 - XC_L3, 1, UI_C_RED, 0);
    s_stop_title = text(s_stop, UI_FONT_TITLE, UI_C_T1, XC_L3, XC_S_TITLE_B, XC_R3 - XC_L3);
    ui_label_marquee(s_stop_title);
    s_stop_sub = text_f(s_stop, m20, ui_mix(UI_C_RED, lv_color_white(), 64), XC_L3, XC_S_WHY_B, XC_R3 - XC_L3);
    s_stop_l1 = text_f(s_stop, m20, UI_C_T2, XC_L3, XC_S_L1_B, XC_R3 - XC_L3);
    box(s_stop, XC_L3, XC_RULE2_Y, XC_R3 - XC_L3, 1, UI_C_LINE, 0);
    s_stop_l2 = text_f(s_stop, m20, UI_C_T1, XC_L3, XC_S_L2_B, XC_R3 - XC_L3);
}

static void ac_build(void)
{
    if (s_style == 'c') c_build();
    else a_build();
    lv_obj_set_hidden(s_act, true);
}

// ---------- 刷新 ----------
// 就绪：A 顶行状态字（和大字一样就不放）、C 顶行 READY；名字（和大字不同时）在顶行右边
static void ac_draw_ready(const mon_view_t *v, const char *head, const char *corner)
{
    const bool c = s_style == 'c', done = v->state == UI_MON_DONE;
    // 顶行：A 状态字、C READY / DONE；完成用成功色（令牌 ok）
    if (!c) {
        const char *w = state_word(v->state);
        ac_set(s_r_kick, &s_ac.r_kick, strcmp(head, w) ? w : "", 0);
    } else {
        ac_set(s_r_kick, &s_ac.r_kick, done ? "DONE" : "READY", 0);
    }
    set_txt_color(s_r_kick, &s_ac.r_kick_col, done ? UI_C_OK : UI_C_T2);
    ac_right(s_corner, &s_ac.corner, corner, c ? UI_FONT_SMALL : 0, c ? XC_R : XA_R, c ? XC_ROOM : XA_ROOM, &s_ac.corner_w);
    ac_mq(s_r_head, &s_ac.r_head, head);

    if (c) {   // 三栏读数：模式、line1（去掉重复的来源）、来源；空的写「--」
        char info[UI_MON_LINE_MAX + 1];
        strip_src(v->line1, v->source, info, sizeof(info));
        const char *val[3] = {v->mode[0] ? v->mode : "--", info[0] ? info : "--", v->source[0] ? v->source : "--"};
        for (int i = 0; i < 3; i++) ac_set(s_col[i], &s_ac.col[i], val[i], UI_FONT_SMALL);
    } else {   // 模式 · line1（· 来源，放得下才加）；状态字在顶行
        const char *in[] = {v->mode, v->line1, v->source};
        const uint32_t key = hash_strs(in, 3) | 1u;
        if (key != s_ac.r_sub) {
            s_ac.r_sub = key;
            char sub[SUB_MAX];
            const piece_t p[] = {{v->mode, false}, {v->line1, false}, {v->source, true}};
            join_fit(sub, sizeof(sub), p, 3, XA_R - XA_L);
            ui_marquee_text(s_r_sub, sub);
        }
    }

    // 进度：A 分隔线加粗成 3 px 的细进度线（白色填充），C 细线上冰蓝填一段
    if (v->progress != s_ac.r_pct) {
        s_ac.r_pct = v->progress;
        const bool p = v->progress >= 0;
        const int32_t w = c ? XC_R - XC_L : XA_R - XA_L;
        lv_obj_set_hidden(s_r_fill, !p);
        if (p) lv_obj_set_width(s_r_fill, w * v->progress / 100);
        if (!c) {
            lv_obj_set_y(s_r_rule, p ? XA_RULE_Y - 1 : XA_RULE_Y);
            lv_obj_set_height(s_r_rule, p ? XA_BAR_H : 1);
        }
    }

    // 底行：应用设的就绪状态才带 BOOT（BOOT 手势归应用），后面接 line2。
    // A 把 line2 按第一个「 · 」拆开（「单击运行 · 双击切换」）：左半跟在 BOOT 后，右半靠右、最弱色；放不下就整句放左边
    const int b = v->app && v->line2[0] ? 1 : 0;
    const char *in[] = {v->line2, b ? "b" : ""};
    const uint32_t key = hash_strs(in, 2) | 1u;
    if (key == s_ac.r_hint) return;
    s_ac.r_hint = key;
    lv_obj_set_hidden(s_r_boot, !b);
    if (c) {
        const int32_t x = b ? XC_HINT_X : XC_L;
        font_fit(s_r_hint, UI_FONT_SMALL, v->line2);
        lv_obj_set_x(s_r_hint, x);
        set_w(s_r_hint, XC_R - x);
        ui_marquee_text(s_r_hint, v->line2);
        return;
    }
    const int32_t x = b ? XA_L + ui_text_w("BOOT", UI_FONT_SMALL) + 8 : XA_L;
    char left[UI_MON_LINE_MAX + 1];
    snprintf(left, sizeof(left), "%s", v->line2);
    const char *right = "";
    char *sp = strstr(left, " · ");
    if (sp) {
        right = v->line2 + (sp - left) + strlen(" · ");
        *sp = 0;
    }
    int32_t wr = right[0] ? ui_text_w(right, UI_FONT_SMALL) + 1 : 0;
    if (wr && x + ui_text_w(left, UI_FONT_SMALL) + 16 + wr > XA_R) {
        snprintf(left, sizeof(left), "%s", v->line2);
        right = "";
        wr = 0;
    }
    lv_obj_set_x(s_r_hint, x);
    set_w(s_r_hint, (wr ? XA_R - wr - 16 : XA_R) - x);
    ui_marquee_text(s_r_hint, left);
    ui_marquee_text(s_r_hint2, right);
    set_w(s_r_hint2, LV_MAX(wr, 1));
    lv_obj_set_x(s_r_hint2, XA_R - wr);
}

// C 分段进度点亮前 on 格：只重画变了的那几格
static void segs_set(int on)
{
    if (on == s_ac.seg_on) return;
    const lv_color_t lit = UI_C_ACCENT, dim = seg_dim();
    for (int i = LV_MIN(on, s_ac.seg_on); i < LV_MAX(on, s_ac.seg_on); i++)
        lv_obj_set_style_bg_color(lv_obj_get_child(s_segs, i), i < on ? lit : dim, 0);
    s_ac.seg_on = on;
}

// 输出中。顶行：HID 在输出 → 琥珀点与「正在运行」（C「LIVE」）、右边「按 BOOT 停止」（C「BOOT = 急停」）；
// 不在输出 → 实时控制：点琥珀（已解锁）/ 最弱（已上锁）、A 字是「实时控制」、C 是 ARMED / LOCKED；运行中：绿点「运行中」/ RUN；
// 其它：灰点状态字 / READY；右边 A 放 line2（没有放模式），C 放模式。
// 中间：line1 里有「数/数」或有进度 → 大号步数（A「128 / 271」、C「128 /271 … 47%」），名字（大字）在 A 的名字行、
// C 的上一行，A 底部细进度线、C 48 格分段；都没有 → 大字放 A 的大字位（名字行换成 line1）/ C 照旧在上一行、下面是 line1。
// 回显：A 在名字行右边（没有回显、HID 在输出时放 line2），C 在底行，右边跟 line2。实时控制的大字琥珀（已解锁、执行中）或灰（已上锁）
static void ac_draw_active(const mon_view_t *v, const ui_hid_snap_t *h, const ui_model_t *m, const char *head, uint32_t now)
{
    const bool c = s_style == 'c', out = m->hid.border;
    lv_color_t kc = UI_C_T2, dc;
    const char *kt;
    if (out) {
        kc = dc = UI_C_AMBER;
        kt = c ? "LIVE" : !v->live && v->state == UI_MON_RUNNING ? L(UI_T20("正在运行"), "Running") : L(UI_T20("输出中"), "Sending");
    } else if (v->live) {
        dc = v->live_on ? UI_C_AMBER : UI_C_T3;
        if (c && v->live_on) kc = UI_C_AMBER;
        kt = c ? (v->live_on ? "ARMED" : "LOCKED") : v->name;
    } else if (v->state == UI_MON_RUNNING) {
        dc = UI_C_OK;
        kt = c ? "RUN" : state_word(v->state);
    } else if (v->state == UI_MON_DONE) {   // 完成（HID 刚停输出的 ACTIVE_MS 里还在这个排法）：绿点「完成」/ DONE
        dc = UI_C_OK;
        kt = c ? "DONE" : state_word(v->state);
    } else {
        dc = UI_C_T3;
        kt = c ? "READY" : state_word(v->state);
    }
    set_fill(s_k_dot, &s_ac.k_dot, dc, LV_OPA_COVER);
    ac_set(s_k_txt, &s_ac.k_txt, kt, 0);
    set_txt_color(s_k_txt, &s_ac.k_col, kc);
    const char *kr = out ? (c ? L(UI_T20("BOOT = 急停"), "BOOT = STOP") : L(UI_T20("按 BOOT 停止"), "BOOT to stop"))
                     : c || !v->line2[0] ? v->mode : v->line2;
    ac_right(s_k_right, &s_ac.k_right, kr, c ? UI_FONT_SMALL : 0, c ? XC_R3 : XA_R3, c ? XC_ROOM : XA_ROOM, &s_ac.k_right_w);

    // 步数与进度
    unsigned n = 0, d = 0;
    const bool frac = frac_parse(v->line1, &n, &d);
    const int pct = v->progress >= 0 ? v->progress : frac && d ? (int)LV_MIN(100u, n * 100u / d) : -1;
    const int mode = frac || pct >= 0;
    if (mode != s_ac.mode) {
        s_ac.mode = mode;
        lv_obj_set_hidden(s_num, !mode);
        lv_obj_set_hidden(s_tot, !mode);
        if (c) {
            lv_obj_set_hidden(s_pct, !mode);
            lv_obj_set_hidden(s_a_sub, mode);
        } else {
            lv_obj_set_hidden(s_big, mode);
            s_ac.a_head = s_ac.a_head_col = 0;   // A 的名字行换内容（名字 ↔ line1），宽度从头算
            s_ac.name_res = -1;
        }
        s_ac.num = s_ac.tot = s_ac.pct = s_ac.a_sub = 0;
    }
    if (mode) {
        char nb[16], tb[16], pb[16] = "";   // pb 按 int 最长算（-Wformat-truncation）
        if (frac) {
            snprintf(nb, sizeof(nb), "%u", n);
            snprintf(tb, sizeof(tb), c ? "/%u" : "/ %u", d);
            if (pct >= 0) snprintf(pb, sizeof(pb), "%d%%", pct);
        } else {   // 只有进度：大号百分比
            snprintf(nb, sizeof(nb), "%d%%", pct);
            tb[0] = 0;
        }
        const bool a = ac_set(s_num, &s_ac.num, nb, 0), b = ac_set(s_tot, &s_ac.tot, tb, 0);
        if (a || b) {
            const int32_t x0 = c ? XC_L3 : XA_NUM_X;
            lv_obj_set_x(s_tot, x0 + font_w(nb, lv_obj_get_style_text_font(s_num, 0), c ? 0 : -1) + (c ? 6 : 8));
        }
        if (c) {
            int32_t w;
            ac_right(s_pct, &s_ac.pct, pb, 0, XC_R3, XC_ROOM, &w);
        }
    }
    // 进度：A 底部细进度线（白色填充），C 48 格分段
    const int bp = mode ? pct : -1;
    if (bp != s_ac.bar_pct) {
        s_ac.bar_pct = bp;
        if (c) {
            lv_obj_set_hidden(s_segs, bp < 0);
            if (bp >= 0) segs_set((XC_SEG_N * bp + 50) / 100);
        } else {
            lv_obj_set_hidden(s_bar, bp < 0);
            if (bp >= 0) lv_obj_set_width(s_bar_fill, XA_BAR_W * bp / 100);
        }
    }

    // 大字（名字或标题）：实时控制琥珀（已解锁、执行中）或灰（已上锁）
    const lv_color_t hc = v->live ? (v->live_on ? UI_C_AMBER : UI_C_T2) : UI_C_T1;
    if (!c && !mode) {   // A 没有步数：大字在大字位，名字行换成 line1
        ac_mq(s_big, &s_ac.big, head);
        set_txt_color(s_big, &s_ac.big_col, hc);
        ac_mq(s_a_head, &s_ac.a_head, v->line1);
        set_txt_color(s_a_head, &s_ac.a_head_col, UI_C_T2);
    } else {
        ac_mq(s_a_head, &s_ac.a_head, head);
        set_txt_color(s_a_head, &s_ac.a_head_col, hc);
        if (c && !mode) ac_set(s_a_sub, &s_ac.a_sub, v->line1, UI_FONT_BODY);
    }

    // 回显
    char e[64];
    bool lit;
    echo_text(h, now, c, v->live, e, sizeof(e), &lit);
    if (c) {   // 底行左边回显，右边 line2（放得下才放）
        if (ac_set(s_echo, &s_ac.echo, e, UI_FONT_SMALL)) {
            s_ac.echo_w = LV_MIN(label_w(s_echo, e), XC_R3 - XC_L3);
            s_ac.a_bot = 0;   // line2 按新的回显宽度重排
        }
        set_txt_color(s_echo, &s_ac.echo_col, lit ? UI_C_T1 : UI_C_T2);
        const int32_t room = XC_R3 - XC_L3 - s_ac.echo_w - 16;
        ac_right(s_a_bot, &s_ac.a_bot, room >= 40 ? v->line2 : "", UI_FONT_SMALL, XC_R3, LV_MAX(room, 1), &s_ac.a_bot_w);
        return;
    }
    // A：名字行右边是回显；没有回显、HID 又在输出（line2 让出了顶行）时放 line2。
    // 名字行的宽只在回显变宽时收窄（跑马灯不至于每按一个键就从头滚），换排法时复原
    const char *rt = e[0] ? e : out ? v->line2 : "";
    ac_right(s_echo, &s_ac.echo, rt, 0, XA_R3, XA_ROOM, &s_ac.echo_w);
    set_txt_color(s_echo, &s_ac.echo_col, lit ? UI_C_T1 : UI_C_T2);
    const int32_t need = s_ac.echo_w ? s_ac.echo_w + 12 : 0;
    if (need > s_ac.name_res || s_ac.name_res < 0) {
        s_ac.name_res = LV_MAX(need, 0);
        set_w(s_a_head, XA_R3 - XA_HEAD_X - s_ac.name_res);
    }
}

// 停止面板（A、C）：A 顶行红点 + 原因（没有原因时「已停止」/「出错」，和标题一样就不放），名字在右；
// C 顶行红点 STOP / ERROR、名字在右，原因在标题下面。两行说明照 B（应用的 line1 / line2，或「队列已清空」等）
static void ac_draw_stop(const ui_mon_status_t *st, bool app_stop, uint32_t now)
{
    const bool c = s_style == 'c';
    stop_txt_t t;
    stop_texts(st, app_stop, now, &t);
    const int32_t right = c ? XC_R3 : XA_R3, kx = c ? XC_KX : XA_KX;
    const bool cw = ac_right(s_stop_corner, &s_ac.st_corner, t.corner, c ? UI_FONT_SMALL : 0, right, 120, &s_ac.st_corner_w);
    const char *tag;
    if (c) {
        tag = t.err ? "ERROR" : "STOP";
        ac_set(s_stop_sub, &s_ac.st_sub, t.sub, UI_FONT_SMALL);
    } else {
        const char *w = t.err ? L("出错", "Error") : L("已停止", "Stopped");
        tag = t.sub[0] ? t.sub : strcmp(w, t.title) ? w : "";
    }
    if (ac_set(s_stop_tag, &s_ac.st_tag, tag, 0) || cw) {   // 顶行左边的字让开右边的名字
        const int32_t room = right - (s_ac.st_corner_w ? s_ac.st_corner_w + 12 : 0) - kx;
        set_w(s_stop_tag, LV_MIN(label_w(s_stop_tag, tag) + 1, LV_MAX(room, 1)));
    }
    ac_mq(s_stop_title, &s_ac.st_title, t.title);
    ac_set(s_stop_l1, &s_ac.st_l1, t.l1, c ? UI_FONT_SMALL : 0);
    ac_set(s_stop_l2, &s_ac.st_l2, t.l2, c ? UI_FONT_SMALL : 0);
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
    else if (h->queue) snprintf(l1, sizeof(l1), L(UI_T24("队列 %lu"), "Queue %lu"), (unsigned long)h->queue);
    else snprintf(l1, sizeof(l1), "%s", L(UI_T24("空闲"), "Idle"));
    if (h->armed) snprintf(l2, sizeof(l2), L(UI_T20("租约 %ld s"), "Lease %ld s"), (long)h->armed_left_s);
    else l2[0] = 0;
    v->name = L(UI_T20("实时控制"), "Live control");
    v->mode = "MCP";
    v->source = src;
    // 标题进 A 的 32 号大字位（没有批次时），不标字号；line1 没有步数时 A 的名字行、C 的副行用 24 号显示它
    v->title = h->active ? L("执行中", "Active") : h->armed ? L("已解锁", "Armed") : L("已上锁", "Disarmed");
    v->line1 = l1;
    v->line2 = l2;
    v->state = UI_MON_RUNNING;
    v->progress = last_count ? (int)(last_done * 100u / last_count) : -1;
    v->live = true;
    v->live_on = h->armed || h->active;
    v->app = false;
}

// ---------- 版式选择 ----------
// 一种版式 = 搭建（s_root、s_main 已建好，建 s_main 里的就绪 / 输出中与 s_root 上的急停面板）+ 两个摆放函数
typedef struct {
    void (*build)(void);
    void (*draw_main)(const mon_view_t *v, const ui_hid_snap_t *h, const ui_model_t *m, bool active, uint32_t now);
    void (*draw_stop)(const ui_mon_status_t *st, bool app_stop, uint32_t now);
} mon_layout_t;

// A、C 共用一组摆放函数（按 s_style 分开摆法）
static void ac_draw_main(const mon_view_t *v, const ui_hid_snap_t *h, const ui_model_t *m, bool active, uint32_t now)
{
    if (s_mc.layout != (int)active) {
        s_mc.layout = active;
        lv_obj_set_hidden(s_rdy, active);
        lv_obj_set_hidden(s_act, !active);
    }
    const char *head = v->title[0] ? v->title : v->name[0] ? v->name : state_word(v->state);
    if (active) ac_draw_active(v, h, m, head, now);
    else ac_draw_ready(v, head, v->name[0] && strcmp(head, v->name) ? v->name : "");
}

static const mon_layout_t s_lay_b = {b_build, draw_main, draw_stop};
static const mon_layout_t s_lay_ac = {ac_build, ac_draw_main, ac_draw_stop};
static const mon_layout_t *s_lay = &s_lay_b;

// 主题的表面画法 → 版式：扁平 A、线描 C，其它（水晶、玻璃）B
static char style_of_theme(void)
{
    const int sf = ui_theme()->surface;
    return sf == UI_SURFACE_FLAT ? 'a' : sf == UI_SURFACE_LINE ? 'c' : 'b';
}

// 第一次要显示时、换风格后再要显示时建：按当前风格选版式，「只在变了时改」的缓存整体复位
static void build(void)
{
    cache_reset();
    s_style = style_of_theme();
    s_lay = s_style == 'b' ? &s_lay_b : &s_lay_ac;
    // 整屏：主屏不显示状态栏，底同屏幕（柔光背景切片、点阵与 screen 共用画法）
    s_root = ui_box(ui_screen_area());
    lv_obj_set_size(s_root, UI_W, UI_H);
    ui_bg(s_root, 0, UI_H);
    s_main = ui_box(s_root);
    lv_obj_set_size(s_main, UI_W, UI_H);
    s_lay->build();
    lv_obj_set_hidden(s_stop, true);
    lv_obj_set_hidden(s_root, true);
}

// 主页槽跟着风格：恢复固件主页（开机过渡）或某种风格的内核主页在槽里时，换成当前风格的那个。每个刷新周期看一次
// （只比指针）：第一次刷新（已登记数据源 = 内核）换掉开机过渡用的恢复主页；换风格后 stick_ui.c 先按旧视图重建主页槽，
// 紧接着的这一轮（刷新定时器在重画之前先跑）换成新风格的，不露出来。别人换过（以后的表盘）就不动
static void home_follow_theme(void)
{
    const ui_view_t *cur = ui_view_get(UI_SLOT_HOME);
    if (cur != &ui_view_home && cur != &ui_view_home_a && cur != &ui_view_home_b && cur != &ui_view_home_c) return;
    const char s = style_of_theme();
    const ui_view_t *want = s == 'a' ? &ui_view_home_a : s == 'c' ? &ui_view_home_c : &ui_view_home_b;
    if (cur != want) ui_view_set(UI_SLOT_HOME, want);
}

// 每个刷新周期（stick_ui.c 在 ui_model_update 之后、ui_model_finish 之前调）：急停事件取这一轮快照里的
static void mon_update(const ui_model_t *m, uint32_t now)
{
    const bool stopped_new = m->hid.stop_new;
    const char *stop_why = m->hid.stop_why;
    if (!s_src) return;
    home_follow_theme();
    s_prev = s_h;
    s_src(&s_h);
    const ui_hid_snap_t *h = &s_h;

    ui_mon_status_t st;
    ui_mon_owner_t owner = UI_MON_NONE;
    const bool have = ui_monitor_get(&st, &owner, NULL);
    // 状态刚被清掉或过期：不留 LINGER_MS，这一轮就按「没有状态」定显示不显示
    taskENTER_CRITICAL(&s_mux);
    const bool cut = s_cut;
    s_cut = false;
    taskEXIT_CRITICAL(&s_mux);
    if (cut && !have) s_want_until = 0;

    // 急停：只有停下前确实在干活（在输出、队列不空、有按住）才弹停止面板；空闲时的 disarm 是正常收尾
    if (stopped_new) {
        snprintf(s_stop_why, sizeof(s_stop_why), "%s", stop_why ? stop_why : "");
        s_stop_at = now ? now : 1;
        const bool busy = s_prev.active || s_prev.queue || s_prev.nkeys || s_prev.btn;
        if (busy && (s_visible || have)) s_stop_until = deadline(now, STOP_SHOW_MS);
    }
    // 原因只显示 STOP_REASON_MS：过了每个刷新周期都清零，免得约 49.7 天后无符号差回绕又算「最近」
    if (s_stop_at && (uint32_t)(now - s_stop_at) >= STOP_REASON_MS) s_stop_at = 0;
    const bool auto_stop = live_until(&s_stop_until, now);
    const bool app_stop = have && (st.state == UI_MON_STOPPED || st.state == UI_MON_ERROR);
    const bool net = h->armed || (h->batch_on && h->batch_src == 0);
    s_keep = net || auto_stop;   // 状态以外要显示的理由（ui_monitor_visible 用）
    const bool want = have || net || auto_stop;
    if (want) s_want_until = deadline(now, LINGER_MS);
    const bool show = live_until(&s_want_until, now) || want;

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

    const bool stop = auto_stop || app_stop;
    if (stop && s_mc.stop_hidden) ui_anim_enter(s_stop_card, -10, 0);   // 停止面板从上方滑入
    set_hidden(s_stop, &s_mc.stop_hidden, !stop);
    set_hidden(s_main, &s_mc.main_hidden, stop);
    if (stop) {
        anims_off();
        s_lay->draw_stop(&st, app_stop, now);   // 应用说了停止就用它的文字，否则用自动的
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
    if (m->hid.border) s_out_until = deadline(now, ACTIVE_MS);
    const bool out_recent = live_until(&s_out_until, now) || m->hid.border;
    const bool active = !have || st.state == UI_MON_RUNNING || out_recent;
    s_lay->draw_main(&v, h, m, active, now);
}

static bool mon_visible(void) { return s_visible; }
static const char *mon_bar_name(void) { return s_bar_name; }

// 换主题（stick_ui.c 的 theme_rebuild）：整层建在 screen 上、编排不替它删，这里自己删，下次要显示时按新主题再建。
// 状态（应用 / 主机设的、急停原因、批次标签）不动，只丢对象指针；缓存由 build 复位
static void mon_destroy(void)
{
    if (s_root) lv_obj_delete(s_root);   // 动画跟着对象一起删
    s_root = s_main = s_card = s_corner = NULL;
    s_rdy = s_r_head = s_r_sub = s_r_rule = s_r_tube = s_r_boot = s_r_hint = NULL;
    s_r_play = s_r_tri = s_r_check = NULL;
    s_act = s_ring = s_pct = s_medal = s_medal_ic = s_halo = s_ball = s_a_head = s_a_sub = s_a_bot = NULL;
    s_kb = s_kcap = s_tail = NULL;
    for (int i = 0; i < 4; i++) s_mcap[i] = NULL;
    s_ms = s_m_l = s_m_r = s_m_wheel = s_thumb = s_dot = s_trail = s_arrow = s_m_txt = NULL;
    s_stop = s_stop_card = s_stop_sq = s_stop_ic = s_stop_title = s_stop_corner = s_stop_sub = s_stop_l1 = s_stop_l2 = NULL;
    s_r_kick = s_r_fill = s_r_hint2 = s_col[0] = s_col[1] = s_col[2] = NULL;
    s_k_dot = s_k_txt = s_k_right = s_num = s_tot = s_big = s_echo = NULL;
    s_bar = s_bar_fill = s_segs = s_stop_dot = s_stop_tag = NULL;
    s_built = s_visible = false;
    s_breath = false;
    s_ring_to = -1;
}

// 第一次要显示时才建对象（build 空），文字每个周期按语言重算（rebuild 空）；换主题 destroy，下次显示再建
static const ui_cover_t s_view = {
    .view = {.name = "monitor", .layer = UI_LAYER_SCREEN, .update = mon_update, .destroy = mon_destroy},
    .shown = mon_visible,
    .bar_name = mon_bar_name,
};

// 是否在显示。状态刚被清掉 / 过期、刷新（每 50 ms）还没收起时已按收起算，除非还有别的理由要显示
// （网络来源解锁或有网络批次＝实时控制、急停面板）：POST {"clear":true} 后紧接着的 GET 就是 false
bool ui_monitor_visible(void)
{
    taskENTER_CRITICAL(&s_mux);
    (void)status_live_locked();   // 到期的这里就清掉（置 s_cut）
    const bool cut = s_cut;
    taskEXIT_CRITICAL(&s_mux);
    if (cut && !s_keep) return false;
    return s_visible;
}

void ui_monitor_source(ui_hid_source_t fn)
{
    s_src = fn;
    ui_cover_set(UI_SLOT_MONITOR, fn ? &s_view : NULL);
}
