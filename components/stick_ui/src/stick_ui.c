// 系统界面核心：状态模型、状态栏、提示条、安全描边、主页、灯珠视图、背光。
// 线程模型：状态回调（状态任务）只改内存模型并置脏；LVGL 定时器（LVGL 任务内，已持锁）每 50 ms 把模型画出来。
// 画法照水晶样张（tools/ui_mockup.py --crystal：status_bar、toast、hid_glow、home）。
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "stick_display.h"
#include "stick_led.h"
#include "ui_priv.h"

static const char *TAG = "ui";

LV_FONT_DECLARE(ui_font_20);
LV_FONT_DECLARE(ui_font_24);
LV_FONT_DECLARE(ui_font_32);
LV_FONT_DECLARE(ui_font_48);

#define TICK_MS          50
#define TOAST_MS         2500
#define TOAST_QUEUE      6
#define TOAST_H          42
#define TOAST_TEXT_W     (UI_W - 16 - 64)  // 提示条文字最宽：屏宽减两侧 8 px、球与左右留白 64
#define BAR_SLOTS        4
#define BL_ON            80
#define BL_DIM           20
#define BL_FADE_MS       400
#define IDLE_DIM_MS      (60 * 1000)
#define IDLE_OFF_MS      (300 * 1000)

// ---------- 静态表 ----------
static const uint8_t s_led[STATUS__COUNT] = {
#define STATUS(id, kind, view, prio, led, icon, text, text_en) [STATUS_##id] = UI_LED_##led,
#include "status_map.def"
#undef STATUS
};

ui_led_sig_t ui_led_of(status_id_t id) { return id < STATUS__COUNT ? (ui_led_sig_t)s_led[id] : UI_LED_NONE; }

// 事件细节：组件上报的是机器代码（接口与日志照旧用它），界面上按界面语言换成文字；不认识的原样显示
static const struct {
    status_id_t id;
    const char *code;
    const char *text, *text_en;
} s_detail_text[] = {
    {STATUS_HID_STOPPED,     "boot",          UI_T24("BOOT 键"),          "BOOT button"},
    {STATUS_HID_STOPPED,     "host",          UI_T24("主机"),             "Host"},
    {STATUS_HID_STOPPED,     "lease",         UI_T24("租约到期"),         "Lease expired"},
    {STATUS_HID_STOPPED,     "usb",           UI_T24("USB 断开"),         "USB disconnected"},
    {STATUS_CRASH_RECOVERED, "panic",         UI_T24("程序崩溃"),         "Panic"},
    {STATUS_CRASH_RECOVERED, "int_wdt",       UI_T24("中断看门狗"),       "Interrupt watchdog"},
    {STATUS_CRASH_RECOVERED, "task_wdt",      UI_T24("任务看门狗"),       "Task watchdog"},
    {STATUS_CRASH_RECOVERED, "wdt",           UI_T24("看门狗"),           "Watchdog"},
    {STATUS_OTA_FAILED,      "bad_body",      UI_T24("数据不完整"),       "Incomplete data"},
    {STATUS_OTA_FAILED,      "bad_image",     UI_T24("镜像无效"),         "Invalid image"},
    {STATUS_OTA_FAILED,      "body_mismatch", UI_T24("校验不符"),         "Checksum mismatch"},
    {STATUS_OTA_FAILED,      "no_memory",     UI_T24("内存不足"),         "Out of memory"},
    {STATUS_OTA_FAILED,      "no_slot",       UI_T24("没有可用分区"),     "No free slot"},
    {STATUS_OTA_FAILED,      "ota_begin",     UI_T24("无法开始写入"),     "Can't start writing"},
    {STATUS_OTA_FAILED,      "set_boot",      UI_T24("无法切换启动分区"), "Can't switch boot slot"},
    {STATUS_OTA_FAILED,      "wrong_project", UI_T24("固件不匹配"),       "Wrong firmware"},
    {STATUS_OTA_FAILED,      "wrong_key",     UI_T24("签名密钥不同"),     "Different signing key"},
};

static const char *slot_text(const char *label)
{
    if (strcmp(label, "kernel_a") == 0) return L(UI_T24("内核 A"), "Kernel A");
    if (strcmp(label, "kernel_b") == 0) return L(UI_T24("内核 B"), "Kernel B");
    if (strcmp(label, "rescue") == 0) return L(UI_T24("恢复固件"), "Rescue firmware");
    return label;
}

const char *ui_detail_text(status_id_t id, const char *detail)
{
    if (!detail) return "";
    if (id == STATUS_OTA_WRITTEN || id == STATUS_OTA_RECEIVING) return slot_text(detail);
    for (size_t i = 0; i < sizeof(s_detail_text) / sizeof(s_detail_text[0]); i++)
        if (s_detail_text[i].id == id && strcmp(s_detail_text[i].code, detail) == 0)
            return L(s_detail_text[i].text, s_detail_text[i].text_en);
    return detail;
}

const char *ui_status_text(status_id_t id)
{
    const status_info_t *in = status_info(id);
    return in ? L(in->text, in->text_en) : "";
}

lv_color_t ui_color_of(status_id_t id)
{
    if (id == STATUS_WIFI_OFFLINE) return UI_C_T3;
    if (id == STATUS_WIFI_CONNECTING) return UI_C_T2;
    if (id == STATUS_OTA_PENDING || id == STATUS_HID_STOPPED) return UI_C_AMBER;
    switch (ui_led_of(id)) {
    case UI_LED_FAULT: return UI_C_RED;
    case UI_LED_RESCUE:
    case UI_LED_HID: return UI_C_AMBER;
    case UI_LED_PROVISION:
    case UI_LED_BUSY:
    case UI_LED_IDENTIFY: return UI_C_ACCENT;
    default: break;
    }
    if (status_info(id)->kind == STATUS_KIND_EVENT && ui_icon_of(id) == UI_IC_CHECK) return UI_C_OK;
    return UI_C_T1;
}

// 事件在页面 / 灯珠上停留多久
static uint32_t event_page_ms(status_id_t id)
{
    switch (id) {
    case STATUS_IDENTIFY: return 5000;
    case STATUS_REBOOTING: return 15000;
    default: return 3000;
    }
}
static uint32_t event_led_ms(status_id_t id)
{
    return id == STATUS_IDENTIFY ? 5000 : 3000;
}

