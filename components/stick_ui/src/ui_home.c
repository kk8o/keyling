// 主页（UI_SLOT_HOME，建在 stick_ui.c 的主页容器里）：大时钟 + 日期星期；下方信息卡：网络（图标、IP、状态点）、
// 版本与构建号、运行时长（水晶样张的 home）。容器在 y=UI_BAR_H，下面的坐标先按样张整屏坐标写，再换算到容器内。
// 该不该显示（有没有前台应用）是槽位的规则，由 stick_ui.c 管；这里只画。以后的表盘就是换掉这个视图。
#include <stdio.h>
#include <string.h>
#include "esp_app_desc.h"
#include "ui_priv.h"
#include "ui_view.h"

static lv_obj_t *s_hh, *s_colon, *s_mm, *s_date, *s_wday;
static lv_obj_t *s_net_ic, *s_ip, *s_dot, *s_net, *s_up;
static char s_ip_txt[40];
static int32_t s_cx, s_cy;      // 卡片内容区原点（整屏坐标）
static int s_net_st = -1;       // 网络状态档：0 在线、1 连接中、2 配网中、3 未联网
static int s_colon_ph = -1;
static int s_synced = -1;       // 已对时
static uint32_t s_home_next;

#define HY(y) ((y) - UI_BAR_H)   // 整屏 y → 主页 y
#define CX(x) ((x) - s_cx)       // 整屏 → 卡片内容区
#define CY(y) ((y) - s_cy)

// 右对齐到 right 的单行标签（定宽 w，超出裁掉）
static lv_obj_t *lbl_right(lv_obj_t *parent, int size, lv_color_t c, int32_t right, int32_t base, int32_t w,
                           const char *text)
{
    lv_obj_t *l = ui_label_at(parent, size, c, text, right - w, base, 0);
    lv_obj_set_width(l, w);
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_CLIP);
    ui_label_lines(l, 1);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_RIGHT, 0);
    return l;
}

// DOTS 标签会就地改写文字（加省略号），比较要用缓存
static void set_text_if(lv_obj_t *l, char *cache, size_t cache_len, const char *text)
{
    if (strncmp(cache, text, cache_len) == 0) return;
    strncpy(cache, text, cache_len - 1);
    cache[cache_len - 1] = 0;
    lv_label_set_text(l, text);
}

// 主页内容（容器的子对象）。换语言时容器清掉重建：容器本身不动，叠放次序（应用区之上、监视页之下）不变
static void home_build(lv_obj_t *box)
{
    s_ip_txt[0] = 0;
    s_net_st = s_colon_ph = s_synced = -1;
    s_home_next = 0;
    s_up = NULL;

    // 时钟：时、冒号、分三个标签（冒号略高，单独闪烁）
    s_hh = ui_label_at(box, UI_FONT_HUGE, UI_C_T3, "", 14, HY(84), 0);
    s_colon = ui_label_at(box, UI_FONT_HUGE, UI_C_T3, ":", 14, HY(80), 0);
    s_mm = ui_label_at(box, UI_FONT_HUGE, UI_C_T3, "", 14, HY(84), 0);
    s_date = lbl_right(box, UI_FONT_SMALL, UI_C_T2, UI_W - 14, HY(56), 140, "");
    s_wday = lbl_right(box, UI_FONT_SMALL, UI_C_T3, UI_W - 14, HY(80), 140, "");

    const bool rescue = ui_mode() == UI_MODE_RESCUE;
    lv_obj_t *card = ui_card(box, 10, HY(96), UI_W - 20, 66);
    if (rescue) ui_crystal_set_rim(card, UI_C_AMBER, 150);
    s_cx = 10 + lv_obj_get_style_space_left(card, 0);
    s_cy = 96 + lv_obj_get_style_space_top(card, 0);

    s_net_ic = ui_icon(card, UI_IC_WIFI3, 18, UI_C_ACCENT);
    lv_obj_set_pos(s_net_ic, CX(30 - 9), CY(115 - 9));
    s_ip = ui_label_at(card, UI_FONT_BODY, UI_C_T1, "", CX(46), CY(124), 0);
    lv_label_set_long_mode(s_ip, LV_LABEL_LONG_MODE_DOTS);
    ui_label_lines(s_ip, 1);
    s_dot = ui_ball(card, CX(244), CY(115), 5, UI_C_T3, 0);
    s_net = lbl_right(card, UI_FONT_SMALL, UI_C_T2, CX(296), CY(122), 120, "");   // 英文「Connecting」约 111 px

    const esp_app_desc_t *d = esp_app_get_description();
    if (rescue) {
        // 左「等待推送内核」，右版本；英文较长，放不下版本就只留左边（状态栏徽标与开机页都有恢复固件版本）
        char v[48];
        snprintf(v, sizeof(v), L(UI_T20("恢复 %s"), "Rescue %s"), d->version);
        const char *wait = L(UI_T20("等待推送内核"), "Waiting for kernel push");
        lv_obj_t *l = ui_label_at(card, UI_FONT_SMALL, UI_C_AMBER, wait, CX(22), CY(150), 0);
        const int32_t room = 298 - 22, ww = ui_text_w(wait, UI_FONT_SMALL), vw = ui_text_w(v, UI_FONT_SMALL);
        lv_obj_set_width(l, room);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
        ui_label_lines(l, 1);
        if (ww + 12 + vw <= room) lbl_right(card, UI_FONT_SMALL, UI_C_T3, CX(298), CY(150), 150, v);
    } else {
        char build[17] = {0};
        esp_app_get_elf_sha256(build, 9);
        ui_label_at(card, UI_FONT_SMALL, UI_C_T2, d->version, CX(22), CY(150), 0);
        ui_label_at(card, UI_FONT_SMALL, UI_C_T3, build, CX(22) + ui_text_w(d->version, UI_FONT_SMALL) + 8, CY(150), 0);
        s_up = lbl_right(card, UI_FONT_SMALL, UI_C_T3, CX(298), CY(150), 140, "");
    }
}

