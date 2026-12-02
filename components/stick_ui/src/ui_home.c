// 主页（UI_SLOT_HOME，建在 stick_ui.c 的主页容器里，容器在 y=UI_BAR_H）：B 柔光的两种主页，坐标照样张按整屏写，再换算到容器内。
// - ui_view_home：恢复固件主页（样张 out/ui/styles/B/10-rescue.png，tools/ui_styles.py 的 rescue_home）：左边 48 号时钟，
//   右边日期、版本，下面琥珀边卡片：网络与「等待推送内核」。保留状态栏（恢复模式徽章在状态栏里）。
//   内核在监视页登记之前（开机页之后的一小段）也用它，不画恢复专有的东西。
// - ui_view_home_b：内核主页（样张 out/ui/directions/B1.png，tools/ui_directions.py 的 b1()）：居中的展示数字时钟、日期、
//   网络胶囊；主屏不显示状态栏，联网信息收在胶囊里。只在内核：监视页登记数据源后由 ui_monitor.c 换进主页槽，
//   恢复固件里没人引用它，它和展示数字字库（ui_font_display）都不链接。
// 该不该显示（有没有前台应用）是槽位的规则，由 stick_ui.c 管；这里只画。以后的表盘就是换掉这个视图。
#include <stdio.h>
#include <string.h>
#include "esp_app_desc.h"
#include "ui_priv.h"
#include "ui_view.h"

#define HY(y) ((y) - UI_BAR_H)   // 整屏 y → 主页 y
#define CX(x) ((x) - s_cx)       // 整屏 → 卡片内容区
#define CY(y) ((y) - s_cy)
#define TRACK (-1)               // 时钟字距（样张 track=-1）

static lv_obj_t *s_hh, *s_colon, *s_mm, *s_date, *s_ver;
static lv_obj_t *s_net_ic, *s_ip, *s_dot, *s_net, *s_pill;
static const lv_font_t *s_clock_font;
static int32_t s_clock_x;       // 时钟左边（居中时为 -1：按中线 UI_W / 2 摆）
static int32_t s_clock_base;
static char s_ip_txt[40];
static int32_t s_cx, s_cy;      // 卡片内容区原点（整屏坐标）
static int s_net_st = -1;       // 网络状态档：0 在线、1 连接中、2 配网中、3 未联网
static int s_colon_ph = -1;
static int s_synced = -1;       // 已对时
static uint32_t s_home_next;

// ---------- 小工具 ----------
// 右对齐到 right 的单行标签（定宽 w，超出加省略号）
static lv_obj_t *lbl_right(lv_obj_t *parent, int size, lv_color_t c, int32_t right, int32_t base, int32_t w,
                           const char *text)
{
    lv_obj_t *l = ui_label_at(parent, size, c, text, right - w, base, w);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_RIGHT, 0);
    return l;
}

// DOTS 标签会就地改写文字（加省略号），比较要用缓存
static bool set_text_if(lv_obj_t *l, char *cache, size_t cache_len, const char *text)
{
    if (strncmp(cache, text, cache_len) == 0) return false;
    strncpy(cache, text, cache_len - 1);
    cache[cache_len - 1] = 0;
    lv_label_set_text(l, text);
    return true;
}

