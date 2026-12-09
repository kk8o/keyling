// 主页（UI_SLOT_HOME，建在 stick_ui.c 的主页容器里，容器是整屏）：恢复固件主页与三种风格的内核主页，
// 坐标照样张按整屏写，再换算到容器内。
// - ui_view_home：恢复固件主页（样张 out/ui/styles/B/10-rescue.png，tools/ui_styles.py 的 rescue_home）：左边 48 号时钟，
//   右边日期、版本，下面琥珀边卡片：网络与「等待推送内核」。保留状态栏（恢复模式徽章在状态栏里）。
//   内核在监视页登记之前（开机页之后的一小段）也用它，不画恢复专有的东西。
// - 内核主页，按界面风格各一套版式（docs/ui-arch.md 第 0.1 节；主屏不显示状态栏，联网信息收在主页里）：
//   ui_view_home_b（B 柔光，样张 out/ui/directions/B1.png，tools/ui_directions.py 的 b1()）：居中的展示数字时钟、日期、
//     网络胶囊（图标 + 地址）；
//   ui_view_home_a（A 极简，A1.png，a1()）：左对齐的超大时钟、日期，右上角一个在线小点；
//   ui_view_home_c（C 仪器，C1.png，c1()）：TIME / ● NET / UTC+10 标签行、细线、等宽大号时钟、ISO 日期与星期、60 格秒刻度。
//   只在内核：监视页登记数据源后由 ui_monitor.c 按当前风格换进主页槽（换风格时也由它换）；恢复固件里没人引用它们，
//   它们和展示数字、等宽字库（ui_font_display、ui_font_mono、ui_font_display_mono）都不链接。所以恢复主页走的函数
//   （home_update 一路）里不能碰 A、C 专用的东西。
// A、C 的标签行在 y < 24（状态栏的位置，主屏不显示状态栏）：build 时让主页容器允许子对象画到容器外，destroy 时复原。
// 单行字放不下一律循环滚动、不加省略号（站长 12-02）：日期、版本、地址、网络状态都是跑马灯（mq / mq_if）。
// 该不该显示（有没有前台应用）是槽位的规则，由 stick_ui.c 管；这里只画。以后的表盘就是换掉这个视图。
#include <stdio.h>
#include <string.h>
#include "esp_app_desc.h"
#include "ui_priv.h"
#include "ui_view.h"

#define HY(y) (y)   // 主页容器是整屏（stick_ui.c，12-02 起），整屏 y 就是主页 y
#define CX(x) ((x) - s_cx)       // 整屏 → 卡片内容区
#define CY(y) ((y) - s_cy)

static lv_obj_t *s_box;          // 主页容器（A、C 改过它的溢出设置，destroy 复原）
static lv_obj_t *s_hh, *s_colon, *s_mm, *s_date, *s_ver;
static lv_obj_t *s_net_ic, *s_ip, *s_dot, *s_net, *s_pill;   // A、C：s_dot 是在线点，s_net 是 C 的「NET」
static lv_obj_t *s_wday, *s_tz, *s_ticks;                     // C：星期、时区、秒刻度（60 个子对象）
static lv_obj_t *s_badge;                                      // 手柄标识（USB 模式 xinput；三种风格各一种画法）
static const lv_font_t *s_clock_font;
static int32_t s_clock_x;       // 时钟左边（居中时为 -1：按中线 UI_W / 2 摆）
static int32_t s_clock_base;
static int32_t s_track;         // 时钟字距（B、A 样张 -1，等宽 0）
static char s_kind;             // 'r' 恢复主页（内核开机过渡也用）、'a' 'b' 'c' 三种风格的内核主页
static int32_t s_cx, s_cy;      // 卡片内容区原点（整屏坐标）
static int s_net_st = -1;       // 网络状态档：0 在线、1 连接中、2 配网中、3 未联网
static int s_colon_ph = -1;
static int s_synced = -1;       // 已对时
static uint32_t s_home_next;
// C：秒刻度走到第几格（-1 = 全暗）、时区偏移（分钟）
static int s_sec = -1;
static int s_tz_off = -100000;