static void clock_update(const ui_model_t *m)
{
    static const char *const wd[7] = {UI_T20("日"), UI_T20("一"), UI_T20("二"), UI_T20("三"), UI_T20("四"), UI_T20("五"), UI_T20("六")};
    static const char *const wd_en[7] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
    static const char *const mon_en[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    const bool en = ui_lang() == UI_LANG_EN;
    const int synced = m->clock.synced;   // 还没对时：时钟停在 1970 年（ui_model 判断）
    char hh[12] = "--", mm[12] = "--", date[32], wday[16] = "";
    snprintf(date, sizeof(date), "%s", L(UI_T20("未对时"), "Time not set"));
    if (synced) {
        snprintf(hh, sizeof(hh), "%d", m->clock.hour);
        snprintf(mm, sizeof(mm), "%02d", m->clock.min);
        if (en) {   // 「Dec 1」「Monday」
            snprintf(date, sizeof(date), "%s %d", mon_en[m->clock.mon % 12], m->clock.mday);
            snprintf(wday, sizeof(wday), "%s", wd_en[m->clock.wday % 7]);
        } else {
            snprintf(date, sizeof(date), UI_T20("%d月%d日"), m->clock.mon + 1, m->clock.mday);
            snprintf(wday, sizeof(wday), UI_T20("星期%s"), wd[m->clock.wday % 7]);
        }
    }
    if (synced != s_synced) {
        s_synced = synced;
        ui_color_if(s_hh, synced ? UI_C_T1 : UI_C_T3);
        ui_color_if(s_mm, synced ? UI_C_T1 : UI_C_T3);
    }
    if (ui_text_if(s_hh, hh)) {   // 小时位数变了，冒号和分跟着挪
        const int32_t x = 14 + ui_text_w(hh, UI_FONT_HUGE) + 2;
        lv_obj_set_x(s_colon, x);
        lv_obj_set_x(s_mm, x + ui_text_w(":", UI_FONT_HUGE) + 2);
    }
    ui_text_if(s_mm, mm);
    ui_text_if(s_date, date);
    ui_text_if(s_wday, wday);
}

static void net_update(const ui_model_t *m)
{
    // 下标即 ui_net_state_t：0 在线、1 连接中、2 配网中、3 未联网（ui_model 判断）
    static const char *const st_zh[4] = {UI_T20("在线"), UI_T20("连接中"), UI_T20("配网中"), UI_T20("未联网")};
    static const char *const st_en[4] = {"Online", "Connecting", "Setup", "Offline"};
    const int st = m->net.state;
    const char *st_txt = L(st_zh[st], st_en[st]);
    const char *ip = m->net.ip[0]                ? m->net.ip
                     : st == UI_NET_SETUP      ? L(UI_T24("配网中"), "Wi-Fi setup")
                     : st == UI_NET_CONNECTING ? L(UI_T24("正在连接"), "Connecting")
                                               : L(UI_T24("未联网"), "Not connected");
    set_text_if(s_ip, s_ip_txt, sizeof(s_ip_txt), ip);
    if (st == s_net_st) return;
    s_net_st = st;
    const lv_color_t c = st == 0 ? UI_C_OK : st == 3 ? UI_C_T3 : UI_C_ACCENT;
    ui_text_if(s_net, st_txt);
    ui_crystal_set_color(s_dot, c);
    ui_icon_set(s_net_ic, st == 3 ? UI_IC_WIFI0 : UI_IC_WIFI3, st == 0 ? UI_C_ACCENT : st == 3 ? UI_C_T3 : UI_C_T2);
    // 状态点在文字左边 12 px（圆心），IP 到点前 8 px 为止
    const int32_t cx = CX(296) - ui_text_w(st_txt, UI_FONT_SMALL) - 12;
    lv_obj_set_x(s_dot, cx - 5);
    lv_obj_set_width(s_ip, cx - 5 - 8 - CX(46));
}

// 只在主页显示时调（stick_ui.c 按 m->home.want 先藏、先挡）
static void home_update(const ui_model_t *m, uint32_t now)
{
    // 冒号每 500 ms 亮暗交替（只重画冒号，相位由 ui_model 算）；没对时一直暗。跟着已显示的数字：还是「--」时不闪
    const int ph = s_synced == 1 && m->clock.colon_on ? 0 : 1;
    if (ph != s_colon_ph) {
        s_colon_ph = ph;
        lv_obj_set_style_text_color(s_colon, ph ? UI_C_T3 : UI_C_T1, 0);
    }
    if ((int32_t)(now - s_home_next) < 0) return;
    s_home_next = now + 1000;

    clock_update(m);
    net_update(m);
    if (s_up) {
        const uint32_t s = now / 1000, d = s / 86400, h = s / 3600 % 24, m = s / 60 % 60;
        char up[32];
        if (d) snprintf(up, sizeof(up), L(UI_T20("运行 %lu 天 %lu 时"), "Up %lud %luh"), (unsigned long)d, (unsigned long)h);
        else snprintf(up, sizeof(up), L(UI_T20("运行 %lu:%02lu"), "Up %lu:%02lu"), (unsigned long)h, (unsigned long)m);
        ui_text_if(s_up, up);
    }
}

// 换语言：rebuild 空，由 stick_ui.c 清掉主页容器再 build（同原来的 ui_lang_apply）
const ui_view_t ui_view_home = {
    .name = "home", .layer = UI_LAYER_SCREEN, .build = home_build, .update = home_update,
};