static int32_t clock_w(const char *s)
{
    lv_point_t p;
    lv_text_get_size(&p, s, s_clock_font, TRACK, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

static lv_obj_t *clock_label(lv_obj_t *box, const char *text)
{
    lv_obj_t *l = ui_label(box, s_clock_font, UI_C_T3, text);
    lv_obj_set_style_text_letter_space(l, TRACK, 0);
    ui_label_base(l, 0, HY(s_clock_base));
    return l;
}

// 时、冒号、分三个标签（冒号单独闪烁），字距 -1 连排；居中时按整组宽度摆在中线上
static void clock_place(void)
{
    const int32_t wh = clock_w(lv_label_get_text(s_hh)), wc = clock_w(":"), wm = clock_w(lv_label_get_text(s_mm));
    const int32_t x = s_clock_x >= 0 ? s_clock_x : UI_W / 2 - (wh + wc + wm + 2 * TRACK) / 2;
    lv_obj_set_x(s_hh, x);
    lv_obj_set_x(s_colon, x + wh + TRACK);
    lv_obj_set_x(s_mm, x + wh + TRACK + wc + TRACK);
}

static void clock_build(lv_obj_t *box, const lv_font_t *font, int32_t x, int32_t base)
{
    s_clock_font = font;
    s_clock_x = x;
    s_clock_base = base;
    s_hh = clock_label(box, "--");
    s_colon = clock_label(box, ":");
    s_mm = clock_label(box, "--");
    clock_place();
}

static void state_reset(void)
{
    s_ip_txt[0] = 0;
    s_net_st = s_colon_ph = s_synced = -1;
    s_home_next = 0;
    s_ver = s_dot = s_net = s_pill = NULL;
}

// ---------- 恢复固件主页（内核在监视页登记前也用） ----------
static void home_build(lv_obj_t *box)
{
    state_reset();
    const bool rescue = ui_mode() == UI_MODE_RESCUE;
    clock_build(box, ui_font(UI_FONT_HUGE), 14, 86);
    // 右栏：日期（含星期）、版本
    s_date = lbl_right(box, UI_FONT_SMALL, UI_C_T2, 306, HY(60), 160, "");
    const esp_app_desc_t *d = esp_app_get_description();
    char v[48];
    if (rescue) snprintf(v, sizeof(v), L(UI_T20("恢复 %s"), "Rescue %s"), d->version);
    else snprintf(v, sizeof(v), "%s", d->version);
    s_ver = lbl_right(box, UI_FONT_SMALL, UI_C_T3, 306, HY(84), 160, v);

    // 卡片：网络一行，恢复模式加琥珀边与「等待推送内核」
    lv_obj_t *card = ui_crystal(box, 10, HY(100), 300, 64, 16, UI_C_CARD, UI_XTL_SOFT);
    if (rescue) ui_crystal_set_rim(card, UI_C_AMBER, 110);
    s_cx = 10 + lv_obj_get_style_space_left(card, 0);
    s_cy = 100 + lv_obj_get_style_space_top(card, 0);
    s_net_ic = ui_icon(card, UI_IC_WIFI3, 18, UI_C_ACCENT);
    lv_obj_set_pos(s_net_ic, CX(28 - 9), CY(121 - 9));
    s_ip = ui_label_at(card, UI_FONT_BODY, UI_C_T1, "", CX(42), CY(130), 160);
    s_dot = ui_ball(card, CX(240), CY(121), 4, UI_C_T3, 0);
    s_net = lbl_right(card, UI_FONT_SMALL, UI_C_T2, CX(296), CY(128), 120, "");   // 英文「Connecting」约 111 px
    if (rescue) ui_label_at(card, UI_FONT_SMALL, UI_C_AMBER, L(UI_T20("等待推送内核"), "Waiting for kernel push"), CX(24),
                            CY(154), 272);
}

// ---------- 内核主页（B1） ----------
#define PILL_Y   140
#define PILL_H   26
#define PILL_PAD 14
#define PILL_IC  18
#define PILL_GAP 6

static void home_b_build(lv_obj_t *box)
{
    state_reset();
    clock_build(box, ui_font_display(), -1, 98);
    s_date = ui_label_center(box, UI_FONT_SMALL, UI_C_T2, "", HY(128));
    // 网络胶囊：白色淡底 + 细亮边，里面图标 + 地址（或连接状态），宽度随字、居中
    s_pill = ui_box(box);
    lv_obj_set_pos(s_pill, 0, HY(PILL_Y));
    lv_obj_set_size(s_pill, 2 * PILL_PAD, PILL_H);
    lv_obj_set_style_radius(s_pill, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_pill, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(s_pill, 26, 0);
    lv_obj_set_style_border_color(s_pill, lv_color_white(), 0);
    lv_obj_set_style_border_opa(s_pill, 50, 0);
    lv_obj_set_style_border_width(s_pill, 1, 0);
    // 图标、字直接挂在主页上（不受胶囊内距影响），胶囊只是底
    s_net_ic = ui_icon(box, UI_IC_WIFI3, PILL_IC, UI_C_ACCENT);
    s_ip = ui_label_at(box, UI_FONT_SMALL, UI_C_T1, "", 0, HY(PILL_Y + 19), 0);
    lv_label_set_long_mode(s_ip, LV_LABEL_LONG_MODE_DOTS);
    ui_label_lines(s_ip, 1);
}

// 胶囊按字宽重排，居中
static void pill_place(const char *txt)
{
    const int32_t max_w = UI_W - 2 * UI_M - 2 * PILL_PAD - PILL_IC - PILL_GAP;
    const int32_t tw = LV_MIN(ui_text_w(txt, UI_FONT_SMALL), max_w);
    const int32_t w = 2 * PILL_PAD + PILL_IC + PILL_GAP + tw, x = (UI_W - w) / 2;
    lv_obj_set_size(s_pill, w, PILL_H);
    lv_obj_set_x(s_pill, x);
    lv_obj_set_pos(s_net_ic, x + PILL_PAD, HY(PILL_Y) + (PILL_H - PILL_IC) / 2);
    lv_obj_set_x(s_ip, x + PILL_PAD + PILL_IC + PILL_GAP);
    lv_obj_set_width(s_ip, tw + 1);
}

// ---------- 刷新（两个视图共用） ----------
static void clock_update(const ui_model_t *m)
{
    static const char *const wd[7] = {UI_T20("日"), UI_T20("一"), UI_T20("二"), UI_T20("三"), UI_T20("四"), UI_T20("五"), UI_T20("六")};
    static const char *const wd_en[7] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
    static const char *const mon_en[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    const bool en = ui_lang() == UI_LANG_EN;
    const int synced = m->clock.synced;   // 还没对时：时钟停在 1970 年（ui_model 判断）
    char hh[12] = "--", mm[12] = "--", date[40];
    snprintf(date, sizeof(date), "%s", L(UI_T20("未对时"), "Time not set"));
    if (synced) {
        snprintf(hh, sizeof(hh), "%d", m->clock.hour);
        snprintf(mm, sizeof(mm), "%02d", m->clock.min);
        if (en) {   // 内核主页「Wednesday, Dec 2」；恢复主页右栏窄，「Wed, Dec 2」
            const char *w = wd_en[m->clock.wday % 7];
            if (s_pill) snprintf(date, sizeof(date), "%s, %s %d", w, mon_en[m->clock.mon % 12], m->clock.mday);
            else snprintf(date, sizeof(date), "%.3s, %s %d", w, mon_en[m->clock.mon % 12], m->clock.mday);
        } else {
            snprintf(date, sizeof(date), UI_T20("%d月%d日 星期%s"), m->clock.mon + 1, m->clock.mday, wd[m->clock.wday % 7]);
        }
    }
    if (synced != s_synced) {
        s_synced = synced;
        ui_color_if(s_hh, synced ? UI_C_T1 : UI_C_T3);
        ui_color_if(s_mm, synced ? UI_C_T1 : UI_C_T3);
    }
    const bool a = ui_text_if(s_hh, hh), b = ui_text_if(s_mm, mm);
    if (a || b) clock_place();   // 位数变了（居中时分也算），重排
    ui_text_if(s_date, date);
}

static void net_update(const ui_model_t *m)
{
    // 下标即 ui_net_state_t：0 在线、1 连接中、2 配网中、3 未联网（ui_model 判断）
    static const char *const st_zh[4] = {UI_T20("在线"), UI_T20("连接中"), UI_T20("配网中"), UI_T20("未联网")};
    static const char *const st_en[4] = {"Online", "Connecting", "Setup", "Offline"};
    const int st = m->net.state;
    const char *ip = m->net.ip[0]                ? m->net.ip
                     : st == UI_NET_SETUP      ? L(UI_T24("配网中"), "Wi-Fi setup")
                     : st == UI_NET_CONNECTING ? L(UI_T24("正在连接"), "Connecting")
                                               : L(UI_T24("未联网"), "Not connected");
    const bool changed = set_text_if(s_ip, s_ip_txt, sizeof(s_ip_txt), ip);
    if (s_pill && (changed || st != s_net_st)) pill_place(ip);
    if (st == s_net_st) return;
    s_net_st = st;
    ui_icon_set(s_net_ic, st == 3 ? UI_IC_WIFI0 : UI_IC_WIFI3, st == 0 ? UI_C_ACCENT : st == 3 ? UI_C_T3 : UI_C_T2);
    if (!s_net) return;   // 内核主页只有胶囊
    const char *st_txt = L(st_zh[st], st_en[st]);
    ui_text_if(s_net, st_txt);
    ui_crystal_set_color(s_dot, st == 0 ? UI_C_OK : st == 3 ? UI_C_T3 : UI_C_ACCENT);
    // 状态点在文字左边 12 px（圆心），地址到点前 8 px 为止
    const int32_t cx = CX(296) - ui_text_w(st_txt, UI_FONT_SMALL) - 12;
    lv_obj_set_x(s_dot, cx - 4);
    lv_obj_set_width(s_ip, cx - 4 - 8 - CX(42));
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
}

// 换语言：rebuild 空，由 stick_ui.c 清掉主页容器再 build（同原来的 ui_lang_apply）
const ui_view_t ui_view_home = {
    .name = "home", .layer = UI_LAYER_SCREEN, .build = home_build, .update = home_update,
};

const ui_view_t ui_view_home_b = {
    .name = "home.b", .layer = UI_LAYER_SCREEN, .build = home_b_build, .update = home_update,
};