// ---------- 小工具 ----------
// 定宽的单行标签改成跑马灯（ui_label_at 定宽时设的是省略号）
static lv_obj_t *mq(lv_obj_t *l)
{
    ui_label_marquee(l);
    ui_marquee_text(l, lv_label_get_text(l));
    return l;
}

// 跑马灯标签：和现有文字不同才改（循环滚动不改写文字，直接比）；改了返回 true
static bool mq_if(lv_obj_t *l, const char *text)
{
    if (strcmp(lv_label_get_text(l), text) == 0) return false;
    ui_marquee_text(l, text);
    return true;
}

// 右对齐到 right 的单行标签（定宽 w，放不下循环滚动）
static lv_obj_t *lbl_right(lv_obj_t *parent, int size, lv_color_t c, int32_t right, int32_t base, int32_t w,
                           const char *text)
{
    lv_obj_t *l = mq(ui_label_at(parent, size, c, text, right - w, base, w));
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_RIGHT, 0);
    return l;
}

// 指定字体的单行标签，按基线摆（C 的等宽标签）
static lv_obj_t *lbl_font(lv_obj_t *parent, const lv_font_t *f, lv_color_t c, int32_t x, int32_t base, const char *text)
{
    lv_obj_t *l = ui_label(parent, f, c, text);
    ui_label_base(l, x, base);
    return l;
}