// ---------- 模型 ----------
typedef struct {
    bool     on;
    int32_t  value;
    char     detail[STATUS_DETAIL_MAX];
    uint32_t seq;
} st_t;
typedef struct {
    uint32_t page_until, led_until;
    int32_t  value;
    char     detail[STATUS_DETAIL_MAX];
    uint32_t seq;
} ev_t;
typedef struct {
    status_id_t id;
    char        detail[STATUS_DETAIL_MAX];
} toast_t;

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static st_t s_st[STATUS__COUNT];
static ev_t s_ev[STATUS__COUNT];
static toast_t s_tq[TOAST_QUEUE];
static int s_tq_head, s_tq_count;
static uint32_t s_seq;
static volatile bool s_home_want = true;
static volatile uint32_t s_last_activity;

// 只在 LVGL 任务里用的快照
static st_t s_st_snap[STATUS__COUNT];
static ev_t s_ev_snap[STATUS__COUNT];

static ui_mode_t s_mode;
static char s_name[32];
const ui_mon_hooks_t *g_ui_mon;   // 监视页登记数据源后才有
static bool s_inited;

ui_mode_t ui_mode(void) { return s_mode; }
const char *ui_name(void) { return s_name; }

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static void on_status(const status_msg_t *m, void *ctx)
{
    (void)ctx;
    const status_info_t *in = status_info(m->id);
    if (!in) return;
    uint32_t now = now_ms();
    taskENTER_CRITICAL(&s_mux);
    uint32_t seq = ++s_seq;
    if (m->op == STATUS_OP_SET) {
        st_t *s = &s_st[m->id];
        s->on = true;
        s->value = m->value;
        memcpy(s->detail, m->detail, sizeof(s->detail));
        s->seq = seq;
    } else if (m->op == STATUS_OP_CLEAR) {
        s_st[m->id].on = false;
    } else {
        ev_t *e = &s_ev[m->id];
        e->page_until = in->view == STATUS_VIEW_PAGE ? now + event_page_ms(m->id) : 0;
        e->led_until = ui_led_of(m->id) != UI_LED_NONE ? now + event_led_ms(m->id) : 0;
        e->value = m->value;
        memcpy(e->detail, m->detail, sizeof(e->detail));
        e->seq = seq;
        if (in->view == STATUS_VIEW_TOAST) {
            if (s_tq_count == TOAST_QUEUE) {  // 满了丢最旧的
                s_tq_head = (s_tq_head + 1) % TOAST_QUEUE;
                s_tq_count--;
            }
            toast_t *t = &s_tq[(s_tq_head + s_tq_count) % TOAST_QUEUE];
            t->id = m->id;
            memcpy(t->detail, m->detail, sizeof(t->detail));
            s_tq_count++;
        }
    }
    taskEXIT_CRITICAL(&s_mux);
}

void ui_activity(void)
{
    s_last_activity = now_ms();
}

// ---------- 小工具 ----------
lv_obj_t *ui_box(lv_obj_t *parent)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_scrollable(o, false);
    lv_obj_set_clickable(o, false);
    return o;
}

lv_obj_t *ui_label(lv_obj_t *parent, const lv_font_t *font, lv_color_t color, const char *text)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, color, 0);
    lv_label_set_text(l, text ? text : "");
    return l;
}

// 标签高度定为 lines 行（按它自己的字体行高）。DOTS 模式只在高度固定时才截断加省略号；
// 高度随内容时长文本会折行撑高，在定高的容器里就被裁掉——单行标签一律用它定成 1 行。
void ui_label_lines(lv_obj_t *l, int lines)
{
    const lv_font_t *f = lv_obj_get_style_text_font(l, LV_PART_MAIN);
    lv_obj_set_height(l, lines * lv_font_get_line_height(f) + (lines - 1) * lv_obj_get_style_text_line_space(l, LV_PART_MAIN));
}

// 跑马灯：放得下不动；放不下先停 UI_MARQUEE_PAUSE 看开头，再按 UI_MARQUEE_PX_S 向左循环滚，
// 首尾之间空 LV_LABEL_WAIT_CHAR_COUNT 个空格宽，每圈滚完再停一下（样张 out/ui/scroll/）。
// LVGL 按速度算的时长封顶约 10 秒（长名字会越滚越快），所以时长按文字宽度自己算，定成毫秒
#define UI_MARQUEE_PX_S   40
#define UI_MARQUEE_PAUSE  1500

void ui_label_marquee(lv_obj_t *l)
{
    static lv_anim_t tmpl;   // 只取 act_time（首次停顿）、repeat_delay、repeat_cnt
    static bool inited;
    if (!inited) {
        lv_anim_init(&tmpl);
        tmpl.act_time = -UI_MARQUEE_PAUSE;
        tmpl.repeat_delay = UI_MARQUEE_PAUSE;
        tmpl.repeat_cnt = LV_ANIM_REPEAT_INFINITE;
        inited = true;
    }
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_SCROLL_CIRCULAR);
    lv_obj_set_style_anim(l, &tmpl, 0);
}

void ui_marquee_text(lv_obj_t *l, const char *s)
{
    const lv_font_t *f = lv_obj_get_style_text_font(l, LV_PART_MAIN);
    lv_point_t sz;
    lv_text_get_size(&sz, s, f, 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    const int32_t d = sz.x + lv_font_get_glyph_width(f, ' ', ' ') * LV_LABEL_WAIT_CHAR_COUNT;
    lv_obj_set_style_anim_duration(l, (uint32_t)(d * 1000 / UI_MARQUEE_PX_S), 0);
    lv_label_set_text(l, s);
}

// DOTS 标签会就地改写文字（加省略号），比较要用缓存
static void set_text_if(lv_obj_t *l, char *cache, size_t cache_len, const char *text)
{
    if (strncmp(cache, text, cache_len) == 0) return;
    strncpy(cache, text, cache_len - 1);
    cache[cache_len - 1] = 0;
    lv_label_set_text(l, text);
}

// 非 DOTS 标签：直接和现有文字比；变了返回 true
static bool text_if(lv_obj_t *l, const char *text)
{
    if (strcmp(lv_label_get_text(l), text) == 0) return false;
    lv_label_set_text(l, text);
    return true;
}

static void color_if(lv_obj_t *l, lv_color_t c)
{
    if (!lv_color_eq(lv_obj_get_style_text_color(l, 0), c)) lv_obj_set_style_text_color(l, c, 0);
}

static int32_t text_w(const char *s, int size)
{
    lv_point_t p;
    lv_text_get_size(&p, s, ui_font(size), 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    return p.x;
}

// 按基线摆的单行标签
static lv_obj_t *lbl_at(lv_obj_t *parent, int size, lv_color_t c, int32_t x, int32_t base, const char *text)
{
    lv_obj_t *l = ui_label(parent, ui_font(size), c, text);
    ui_label_base(l, x, base);
    return l;
}

// 右对齐到 right 的单行标签（定宽 w，超出裁掉）
static lv_obj_t *lbl_right(lv_obj_t *parent, int size, lv_color_t c, int32_t right, int32_t base, int32_t w,
                           const char *text)
{
    lv_obj_t *l = lbl_at(parent, size, c, right - w, base, text);
    lv_obj_set_width(l, w);
    lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_CLIP);
    ui_label_lines(l, 1);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_RIGHT, 0);
    return l;
}

// 内置子集字体的内存副本：完整字库从存储区载入后挂到 fallback 上（子集 → 完整字库 → 基础回落）。
// 基础回落：20、24 档是同号 Montserrat（图标）；32 档用 Montserrat 24 的图标；
// 48 档子集只有数字，没有完整字库时其它字回落到 32 档，再到图标。
// 救援固件关掉 Montserrat 24（分区紧），24、32 档的图标也回落到 20 号。
#if CONFIG_LV_FONT_MONTSERRAT_24
#define ICON_FONT_BIG (&lv_font_montserrat_24)
#else
#define ICON_FONT_BIG (&lv_font_montserrat_20)
#endif
enum { F20, F24, F32, F48, F_COUNT };
static const int s_font_size[F_COUNT] = {UI_FONT_SMALL, UI_FONT_BODY, UI_FONT_TITLE, UI_FONT_HUGE};
static lv_font_t s_font[F_COUNT];
static const lv_font_t *s_font_base[F_COUNT];
static bool s_font_ready;

static void fonts_prepare(void)
{
    if (s_font_ready) return;
    s_font[F20] = ui_font_20;
    s_font[F24] = ui_font_24;
    s_font[F32] = ui_font_32;
    s_font[F48] = ui_font_48;
    s_font_base[F20] = &lv_font_montserrat_20;
    s_font_base[F24] = ICON_FONT_BIG;
    s_font_base[F32] = ICON_FONT_BIG;
    s_font_base[F48] = &s_font[F32];
    for (int i = 0; i < F_COUNT; i++) s_font[i].fallback = s_font_base[i];
    s_font_ready = true;
}

static int font_slot(int size)
{
    int slot = F20;
    for (int i = 0; i < F_COUNT; i++)
        if (size >= s_font_size[i]) slot = i;
    return slot;
}

const lv_font_t *ui_font(int size)
{
    fonts_prepare();
    return &s_font[font_slot(size)];
}

void ui_font_register(int size, lv_font_t *full)
{
    fonts_prepare();
    const int i = font_slot(size);
    if (s_font_size[i] != size) {
        ESP_LOGW(TAG, "ui_font_register: unsupported size %d", size);
        return;
    }
    // 48 档的完整字库本身就全，基础回落只要图标
    if (full && !full->fallback) full->fallback = i == F48 ? ICON_FONT_BIG : s_font_base[i];
    s_font[i].fallback = full ? full : s_font_base[i];
    lv_obj_report_style_change(NULL);  // 已有标签按新字形重排
}

// ---------- 状态栏（layer_top，不铺底）：左名字，右 18 号图标从右往左排，最高优先级贴右 ----------
#define BAR_BASE  19   // 名字基线
#define BAR_IC    18
#define BAR_GAP   8    // 图标间距（中心距 26）
#define PILL_H    19

static lv_obj_t *s_bar, *s_badge, *s_name_lbl, *s_pill, *s_pill_lbl;
static lv_obj_t *s_slot[BAR_SLOTS];
static char s_name_shown[UI_MON_NAME_MAX + 1];   // 状态栏左边现在显示的名字
static int32_t s_badge_w;

static void bar_create(void)
{
    s_bar = ui_box(lv_layer_top());
    lv_obj_set_size(s_bar, UI_W, UI_BAR_H);
    lv_obj_set_overflow_visible(s_bar, true);   // 徽标投光伸到栏外

    const char *badge = ui_status_text(STATUS_RESCUE_MODE);
    s_badge = ui_chip(s_bar, UI_M, 2, UI_C_AMBER, badge);
    s_badge_w = ui_chip_width(badge);
    lv_obj_set_hidden(s_badge, true);

    s_name_lbl = ui_label(s_bar, ui_font(UI_FONT_SMALL), UI_C_T2, s_name);
    snprintf(s_name_shown, sizeof(s_name_shown), "%s", s_name);
    ui_label_marquee(s_name_lbl);   // 名字（宏名、应用名）放不下就滚，不加省略号
    ui_marquee_text(s_name_lbl, s_name);
    ui_label_lines(s_name_lbl, 1);
    ui_label_base(s_name_lbl, UI_M, BAR_BASE);

    for (int i = 0; i < BAR_SLOTS; i++) {
        s_slot[i] = ui_icon(s_bar, UI_IC_NONE, BAR_IC, UI_C_T2);
        lv_obj_set_y(s_slot[i], 12 - BAR_IC / 2);
    }

    // 待确认倒计时：半透明冰蓝小胶囊，刷新图标 + 秒数
    s_pill = ui_box(s_bar);
    lv_obj_set_overflow_visible(s_pill, true);
    lv_obj_set_pos(s_pill, 0, 3);
    lv_obj_set_height(s_pill, PILL_H);
    lv_obj_set_style_radius(s_pill, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_pill, UI_C_ACCENT, 0);
    lv_obj_set_style_bg_opa(s_pill, 46, 0);
    lv_obj_set_pos(ui_icon(s_pill, UI_IC_REFRESH, BAR_IC, UI_C_ACCENT), 3, 0);
    s_pill_lbl = lbl_at(s_pill, UI_FONT_SMALL, UI_C_ACCENT, 24, BAR_BASE - 3, "");
    lv_obj_set_hidden(s_pill, true);
}