static int32_t font_w(const char *s, const lv_font_t *f, int32_t track)
{
    lv_point_t p;
    lv_text_get_size(&p, s, f, track, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

// 实心圆点（A 的在线点、C 的 NET 点）
static lv_obj_t *dot(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, lv_color_t c)
{
    lv_obj_t *o = ui_box(parent);
    lv_obj_set_pos(o, cx - r, cy - r);
    lv_obj_set_size(o, 2 * r, 2 * r);
    lv_obj_set_style_radius(o, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(o, c, 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(o, c, 0);
    lv_obj_set_style_border_width(o, 0, 0);
    return o;
}

// 未联网：空心（只剩 1 px 边）；其它实心。颜色按状态
static void dot_look(lv_obj_t *o, lv_color_t c, bool hollow)
{
    lv_obj_set_style_bg_color(o, c, 0);
    lv_obj_set_style_bg_opa(o, hollow ? LV_OPA_TRANSP : LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(o, c, 0);
    lv_obj_set_style_border_width(o, hollow ? 1 : 0, 0);
}

static int32_t clock_w(const char *s) { return font_w(s, s_clock_font, s_track); }

static lv_obj_t *clock_label(lv_obj_t *box, const char *text)
{
    lv_obj_t *l = ui_label(box, s_clock_font, UI_C_T3, text);
    lv_obj_set_style_text_letter_space(l, s_track, 0);
    ui_label_base(l, 0, HY(s_clock_base));
    return l;
}

// 时、冒号、分三个标签（冒号单独闪烁），按字距连排；居中时按整组宽度摆在中线上
static void clock_place(void)
{
    const int32_t wh = clock_w(lv_label_get_text(s_hh)), wc = clock_w(":"), wm = clock_w(lv_label_get_text(s_mm));
    const int32_t x = s_clock_x >= 0 ? s_clock_x : UI_W / 2 - (wh + wc + wm + 2 * s_track) / 2;
    lv_obj_set_x(s_hh, x);
    lv_obj_set_x(s_colon, x + wh + s_track);
    lv_obj_set_x(s_mm, x + wh + s_track + wc + s_track);
}

static void clock_build(lv_obj_t *box, const lv_font_t *font, int32_t track, int32_t x, int32_t base)
{
    s_clock_font = font;
    s_track = track;
    s_clock_x = x;
    s_clock_base = base;
    s_hh = clock_label(box, "--");
    s_colon = clock_label(box, ":");
    s_mm = clock_label(box, "--");
    clock_place();
}

static void state_reset(lv_obj_t *box, char kind)
{
    s_box = box;
    s_kind = kind;
    s_net_st = s_colon_ph = s_synced = -1;
    s_home_next = 0;
    s_sec = -1;
    s_tz_off = -100000;
    s_ver = s_dot = s_net = s_pill = s_ip = s_net_ic = NULL;
    s_wday = s_tz = s_ticks = NULL;
    s_badge = NULL;
}

// A、C 的标签行画在容器上沿之外（y < 24）
static void box_overflow(lv_obj_t *box, bool on)
{
    if (box) lv_obj_set_overflow_visible(box, on);
}

// ---------- 恢复固件主页（内核在监视页登记前也用） ----------
static void home_build(lv_obj_t *box)
{
    state_reset(box, 'r');
    const bool rescue = ui_mode() == UI_MODE_RESCUE;
    clock_build(box, ui_font(UI_FONT_HUGE), -1, 14, 86);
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
    s_ip = mq(ui_label_at(card, UI_FONT_BODY, UI_C_T1, "", CX(42), CY(130), 160));
    s_dot = ui_ball(card, CX(240), CY(121), 4, UI_C_T3, 0);
    s_net = lbl_right(card, UI_FONT_SMALL, UI_C_T2, CX(296), CY(128), 120, "");   // 英文「Connecting」约 111 px
    if (rescue) mq(ui_label_at(card, UI_FONT_SMALL, UI_C_AMBER, L(UI_T20("等待推送内核"), "Waiting for kernel push"), CX(24),
                               CY(154), 272));
}

// ---------- 内核主页 B（B1） ----------
#define PILL_Y   140
#define PILL_H   26
#define PILL_PAD 14
#define PILL_IC  18
#define PILL_GAP 6

static int s_b_toast = -1;   // B：提示条在显示时日期与胶囊藏起来（-1 = 还没设过）

// ---------- 手柄标识（USB 模式 xinput，12-09 站长选样张 out/ui/xinput/ 方案 B） ----------
// B：右上角一枚胶囊（与网络胶囊同样的白色淡底 + 细亮边），冰蓝手柄图标 +「手柄」；
// A：不画框，灰色图标 + 字，右端停在在线点左边；C：标签行「TIME」后面一个等宽「PAD」（主色）。
// 只在 m->hid.gamepad 时显示（STATUS_USB_XINPUT，整次开机不变）
#define BADGE_TOP   8
#define BADGE_H     26
#define BADGE_PAD   10
#define BADGE_IC    18
#define BADGE_GAP   5
#define BADGE_RIGHT 312      // B：胶囊右边
#define BADGE_A_R   290      // A：字的右端（在线点在 301）

static int s_badge_on = -1;

static void badge_build(lv_obj_t *box, char kind)
{
    s_badge_on = -1;
    if (kind == 'c') {
        const lv_font_t *m20 = ui_font_mono(UI_FONT_SMALL);
        s_badge = lbl_font(box, m20, UI_C_ACCENT, 12 + font_w("TIME", m20, 0) + 14, HY(24), "PAD");
        lv_obj_set_hidden(s_badge, true);
        return;
    }
    const char *txt = L(UI_T20("手柄"), "Gamepad");
    const int32_t tw = ui_text_w(txt, UI_FONT_SMALL);
    const int32_t w = (kind == 'b' ? 2 * BADGE_PAD : 0) + BADGE_IC + BADGE_GAP + tw;
    const int32_t x = kind == 'b' ? BADGE_RIGHT - w : BADGE_A_R - w;
    s_badge = ui_box(box);
    lv_obj_set_pos(s_badge, x, HY(BADGE_TOP));
    lv_obj_set_size(s_badge, w, BADGE_H);
    if (kind == 'b') {
        lv_obj_set_style_radius(s_badge, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_color(s_badge, lv_color_white(), 0);
        lv_obj_set_style_bg_opa(s_badge, 26, 0);
        lv_obj_set_style_border_color(s_badge, lv_color_white(), 0);
        lv_obj_set_style_border_opa(s_badge, 50, 0);
        lv_obj_set_style_border_width(s_badge, 1, 0);
    }
    const int32_t ix = kind == 'b' ? BADGE_PAD : 0;
    lv_obj_t *ic = ui_icon(s_badge, UI_IC_GAMEPAD, BADGE_IC, kind == 'b' ? UI_C_ACCENT : UI_C_T2);
    lv_obj_set_pos(ic, ix, (BADGE_H - BADGE_IC) / 2);
    ui_label_at(s_badge, UI_FONT_SMALL, kind == 'b' ? UI_C_T1 : UI_C_T2, txt, ix + BADGE_IC + BADGE_GAP, 19, tw + 1);
    lv_obj_set_hidden(s_badge, true);
}

static void badge_update(const ui_model_t *m)
{
    if (!s_badge || m->hid.gamepad == s_badge_on) return;
    s_badge_on = m->hid.gamepad;
    lv_obj_set_hidden(s_badge, !s_badge_on);
}

static void home_b_build(lv_obj_t *box)
{
    state_reset(box, 'b');
    s_b_toast = -1;
    clock_build(box, ui_font_display(), -1, -1, 98);
    s_date = mq(ui_label_center(box, UI_FONT_SMALL, UI_C_T2, "", HY(128)));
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
    lv_obj_set_width(s_ip, 1);   // 宽度由 pill_place 按字定（最宽到屏宽，放不下滚动）
    ui_label_lines(s_ip, 1);
    ui_label_marquee(s_ip);
    badge_build(box, 'b');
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

// ---------- 内核主页 A（A1） ----------
#define A_DOT_CX 301
#define A_DOT_CY 17
#define A_DOT_R  3

static void home_a_build(lv_obj_t *box)
{
    state_reset(box, 'a');
    box_overflow(box, true);
    clock_build(box, ui_font_display(), -1, 16, 108);   // 样张 92 号细体；展示数字只有 72 号、500 字重
    s_date = mq(ui_label_at(box, UI_FONT_SMALL, UI_C_T2, "", 20, HY(146), UI_W - 20 - 16));
    s_dot = dot(box, A_DOT_CX, HY(A_DOT_CY), A_DOT_R, UI_C_T3);   // 在线：一个点
    badge_build(box, 'a');
}

// ---------- 内核主页 C（C1） ----------
#define C_L       12        // 左右边
#define C_R       308
#define C_HEAD_B  24        // 标签行基线
#define C_RULE_Y  32
#define C_TICK_Y  150       // 秒刻度：顶边（长刻度 10 px，短刻度 6 px，底边齐 160）
#define C_TICK_N  60
#define C_TICK_DX 5         // 刻度间距（样张 296/59 ≈ 5.02；取整数，整排 296 px）

// 秒刻度的暗色：比最弱一级文字（系统页上调亮过）再暗一些，贴近样张的 0x3E5247
static lv_color_t tick_dim(void) { return ui_mix(UI_C_T3, UI_C_BG_BOT, 90); }

static void home_c_build(lv_obj_t *box)
{
    state_reset(box, 'c');
    box_overflow(box, true);
    const lv_font_t *m20 = ui_font_mono(UI_FONT_SMALL);
    lbl_font(box, m20, UI_C_T2, C_L, HY(C_HEAD_B), "TIME");
    s_tz = lbl_font(box, m20, UI_C_T2, C_R, HY(C_HEAD_B), "");          // 右对齐：按字宽在 c_tz_set 里摆
    s_net = lbl_font(box, m20, UI_C_T3, C_R, HY(C_HEAD_B), "NET");
    s_dot = dot(box, C_R, HY(17), 4, UI_C_T3);
    lv_obj_t *rule = ui_box(box);
    lv_obj_set_pos(rule, C_L, HY(C_RULE_Y));
    lv_obj_set_size(rule, C_R - C_L, 1);
    lv_obj_set_style_bg_color(rule, UI_C_LINE, 0);
    lv_obj_set_style_bg_opa(rule, LV_OPA_COVER, 0);

    clock_build(box, ui_font_display_mono(), 0, 10, 106);
    s_date = lbl_font(box, m20, UI_C_T3, C_L, HY(132), "----------");
    // 星期：中文用正文字体（等宽字库没有中文），英文用等宽；换语言整页重建
    s_wday = lbl_font(box, ui_lang() == UI_LANG_EN ? m20 : ui_font(UI_FONT_SMALL), UI_C_T3,
                      C_L + font_w("----------", m20, 0) + 12, HY(132), "");

    // 60 格秒刻度：每 5 格一根长的；子对象下标就是秒
    s_ticks = ui_box(box);
    lv_obj_set_pos(s_ticks, C_L, HY(C_TICK_Y));
    lv_obj_set_size(s_ticks, (C_TICK_N - 1) * C_TICK_DX + 1, 10);
    const lv_color_t dim = tick_dim();
    for (int i = 0; i < C_TICK_N; i++) {
        const int32_t h = i % 5 == 0 ? 10 : 6;
        lv_obj_t *t = ui_box(s_ticks);
        lv_obj_set_pos(t, i * C_TICK_DX, 10 - h);
        lv_obj_set_size(t, 1, h);
        lv_obj_set_style_bg_color(t, dim, 0);
        lv_obj_set_style_bg_opa(t, LV_OPA_COVER, 0);
    }
    badge_build(box, 'c');
}

// 秒刻度走到 sec（-1 = 全暗）：只重画变了的那几格
static void c_ticks_set(int sec)
{
    if (sec == s_sec) return;
    const int lo = LV_MIN(sec, s_sec), hi = LV_MAX(sec, s_sec);
    const lv_color_t on = UI_C_ACCENT, off = tick_dim();
    for (int i = lo + 1; i <= hi; i++)
        if (i >= 0 && i < C_TICK_N) lv_obj_set_style_bg_color(lv_obj_get_child(s_ticks, i), i <= sec ? on : off, 0);
    s_sec = sec;
}

// 时区「UTC+10」「UTC+5:30」「UTC」右对齐，NET 与它的点跟着往左排
static void c_tz_set(int off)
{
    if (off == s_tz_off) return;
    s_tz_off = off;
    char tz[16] = "UTC";
    const int a = off < 0 ? -off : off;
    if (a % 60) snprintf(tz, sizeof(tz), "UTC%c%d:%02d", off < 0 ? '-' : '+', a / 60, a % 60);
    else if (a) snprintf(tz, sizeof(tz), "UTC%c%d", off < 0 ? '-' : '+', a / 60);
    lv_label_set_text(s_tz, tz);
    const lv_font_t *m20 = ui_font_mono(UI_FONT_SMALL);
    const int32_t wt = font_w(tz, m20, 0), xn = C_R - wt - 20 - font_w("NET", m20, 0);
    lv_obj_set_x(s_tz, C_R - wt);
    lv_obj_set_x(s_net, xn);
    lv_obj_set_x(s_dot, xn - 10 - 4);
}

// ---------- 刷新 ----------
// 时、分（没对时「--」灰）；位数变了重排。lead0：时也补零（C 的等宽时钟）
static void clock_hm(const ui_model_t *m, bool lead0)
{
    const int synced = m->clock.synced;   // 还没对时：时钟停在 1970 年（ui_model 判断）
    char hh[12] = "--", mm[12] = "--";
    if (synced) {
        snprintf(hh, sizeof(hh), lead0 ? "%02d" : "%d", m->clock.hour);
        snprintf(mm, sizeof(mm), "%02d", m->clock.min);
    }
    if (synced != s_synced) {
        s_synced = synced;
        ui_color_if(s_hh, synced ? UI_C_T1 : UI_C_T3);
        ui_color_if(s_mm, synced ? UI_C_T1 : UI_C_T3);
    }
    const bool a = ui_text_if(s_hh, hh), b = ui_text_if(s_mm, mm);
    if (a || b) clock_place();   // 位数变了（居中时分也算），重排
}

// 日期：「12月2日 星期三」；英文 long 时「Wednesday, Dec 2」，否则「Wed, Dec 2」（恢复主页右栏窄）
static void date_update(const ui_model_t *m, bool long_en)
{
    static const char *const wd[7] = {UI_T20("日"), UI_T20("一"), UI_T20("二"), UI_T20("三"), UI_T20("四"), UI_T20("五"), UI_T20("六")};
    static const char *const wd_en[7] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
    static const char *const mon_en[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    char date[40];
    snprintf(date, sizeof(date), "%s", L(UI_T20("未对时"), "Time not set"));
    if (m->clock.synced) {
        if (ui_lang() == UI_LANG_EN) {
            const char *w = wd_en[m->clock.wday % 7];
            if (long_en) snprintf(date, sizeof(date), "%s, %s %d", w, mon_en[m->clock.mon % 12], m->clock.mday);
            else snprintf(date, sizeof(date), "%.3s, %s %d", w, mon_en[m->clock.mon % 12], m->clock.mday);
        } else {
            snprintf(date, sizeof(date), UI_T20("%d月%d日 星期%s"), m->clock.mon + 1, m->clock.mday, wd[m->clock.wday % 7]);
        }
    }
    mq_if(s_date, date);
}

#define NET_HINT_MS 3000   // B 主页连接中：胶囊在「正在连接」与「按住 BOOT 5 秒配网」之间轮换（同配网页底行）

static void net_update(const ui_model_t *m, uint32_t now)
{
    // 下标即 ui_net_state_t：0 在线、1 连接中、2 配网中、3 未联网（ui_model 判断）
    static const char *const st_zh[4] = {UI_T20("在线"), UI_T20("连接中"), UI_T20("配网中"), UI_T20("未联网")};
    static const char *const st_en[4] = {"Online", "Connecting", "Setup", "Offline"};
    const int st = m->net.state;
    const char *ip = m->net.ip[0]                ? m->net.ip
                     : st == UI_NET_SETUP      ? L(UI_T24("配网中"), "Wi-Fi setup")
                     : st == UI_NET_CONNECTING ? L(UI_T24("正在连接"), "Connecting")
                                               : L(UI_T24("未联网"), "Not connected");
    // B 主页（胶囊）连接中：不想等可以直接进配网，每 3 秒提示一次
    if (s_pill && st == UI_NET_CONNECTING && !m->net.ip[0] && now / NET_HINT_MS % 2)
        ip = L(UI_T20("按住 BOOT 5 秒配网"), "Hold BOOT 5s for Wi-Fi setup");
    const bool changed = mq_if(s_ip, ip);
    if (s_pill && (changed || st != s_net_st)) pill_place(ip);
    if (st == s_net_st) return;
    s_net_st = st;
    ui_icon_set(s_net_ic, st == 3 ? UI_IC_WIFI0 : UI_IC_WIFI3, st == 0 ? UI_C_ACCENT : st == 3 ? UI_C_T3 : UI_C_T2);
    if (!s_net) return;   // 内核主页只有胶囊
    const char *st_txt = L(st_zh[st], st_en[st]);
    mq_if(s_net, st_txt);
    ui_crystal_set_color(s_dot, st == 0 ? UI_C_OK : st == 3 ? UI_C_T3 : UI_C_ACCENT);
    // 状态点在文字左边 12 px（圆心），地址到点前 8 px 为止
    const int32_t cx = CX(296) - ui_text_w(st_txt, UI_FONT_SMALL) - 12;
    lv_obj_set_x(s_dot, cx - 4);
    lv_obj_set_width(s_ip, cx - 4 - 8 - CX(42));
}

// A、C 的网络：在线冰蓝 / 薄荷绿，连接中、配网中次要色，未联网空心最弱色（C 的「NET」字跟着点变色）
static void net_dot_update(const ui_model_t *m)
{
    const int st = m->net.state;
    if (st == s_net_st) return;
    s_net_st = st;
    const lv_color_t c = st == UI_NET_ONLINE ? UI_C_ACCENT : st == UI_NET_OFFLINE ? UI_C_T3 : UI_C_T2;
    dot_look(s_dot, c, st == UI_NET_OFFLINE);
    if (s_net) ui_color_if(s_net, c);
}

// 冒号每 500 ms 亮暗交替（只重画冒号，相位由 ui_model 算）；没对时一直暗。跟着已显示的数字：还是「--」时不闪
static void colon_update(const ui_model_t *m)
{
    const int ph = s_synced == 1 && m->clock.colon_on ? 0 : 1;
    if (ph == s_colon_ph) return;
    s_colon_ph = ph;
    lv_obj_set_style_text_color(s_colon, ph ? UI_C_T3 : UI_C_T1, 0);
}

// 没到期 = 下一刻在 (now, now + 1000] 里。只看这 1 秒的窗口：0（刚复位）、主页藏了很久留下的旧值都算到期，
// 不会像「(int32_t)(now - next) < 0」那样开机 24.8 天后把 0 或旧值当成将来、停走 24.8 天
static bool second_due(uint32_t now)
{
    const uint32_t left = s_home_next - now;
    if (s_home_next && left != 0 && left <= 1000) return false;
    s_home_next = now + 1000;
    return true;
}

// 恢复主页与 B（只在主页显示时调：stick_ui.c 按 m->home.want 先藏、先挡）
static void home_update(const ui_model_t *m, uint32_t now)
{
    colon_update(m);
    if (!second_due(now)) return;
    clock_hm(m, false);
    date_update(m, s_kind == 'b');
    net_update(m, now);
}

// B：提示条（y 130 起，折两行时往上长）落在日期与网络胶囊上，玻璃面透出底下的字。提示条在（入场、显示、淡出）
// 期间藏起日期与胶囊，主页只剩时钟，同样张（tools/ui_styles.py 的 toast() 叠在只有时钟、日期的主页上）
static void home_b_update(const ui_model_t *m, uint32_t now)
{
    const int t = m->toast.phase != UI_TOAST_NONE;
    if (t != s_b_toast) {
        s_b_toast = t;
        lv_obj_t *const o[] = {s_date, s_pill, s_net_ic, s_ip};
        for (size_t i = 0; i < sizeof(o) / sizeof(o[0]); i++) lv_obj_set_hidden(o[i], t);
    }
    badge_update(m);
    home_update(m, now);
}

static void home_a_update(const ui_model_t *m, uint32_t now)
{
    badge_update(m);
    colon_update(m);
    if (!second_due(now)) return;
    clock_hm(m, false);
    date_update(m, true);
    net_dot_update(m);
}

static void home_c_update(const ui_model_t *m, uint32_t now)
{
    static const char *const wd[7] = {UI_T20("周日"), UI_T20("周一"), UI_T20("周二"), UI_T20("周三"),
                                      UI_T20("周四"), UI_T20("周五"), UI_T20("周六")};
    static const char *const wd_en[7] = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"};
    badge_update(m);
    colon_update(m);
    // 秒刻度跟着快照里的秒走（每个刷新周期看一次，只重画变了的格）；时区变了才重排
    const bool synced = m->clock.synced;
    c_ticks_set(synced ? m->clock.sec % C_TICK_N : -1);
    c_tz_set(m->clock.utc_off_min);
    if (!second_due(now)) return;
    char d[16] = "----------";
    if (synced) snprintf(d, sizeof(d), "%04u-%02d-%02d", m->clock.year % 10000u, m->clock.mon % 12 + 1, m->clock.mday % 32);
    if (ui_text_if(s_date, d)) {
        ui_color_if(s_date, synced ? UI_C_T2 : UI_C_T3);
        ui_color_if(s_wday, synced ? UI_C_T2 : UI_C_T3);
    }
    ui_text_if(s_wday, synced ? L(wd[m->clock.wday % 7], wd_en[m->clock.wday % 7]) : L(UI_T20("未对时"), "NOT SYNCED"));
    clock_hm(m, true);
    net_dot_update(m);
}

// 容器已清：丢掉对象指针（缓存由 build 开头的 state_reset 复位）；A、C 把容器的溢出设置复原
static void home_destroy(void)
{
    if (s_kind == 'a' || s_kind == 'c') box_overflow(s_box, false);
    s_box = NULL;
    s_hh = s_colon = s_mm = s_date = s_ver = NULL;
    s_net_ic = s_ip = s_dot = s_net = s_pill = NULL;
    s_wday = s_tz = s_ticks = NULL;
    s_badge = NULL;
}

// 换语言、换主题：rebuild 空，由 stick_ui.c 清掉主页容器再 build（同原来的 ui_lang_apply）
const ui_view_t ui_view_home = {
    .name = "home", .layer = UI_LAYER_SCREEN, .build = home_build, .update = home_update, .destroy = home_destroy,
};

const ui_view_t ui_view_home_b = {
    .name = "home.b", .layer = UI_LAYER_SCREEN, .build = home_b_build, .update = home_b_update, .destroy = home_destroy,
};

const ui_view_t ui_view_home_a = {
    .name = "home.a", .layer = UI_LAYER_SCREEN, .build = home_a_build, .update = home_a_update, .destroy = home_destroy,
};

const ui_view_t ui_view_home_c = {
    .name = "home.c", .layer = UI_LAYER_SCREEN, .build = home_c_build, .update = home_c_update, .destroy = home_destroy,
};