// 换语言：只有恢复模式徽标带字
static void bar_relang(void)
{
    const char *badge = ui_status_text(STATUS_RESCUE_MODE);
    ui_chip_set(s_badge, UI_C_AMBER, badge);
    s_badge_w = ui_chip_width(badge);
}

// 状态栏图标与颜色
static ui_icon_t bar_icon(int id, uint32_t now, lv_color_t *c)
{
    switch (id) {
    case STATUS_WIFI_UP:         *c = UI_C_ACCENT; return UI_IC_WIFI3;
    case STATUS_WIFI_CONNECTING: *c = UI_C_T2; return (ui_icon_t)(UI_IC_WIFI1 + now / 400 % 3);   // 格数 1→2→3 循环
    case STATUS_WIFI_OFFLINE:    *c = UI_C_T3; return UI_IC_WIFI0;
    case STATUS_HID_ARMED:       *c = UI_C_AMBER; return UI_IC_UNLOCK;
    case STATUS_HID_ACTIVE:      *c = UI_C_AMBER; return UI_IC_KEYBOARD;
    case STATUS_FAULT:           *c = UI_C_RED; return UI_IC_ALERT;
    case STATUS_OTA_PENDING:     *c = UI_C_ACCENT; return UI_IC_REFRESH;   // 没有倒计时
    default:                     *c = ui_color_of(id); return ui_icon_of(id);
    }
}

static void bar_update(uint32_t now)
{
    lv_obj_set_hidden(s_bar, ui_pages_fullscreen());   // 开机页整屏时不显示

    const bool mon = g_ui_mon && g_ui_mon->visible();
    const char *name = s_name;
    if (mon) {
        const char *n = g_ui_mon->bar_name();
        if (n && n[0]) name = n;
    }
    if (strcmp(s_name_shown, name) != 0) {
        snprintf(s_name_shown, sizeof(s_name_shown), "%s", name);
        ui_marquee_text(s_name_lbl, s_name_shown);
    }
    color_if(s_name_lbl, mon ? UI_C_T1 : UI_C_T2);

    const bool badge = s_mode == UI_MODE_RESCUE || s_st_snap[STATUS_RESCUE_MODE].on;
    lv_obj_set_hidden(s_badge, !badge);

    // 选出 BAR 类的置位状态，按 prio 高到低（同级新的在前），最多 BAR_SLOTS 个
    int pick[BAR_SLOTS], n = 0;
    bool used[STATUS__COUNT] = {0};
    for (int k = 0; k < BAR_SLOTS; k++) {
        int best = -1;
        for (int i = 0; i < STATUS__COUNT; i++) {
            const status_info_t *in = status_info(i);
            if (used[i] || !s_st_snap[i].on || in->view != STATUS_VIEW_BAR || i == STATUS_RESCUE_MODE) continue;
            if (best < 0 || in->prio > status_info(best)->prio ||
                (in->prio == status_info(best)->prio && s_st_snap[i].seq > s_st_snap[best].seq)) best = i;
        }
        if (best < 0) break;
        used[best] = true;
        pick[n++] = best;
    }

    // 从右往左摆：pick[0] 优先级最高，贴右边
    int32_t right = UI_W - UI_M;
    bool pill = false;
    for (int k = 0; k < BAR_SLOTS; k++) {
        lv_obj_t *ic = s_slot[k];
        if (k >= n) {
            ui_icon_set(ic, UI_IC_NONE, UI_C_T2);
            continue;
        }
        const int id = pick[k];
        if (id == STATUS_OTA_PENDING && s_st_snap[id].value >= 0) {
            char txt[16];
            snprintf(txt, sizeof(txt), "%lds", (long)s_st_snap[id].value);
            text_if(s_pill_lbl, txt);
            const int32_t w = text_w(txt, UI_FONT_SMALL) + 30;
            lv_obj_set_width(s_pill, w);
            lv_obj_set_x(s_pill, right - w);
            right -= w + BAR_GAP;
            pill = true;
            ui_icon_set(ic, UI_IC_NONE, UI_C_T2);
            continue;
        }
        lv_color_t c;
        const ui_icon_t icn = bar_icon(id, now, &c);
        ui_icon_set(ic, icn, c);
        lv_obj_set_x(ic, right - BAR_IC);
        right -= BAR_IC + BAR_GAP;
    }
    lv_obj_set_hidden(s_pill, !pill);

    // 名字：恢复模式徽标右边 8 px 起，到最左图标前 8 px 止
    const int32_t nx = badge ? UI_M + s_badge_w + 8 : UI_M;
    lv_obj_set_x(s_name_lbl, nx);
    lv_obj_set_width(s_name_lbl, LV_MAX(0, right - nx));
}

// ---------- 提示条（layer_top）：底部浮起的水晶胶囊，左球 + 文字 + 底边倒计时细线 ----------
static lv_obj_t *s_toast, *s_toast_ball, *s_toast_icon, *s_toast_lbl, *s_toast_line;
static uint32_t s_toast_until;
static bool s_toast_on, s_toast_fading;
static toast_t s_toast_cur;   // 正在显示的那条（换语言时重排）
static int32_t toast_layout(const toast_t *t);

static void anim_y(void *o, int32_t v) { lv_obj_set_style_translate_y(o, v, 0); }
static void anim_opa(void *o, int32_t v) { lv_obj_set_style_opa(o, (lv_opa_t)LV_CLAMP(0, v, 255), 0); }
static void anim_w(void *o, int32_t v) { lv_obj_set_width(o, v); }
static void anim_opa_done(lv_anim_t *a) { lv_obj_remove_local_style_prop(a->var, LV_STYLE_OPA, 0); }

static void anim_go(void *var, lv_anim_exec_xcb_t cb, int32_t from, int32_t to, uint32_t ms, lv_anim_path_cb_t path,
                    lv_anim_completed_cb_t done)
{
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, var);
    lv_anim_set_exec_cb(&a, cb);
    lv_anim_set_values(&a, from, to);
    lv_anim_set_duration(&a, ms);
    lv_anim_set_path_cb(&a, path);
    if (done) lv_anim_set_completed_cb(&a, done);
    lv_anim_start(&a);
}

static void toast_create(void)
{
    s_toast = ui_crystal(lv_layer_top(), 0, 0, 100, TOAST_H, TOAST_H / 2, lv_color_hex(UI_HEX_TOAST), UI_XTL_SOFT);
    // 黑色投影：set_glow 把阴影色设成本色，之后改回黑
    ui_crystal_set_glow(s_toast, 200);
    lv_obj_set_style_shadow_color(s_toast, lv_color_black(), 0);
    lv_obj_set_style_shadow_offset_y(s_toast, 6, 0);
    lv_obj_set_style_shadow_spread(s_toast, -2, 0);
    // 子对象坐标按内容区（外框内缩 o）算，下面按样张的外框坐标减 o
    const int32_t o = lv_obj_get_style_space_left(s_toast, 0);
    s_toast_ball = ui_ball(s_toast, 22 - o, TOAST_H / 2 - o, 14, UI_C_AMBER, 0);
    s_toast_icon = ui_icon(s_toast_ball, UI_IC_NONE, 18, UI_C_INK);
    lv_obj_center(s_toast_icon);
    s_toast_lbl = ui_label(s_toast, ui_font(UI_FONT_BODY), UI_C_T1, "");
    lv_label_set_long_mode(s_toast_lbl, LV_LABEL_LONG_MODE_DOTS);
    ui_label_base(s_toast_lbl, 44 - o, 29 - o);
    s_toast_line = ui_box(s_toast);
    lv_obj_set_height(s_toast_line, 2);
    lv_obj_set_style_radius(s_toast_line, 1, 0);
    lv_obj_set_style_bg_opa(s_toast_line, 204, 0);
    lv_obj_set_hidden(s_toast, true);
}

static void toast_update(uint32_t now)
{
    if (s_toast_on && (int32_t)(now - s_toast_until) >= 0) {
        if (!s_toast_fading) {   // 到时：淡出，淡完再取下一条
            s_toast_fading = true;
            s_toast_until = now + UI_ANIM_FADE;
            ui_anim_fade_out(s_toast, true);
            return;
        }
        s_toast_on = s_toast_fading = false;
        lv_anim_delete(s_toast, NULL);
        lv_anim_delete(s_toast_line, NULL);
        lv_obj_set_hidden(s_toast, true);
        lv_obj_remove_local_style_prop(s_toast, LV_STYLE_OPA, 0);
    }
    if (s_toast_on) return;
    toast_t t;
    bool have = false;
    // 监视页开着时「HID 已急停」由监视页的停止面板显示，不再弹提示条
    const bool mon = g_ui_mon && g_ui_mon->visible();
    taskENTER_CRITICAL(&s_mux);
    while (s_tq_count) {
        t = s_tq[s_tq_head];
        s_tq_head = (s_tq_head + 1) % TOAST_QUEUE;
        s_tq_count--;
        if (mon && t.id == STATUS_HID_STOPPED) continue;
        have = true;
        break;
    }
    taskEXIT_CRITICAL(&s_mux);
    if (!have) return;
    s_toast_cur = t;
    const int32_t w = toast_layout(&t);

    // 倒计时细线：与球同色，TOAST_MS 里从全宽线性缩到 0
    lv_anim_delete(s_toast_line, NULL);
    anim_go(s_toast_line, anim_w, w - 42, 0, TOAST_MS, lv_anim_path_linear, NULL);

    // 入场：从下方 22 px 上浮到位（轻微回弹）并淡入
    lv_anim_delete(s_toast, NULL);
    lv_obj_set_style_opa(s_toast, LV_OPA_TRANSP, 0);
    lv_obj_set_style_translate_y(s_toast, 22, 0);
    anim_go(s_toast, anim_y, 22, 0, UI_ANIM_TOAST, lv_anim_path_overshoot, NULL);
    anim_go(s_toast, anim_opa, 0, 255, UI_ANIM_TOAST * 5 / 8, lv_anim_path_ease_out, anim_opa_done);
    lv_obj_set_hidden(s_toast, false);
    s_toast_on = true;
    s_toast_fading = false;
    s_toast_until = now + TOAST_MS;
}

// 换语言：正在显示的提示条按新语言重排（不重放入场，倒计时照旧）
static void toast_relang(void)
{
    if (s_toast_on && !s_toast_fading) toast_layout(&s_toast_cur);
}

// 提示条的文字、尺寸、颜色（不含动画）；返回宽度
static int32_t toast_layout(const toast_t *tp)
{
    const toast_t t = *tp;
    char txt[STATUS_DETAIL_MAX + 48];
    const char *title = ui_status_text(t.id);
    if (t.detail[0]) snprintf(txt, sizeof(txt), "%s · %s", title, ui_detail_text(t.id, t.detail));
    else snprintf(txt, sizeof(txt), "%s", title);
    const lv_color_t c = ui_color_of(t.id);
    ui_crystal_set_color(s_toast_ball, c);
    ui_icon_set(s_toast_icon, ui_icon_of(t.id), ui_on_color(c));
    lv_label_set_text(s_toast_lbl, txt);

    // 按文字定尺寸：一行放得下就一行；放不下折两行，再长的在第二行末尾加省略号
    lv_point_t sz;
    const lv_font_t *f = ui_font(UI_FONT_BODY);
    const int32_t lh = lv_font_get_line_height(f);
    lv_text_get_size(&sz, txt, f, 0, 0, TOAST_TEXT_W, LV_TEXT_FLAG_NONE);
    const int lines = sz.y > lh ? 2 : 1;
    const int32_t w = (lines > 1 ? TOAST_TEXT_W : sz.x) + 64, h = TOAST_H + (lines - 1) * lh;
    lv_obj_set_width(s_toast_lbl, w - 64);
    ui_label_lines(s_toast_lbl, lines);
    ui_crystal_set_size(s_toast, w, h);
    lv_obj_set_style_shadow_width(s_toast, 12, 0);   // set_size 会按高度重算
    lv_obj_set_pos(s_toast, (UI_W - w) / 2, UI_H - h - 8);
    const int32_t o = lv_obj_get_style_space_left(s_toast, 0);
    lv_obj_set_y(s_toast_ball, h / 2 - 14 - o);
    // 故障类亮边改红
    if (ui_led_of(t.id) == UI_LED_FAULT) ui_crystal_set_rim(s_toast, UI_C_RED, 200);
    else ui_crystal_set_rim(s_toast, ui_mix(lv_color_hex(UI_HEX_TOAST), lv_color_white(), 140), 115);

    lv_obj_set_style_bg_color(s_toast_line, c, 0);
    lv_obj_set_pos(s_toast_line, 21 - o, h - 3 - o);
    return w;
}

// ---------- 安全描边（layer_sys，HID 输出中）：四边琥珀柔光向内渐隐 + 整屏圆角细边 ----------
// 呼吸只动四条柔光的外侧不透明度（各自小块重画）；整屏细边是静态的，动它会整屏重画。
#define GLOW_W    9
#define GLOW_LO   60
#define GLOW_HI   130
static lv_obj_t *s_border, *s_glow[4];   // 上、左、下、右
static bool s_border_on;

static void glow_exec(void *var, int32_t v)
{
    (void)var;
    lv_obj_set_style_bg_main_opa(s_glow[0], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_main_opa(s_glow[1], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_grad_opa(s_glow[2], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_grad_opa(s_glow[3], (lv_opa_t)v, 0);
}

static void border_create(void)
{
    s_border = ui_box(lv_layer_sys());
    lv_obj_set_size(s_border, UI_W, UI_H);
    for (int i = 0; i < 4; i++) {
        lv_obj_t *g = s_glow[i] = ui_box(s_border);
        const bool hor = !(i & 1);   // 上下两条横放
        lv_obj_set_size(g, hor ? UI_W : GLOW_W, hor ? GLOW_W : UI_H);
        lv_obj_set_pos(g, i == 3 ? UI_W - GLOW_W : 0, i == 2 ? UI_H - GLOW_W : 0);
        lv_obj_set_style_bg_color(g, UI_C_AMBER, 0);
        lv_obj_set_style_bg_grad_color(g, UI_C_AMBER, 0);
        lv_obj_set_style_bg_grad_dir(g, hor ? LV_GRAD_DIR_VER : LV_GRAD_DIR_HOR, 0);
        lv_obj_set_style_bg_opa(g, LV_OPA_COVER, 0);
        // 上、左：渐变起点在外侧；下、右：终点在外侧
        lv_obj_set_style_bg_main_opa(g, i < 2 ? GLOW_HI : 0, 0);
        lv_obj_set_style_bg_grad_opa(g, i < 2 ? 0 : GLOW_HI, 0);
    }
    lv_obj_t *rim = ui_box(s_border);
    lv_obj_set_size(rim, UI_W, UI_H);
    lv_obj_set_style_radius(rim, 12, 0);
    lv_obj_set_style_border_width(rim, 2, 0);
    lv_obj_set_style_border_color(rim, UI_C_AMBER, 0);
    lv_obj_set_style_border_opa(rim, 230, 0);
    lv_obj_set_hidden(s_border, true);
}

static void border_update(void)
{
    bool on = s_st_snap[STATUS_HID_ACTIVE].on;
    if (on == s_border_on) return;
    s_border_on = on;
    lv_anim_delete(s_border, glow_exec);
    if (on) {   // 呼吸：约 2.4 s 一个来回，无限循环
        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, s_border);
        lv_anim_set_exec_cb(&a, glow_exec);
        lv_anim_set_values(&a, GLOW_HI, GLOW_LO);
        lv_anim_set_duration(&a, 1200);
        lv_anim_set_reverse_duration(&a, 1200);
        lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
        lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
        lv_anim_start(&a);
    } else {
        glow_exec(NULL, GLOW_HI);
    }
    lv_obj_set_hidden(s_border, !on);
}

// ---------- 应用区与主页 ----------
// 主页：大时钟 + 日期星期；下方信息卡：网络（图标、IP、状态点）、版本与构建号、运行时长
// 主页容器在 y=UI_BAR_H，下面的坐标先按样张整屏坐标写，再换算到父对象内容区
static lv_obj_t *s_app, *s_home, *s_hh, *s_colon, *s_mm, *s_date, *s_wday;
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

static void home_build(void);

static void home_create(void)
{
    lv_obj_t *scr = lv_screen_active();
    ui_bg(scr, 0, UI_H);
    lv_obj_set_scrollable(scr, false);

    s_app = ui_box(scr);
    lv_obj_set_size(s_app, UI_W, UI_AREA_H);
    lv_obj_set_pos(s_app, 0, UI_BAR_H);

    s_home = ui_box(scr);
    lv_obj_set_size(s_home, UI_W, UI_AREA_H);
    lv_obj_set_pos(s_home, 0, UI_BAR_H);
    home_build();
}

// 主页内容（s_home 的子对象）。换语言时清掉重建：s_home 本身不动，叠放次序（应用区之上、监视页之下）不变
static void home_build(void)
{
    s_ip_txt[0] = 0;
    s_net_st = s_colon_ph = s_synced = -1;
    s_home_next = 0;
    s_up = NULL;

    // 时钟：时、冒号、分三个标签（冒号略高，单独闪烁）
    s_hh = lbl_at(s_home, UI_FONT_HUGE, UI_C_T3, 14, HY(84), "");
    s_colon = lbl_at(s_home, UI_FONT_HUGE, UI_C_T3, 14, HY(80), ":");
    s_mm = lbl_at(s_home, UI_FONT_HUGE, UI_C_T3, 14, HY(84), "");
    s_date = lbl_right(s_home, UI_FONT_SMALL, UI_C_T2, UI_W - 14, HY(56), 140, "");
    s_wday = lbl_right(s_home, UI_FONT_SMALL, UI_C_T3, UI_W - 14, HY(80), 140, "");

    const bool rescue = s_mode == UI_MODE_RESCUE;
    lv_obj_t *card = ui_card(s_home, 10, HY(96), UI_W - 20, 66);
    if (rescue) ui_crystal_set_rim(card, UI_C_AMBER, 150);
    s_cx = 10 + lv_obj_get_style_space_left(card, 0);
    s_cy = 96 + lv_obj_get_style_space_top(card, 0);

    s_net_ic = ui_icon(card, UI_IC_WIFI3, 18, UI_C_ACCENT);
    lv_obj_set_pos(s_net_ic, CX(30 - 9), CY(115 - 9));
    s_ip = lbl_at(card, UI_FONT_BODY, UI_C_T1, CX(46), CY(124), "");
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
        lv_obj_t *l = lbl_at(card, UI_FONT_SMALL, UI_C_AMBER, CX(22), CY(150), wait);
        const int32_t room = 298 - 22, ww = text_w(wait, UI_FONT_SMALL), vw = text_w(v, UI_FONT_SMALL);
        lv_obj_set_width(l, room);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
        ui_label_lines(l, 1);
        if (ww + 12 + vw <= room) lbl_right(card, UI_FONT_SMALL, UI_C_T3, CX(298), CY(150), 150, v);
    } else {
        char build[17] = {0};
        esp_app_get_elf_sha256(build, 9);
        lbl_at(card, UI_FONT_SMALL, UI_C_T2, CX(22), CY(150), d->version);
        lbl_at(card, UI_FONT_SMALL, UI_C_T3, CX(22) + text_w(d->version, UI_FONT_SMALL) + 8, CY(150), build);
        s_up = lbl_right(card, UI_FONT_SMALL, UI_C_T3, CX(298), CY(150), 140, "");
    }
}

static void clock_update(void)
{
    static const char *const wd[7] = {UI_T20("日"), UI_T20("一"), UI_T20("二"), UI_T20("三"), UI_T20("四"), UI_T20("五"), UI_T20("六")};
    static const char *const wd_en[7] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
    static const char *const mon_en[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    const bool en = ui_lang() == UI_LANG_EN;
    time_t t = time(NULL);
    struct tm tm;
    localtime_r(&t, &tm);
    const int synced = tm.tm_year + 1900 >= 2024;   // 还没对时：时钟停在 1970 年
    char hh[12] = "--", mm[12] = "--", date[32], wday[16] = "";
    snprintf(date, sizeof(date), "%s", L(UI_T20("未对时"), "Time not set"));
    if (synced) {
        snprintf(hh, sizeof(hh), "%d", tm.tm_hour);
        snprintf(mm, sizeof(mm), "%02d", tm.tm_min);
        if (en) {   // 「Dec 1」「Monday」
            snprintf(date, sizeof(date), "%s %d", mon_en[tm.tm_mon % 12], tm.tm_mday);
            snprintf(wday, sizeof(wday), "%s", wd_en[tm.tm_wday % 7]);
        } else {
            snprintf(date, sizeof(date), UI_T20("%d月%d日"), tm.tm_mon + 1, tm.tm_mday);
            snprintf(wday, sizeof(wday), UI_T20("星期%s"), wd[tm.tm_wday % 7]);
        }
    }
    if (synced != s_synced) {
        s_synced = synced;
        color_if(s_hh, synced ? UI_C_T1 : UI_C_T3);
        color_if(s_mm, synced ? UI_C_T1 : UI_C_T3);
    }
    if (text_if(s_hh, hh)) {   // 小时位数变了，冒号和分跟着挪
        const int32_t x = 14 + text_w(hh, UI_FONT_HUGE) + 2;
        lv_obj_set_x(s_colon, x);
        lv_obj_set_x(s_mm, x + text_w(":", UI_FONT_HUGE) + 2);
    }
    text_if(s_mm, mm);
    text_if(s_date, date);
    text_if(s_wday, wday);
}

static void net_update(void)
{
    static const char *const st_zh[4] = {UI_T20("在线"), UI_T20("连接中"), UI_T20("配网中"), UI_T20("未联网")};
    static const char *const st_en[4] = {"Online", "Connecting", "Setup", "Offline"};
    const st_t *up = &s_st_snap[STATUS_WIFI_UP];
    const int st = up->on ? 0 : s_st_snap[STATUS_PROVISIONING].on ? 2 : s_st_snap[STATUS_WIFI_CONNECTING].on ? 1 : 3;
    const char *st_txt = L(st_zh[st], st_en[st]);
    char ip[40];
    if (up->on && up->detail[0]) snprintf(ip, sizeof(ip), "%.39s", up->detail);
    else snprintf(ip, sizeof(ip), "%s", st == 2   ? L(UI_T24("配网中"), "Wi-Fi setup")
                                        : st == 1 ? L(UI_T24("正在连接"), "Connecting")
                                                  : L(UI_T24("未联网"), "Not connected"));
    set_text_if(s_ip, s_ip_txt, sizeof(s_ip_txt), ip);
    if (st == s_net_st) return;
    s_net_st = st;
    const lv_color_t c = st == 0 ? UI_C_OK : st == 3 ? UI_C_T3 : UI_C_ACCENT;
    text_if(s_net, st_txt);
    ui_crystal_set_color(s_dot, c);
    ui_icon_set(s_net_ic, st == 3 ? UI_IC_WIFI0 : UI_IC_WIFI3, st == 0 ? UI_C_ACCENT : st == 3 ? UI_C_T3 : UI_C_T2);
    // 状态点在文字左边 12 px（圆心），IP 到点前 8 px 为止
    const int32_t cx = CX(296) - text_w(st_txt, UI_FONT_SMALL) - 12;
    lv_obj_set_x(s_dot, cx - 5);
    lv_obj_set_width(s_ip, cx - 5 - 8 - CX(46));
}

static void home_update(uint32_t now)
{
    const bool want = s_home_want;
    lv_obj_set_hidden(s_home, !want);
    if (!want) return;
    // 冒号每 500 ms 亮暗交替（只重画冒号）；没对时一直暗
    const int ph = s_synced == 1 ? (int)(now / 500 % 2) : 1;
    if (ph != s_colon_ph) {
        s_colon_ph = ph;
        lv_obj_set_style_text_color(s_colon, ph ? UI_C_T3 : UI_C_T1, 0);
    }
    if ((int32_t)(now - s_home_next) < 0) return;
    s_home_next = now + 1000;

    clock_update();
    net_update();
    if (s_up) {
        const uint32_t s = now / 1000, d = s / 86400, h = s / 3600 % 24, m = s / 60 % 60;
        char up[32];
        if (d) snprintf(up, sizeof(up), L(UI_T20("运行 %lu 天 %lu 时"), "Up %lud %luh"), (unsigned long)d, (unsigned long)h);
        else snprintf(up, sizeof(up), L(UI_T20("运行 %lu:%02lu"), "Up %lu:%02lu"), (unsigned long)h, (unsigned long)m);
        text_if(s_up, up);
    }
}

lv_obj_t *ui_app_root(void) { return s_app; }
lv_obj_t *ui_screen_area(void) { return lv_screen_active(); }
void ui_home_show(bool show) { s_home_want = show; }

// 换语言（ui_lang.c 持 display_lock 时调）：主页清掉重建，状态栏徽标换字，正在显示的提示条重排，当前系统页重建。
// 监视页的文字每个刷新周期按语言重算（只在变了时改），不用管。
void ui_lang_apply(void)
{
    if (!s_inited) return;
    lv_obj_clean(s_home);
    home_build();
    bar_relang();
    toast_relang();
    ui_pages_relang(now_ms());
}

// ---------- 系统页选择 ----------
static void page_update(uint32_t now)
{
    int best = -1;
    uint32_t best_seq = 0;
    int32_t value = -1;
    const char *detail = "";
    for (int i = 0; i < STATUS__COUNT; i++) {
        const status_info_t *in = status_info(i);
        if (in->view != STATUS_VIEW_PAGE) continue;
        bool on;
        uint32_t seq;
        if (in->kind == STATUS_KIND_STATE) {
            on = s_st_snap[i].on;
            seq = s_st_snap[i].seq;
        } else {
            on = s_ev_snap[i].page_until && (int32_t)(now - s_ev_snap[i].page_until) < 0;
            seq = s_ev_snap[i].seq;
        }
        if (!on) continue;
        if (best < 0 || in->prio > status_info(best)->prio || (in->prio == status_info(best)->prio && seq > best_seq)) {
            best = i;
            best_seq = seq;
            value = in->kind == STATUS_KIND_STATE ? s_st_snap[i].value : s_ev_snap[i].value;
            detail = in->kind == STATUS_KIND_STATE ? s_st_snap[i].detail : s_ev_snap[i].detail;
        }
    }
    if (best < 0) ui_pages_hide();
    else ui_pages_show(best, value, detail, now);
}

// ---------- 灯珠视图 ----------
static int s_led_cur = -1;

static void led_update(uint32_t now)
{
    int best = -1;
    uint32_t best_seq = 0;
    for (int i = 0; i < STATUS__COUNT; i++) {
        if (ui_led_of(i) == UI_LED_NONE) continue;
        const status_info_t *in = status_info(i);
        bool on;
        uint32_t seq;
        if (in->kind == STATUS_KIND_STATE) {
            on = s_st_snap[i].on;
            seq = s_st_snap[i].seq;
        } else {
            on = s_ev_snap[i].led_until && (int32_t)(now - s_ev_snap[i].led_until) < 0;
            seq = s_ev_snap[i].seq;
        }
        if (!on) continue;
        if (best < 0 || in->prio > status_info(best)->prio || (in->prio == status_info(best)->prio && seq > best_seq)) {
            best = i;
            best_seq = seq;
        }
    }
    int sig = best < 0 ? UI_LED_NONE : ui_led_of(best);
    if (sig == s_led_cur) return;
    s_led_cur = sig;
    switch (sig) {
    case UI_LED_RESCUE:    led_show(LED_PAT_SLOW, 255, 140, 0); break;
    case UI_LED_PROVISION: led_show(LED_PAT_BREATHE, 0, 90, 255); break;
    case UI_LED_BUSY:      led_show(LED_PAT_FLASH, 0, 200, 200); break;
    case UI_LED_FAULT:     led_show(LED_PAT_BLINK, 255, 0, 0); break;
    case UI_LED_IDENTIFY:  led_show(LED_PAT_FLASH, 255, 255, 255); break;
    case UI_LED_HID:       led_show(LED_PAT_SOLID, 255, 140, 0); break;
    default:               led_show(LED_PAT_OFF, 0, 0, 0); break;
    }
}

// ---------- 背光：目标变了就在 BL_FADE_MS 里渐变过去 ----------
static int s_bl_cur = -1;   // 目标亮度

static void bl_exec(void *var, int32_t v)
{
    (void)var;
    display_backlight((uint8_t)v);
}

static void backlight_update(uint32_t now)
{
    if (ui_pages_visible() || s_toast_on || s_border_on) s_last_activity = now;
    uint32_t idle = now - s_last_activity;
    int target = idle < IDLE_DIM_MS ? BL_ON : idle < IDLE_OFF_MS ? BL_DIM : 0;
    if (target == s_bl_cur) return;
    s_bl_cur = target;
    lv_anim_delete(&s_bl_cur, bl_exec);
    anim_go(&s_bl_cur, bl_exec, display_backlight_get(), target, BL_FADE_MS, lv_anim_path_ease_in_out, NULL);
}

// ---------- 刷新 ----------
static void ui_tick(lv_timer_t *t)
{
    (void)t;
    uint32_t now = now_ms();
    taskENTER_CRITICAL(&s_mux);
    memcpy(s_st_snap, s_st, sizeof(s_st));
    memcpy(s_ev_snap, s_ev, sizeof(s_ev));
    taskEXIT_CRITICAL(&s_mux);

    static uint32_t stop_seq;
    const bool stopped_new = s_ev_snap[STATUS_HID_STOPPED].seq != stop_seq;
    stop_seq = s_ev_snap[STATUS_HID_STOPPED].seq;
    if (g_ui_mon) g_ui_mon->tick(now, stopped_new, s_ev_snap[STATUS_HID_STOPPED].detail);

    page_update(now);   // 先定系统页，状态栏才知道要不要让位给整屏开机页
    bar_update(now);
    toast_update(now);
    border_update();
    home_update(now);
    led_update(now);
    backlight_update(now);
}

esp_err_t ui_init(ui_mode_t mode, const char *name)
{
    if (s_inited) return ESP_OK;
    s_mode = mode;
    snprintf(s_name, sizeof(s_name), "%s", name ? name : "stick");
    s_last_activity = now_ms();

    if (!display_lock(0)) return ESP_ERR_TIMEOUT;
    home_create();
    ui_pages_init();
    bar_create();
    toast_create();
    border_create();
    lv_timer_create(ui_tick, TICK_MS, NULL);
    display_unlock();

    s_inited = true;
    esp_err_t err = status_subscribe(on_status, NULL);
    if (err != ESP_OK) ESP_LOGE(TAG, "status_subscribe: %s", esp_err_to_name(err));
    ESP_LOGI(TAG, "ui ready (%s, %s)", mode == UI_MODE_RESCUE ? "rescue" : "kernel", s_name);
    return err;
}
