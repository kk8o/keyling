// 界面数据快照（docs/ui-arch.md 第 2.1 节）：状态缓冲、提示条队列、事件停留时长，以及各种「该显示什么」的裁决
// （系统页、状态栏图标、提示条、网络、时钟、灯珠、描边、闲暇与背光档、特效档）。不碰 LVGL。
// 线程：on_status 在状态任务里只写缓冲（s_mux）；update / finish 在 LVGL 任务里取快照、算结论。
#include <string.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "esp_timer.h"
#include "ui_model.h"
#include "ui_display.h"

#define TOAST_QUEUE  6
// 空闲多久调暗、关背光、常亮亮度：屏幕设置（ui_display.h，出厂 80% / 60 秒 / 300 秒）

// ---------- 静态表 ----------
static const uint8_t s_led[STATUS__COUNT] = {
#define STATUS(id, kind, view, prio, led, icon, text, text_en) [STATUS_##id] = UI_MODEL_LED_##led,
#include "status_map.def"
#undef STATUS
};

ui_model_led_t ui_model_led_of(status_id_t id)
{
    return id < STATUS__COUNT ? (ui_model_led_t)s_led[id] : UI_MODEL_LED_NONE;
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

// ---------- 缓冲 ----------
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


// 只在 LVGL 任务里用的快照与结论
static st_t s_st_snap[STATUS__COUNT];
static ev_t s_ev_snap[STATUS__COUNT];
static ui_model_t s_m;
static uint32_t s_stop_seq;               // 上一轮看到的急停事件序号
static time_t s_clock_t = (time_t)-1;     // 上次换算本地时间的那一秒
static bool s_fresh = true, s_fresh2 = true;   // 第一次 update / finish：各段 seq 都加一（之后 seq ≥ 1）

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

// 32 位毫秒截止时刻：0 = 没有。算出 0 时取 1（差 1 ms 无妨）；过期由 ui_model_update 在锁内清零，
// 否则约 24.8 天（2^31 ms）后「(int32_t)(now - until) < 0」又会成立，旧事件复活
static uint32_t deadline(uint32_t now, uint32_t ms)
{
    const uint32_t u = now + ms;
    return u ? u : 1;
}
static void expire(uint32_t *until, uint32_t now)
{
    if (*until && (int32_t)(now - *until) >= 0) *until = 0;
}

// 空闲计时的上限：比最长的调暗 / 关屏设置多一分钟。封顶后空闲不再长，永远到不了 2^31 ms 而回绕
#define IDLE_CAP_MS ((UI_DISPLAY_IDLE_MAX_S + 60u) * 1000u)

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
        e->page_until = in->view == STATUS_VIEW_PAGE ? deadline(now, event_page_ms(m->id)) : 0;
        e->led_until = ui_model_led_of(m->id) != UI_MODEL_LED_NONE ? deadline(now, event_led_ms(m->id)) : 0;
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

void ui_model_init(void)
{
    s_last_activity = now_ms();
    s_m.page.id = -1;
    s_m.page.detail = "";
    s_m.hid.stop_why = "";
}

esp_err_t ui_model_subscribe(void) { return status_subscribe(on_status, NULL); }

void ui_model_activity(void)
{
    const uint32_t now = now_ms();
    taskENTER_CRITICAL(&s_mux);   // 与 ui_model_finish 的封顶互斥：封顶不会盖掉刚记下的活动
    s_last_activity = now;
    taskEXIT_CRITICAL(&s_mux);
}

void ui_model_home_want(bool want) { s_home_want = want; }

const ui_model_t *ui_model_get(void) { return &s_m; }

// ---------- 裁决（快照之后，LVGL 任务里） ----------
// 一段的新内容 v（先从旧的拷来再改，填充字节一致）与现有的比，跳过开头的 seq；变了或第一轮就写回、seq 加一
static void commit(void *seg, const void *v, size_t n, bool fresh)
{
    const size_t o = sizeof(uint32_t);
    if (!fresh && memcmp((const uint8_t *)seg + o, (const uint8_t *)v + o, n - o) == 0) return;
    const uint32_t seq = *(const uint32_t *)seg + 1;
    memcpy(seg, v, n);
    *(uint32_t *)seg = seq;
}
#define COMMIT(seg, v, fresh) commit(&(seg), &(v), sizeof(v), fresh)
// 只有一个字段的段：直接比
#define SET1(seg, f, val, fresh)                   \
    do {                                           \
        const typeof((seg).f) v_ = (val);          \
        if ((fresh) || v_ != (seg).f) (seg).seq++; \
        (seg).f = v_;                              \
    } while (0)

// 某状态现在算不算「在」：持续状态看置位，事件看停留期限（until 为 0 = 不停留或已过期，过期的在取快照时清零）
static bool snap_on(int i, uint32_t now, bool led, uint32_t *seq)
{
    if (status_info(i)->kind == STATUS_KIND_STATE) {
        *seq = s_st_snap[i].seq;
        return s_st_snap[i].on;
    }
    const uint32_t until = led ? s_ev_snap[i].led_until : s_ev_snap[i].page_until;
    *seq = s_ev_snap[i].seq;
    return until && (int32_t)(now - until) < 0;
}

// 系统页 / 灯珠：在的状态里按 prio 高到低，同级 seq 新的优先；led 时只看有灯效的，否则只看 PAGE 类
static int pick_top(uint32_t now, bool led, uint32_t *best_seq)
{
    int best = -1;
    *best_seq = 0;
    for (int i = 0; i < STATUS__COUNT; i++) {
        const status_info_t *in = status_info(i);
        if (led ? ui_model_led_of(i) == UI_MODEL_LED_NONE : in->view != STATUS_VIEW_PAGE) continue;
        uint32_t seq;
        if (!snap_on(i, now, led, &seq)) continue;
        if (best < 0 || in->prio > status_info(best)->prio || (in->prio == status_info(best)->prio && seq > *best_seq)) {
            best = i;
            *best_seq = seq;
        }
    }
    return best;
}

const ui_model_t *ui_model_update(uint32_t now)
{
    ui_model_t *m = &s_m;
    const bool fresh = s_fresh;
    s_fresh = false;
    m->now_ms = now;
    taskENTER_CRITICAL(&s_mux);
    for (int i = 0; i < STATUS__COUNT; i++) {   // 过期的停留期限在源数据上清零（每个刷新周期都查，远不到回绕）
        expire(&s_ev[i].page_until, now);
        expire(&s_ev[i].led_until, now);
    }
    memcpy(s_st_snap, s_st, sizeof(s_st));
    memcpy(s_ev_snap, s_ev, sizeof(s_ev));
    taskEXIT_CRITICAL(&s_mux);

    {   // HID 安全：描边跟着「输出中」；急停事件序号变了就是新的一次
        typeof(m->hid) v = m->hid;
        const ev_t *e = &s_ev_snap[STATUS_HID_STOPPED];
        v.border = s_st_snap[STATUS_HID_ACTIVE].on;
        v.armed = s_st_snap[STATUS_HID_ARMED].on;
        v.gamepad = s_st_snap[STATUS_USB_XINPUT].on;
        v.stop_new = e->seq != s_stop_seq;
        v.stop_why = e->detail;
        s_stop_seq = e->seq;
        COMMIT(m->hid, v, fresh);
    }
    {   // 系统页
        typeof(m->page) v = m->page;
        uint32_t src;
        const int best = pick_top(now, false, &src);
        const bool state = best >= 0 && status_info(best)->kind == STATUS_KIND_STATE;
        v.id = (int16_t)best;
        v.fullscreen = best == STATUS_BOOT_HINT;
        v.src = src;
        v.value = best < 0 ? -1 : state ? s_st_snap[best].value : s_ev_snap[best].value;
        v.detail = best < 0 ? "" : state ? s_st_snap[best].detail : s_ev_snap[best].detail;
        COMMIT(m->page, v, fresh);
    }
    {   // 状态栏：BAR 类的置位状态（恢复模式另走徽标），按 prio 高到低（同级新的在前），最多 UI_MODEL_BAR_SLOTS 个
        typeof(m->bar) v = m->bar;
        bool used[STATUS__COUNT] = {0};
        int n = 0;
        for (int k = 0; k < UI_MODEL_BAR_SLOTS; k++) {
            int best = -1;
            for (int i = 0; i < STATUS__COUNT; i++) {
                const status_info_t *in = status_info(i);
                if (used[i] || !s_st_snap[i].on || in->view != STATUS_VIEW_BAR || i == STATUS_RESCUE_MODE) continue;
                if (best < 0 || in->prio > status_info(best)->prio ||
                    (in->prio == status_info(best)->prio && s_st_snap[i].seq > s_st_snap[best].seq)) best = i;
            }
            if (best < 0) break;
            used[best] = true;
            v.id[n] = (uint8_t)best;
            v.value[n++] = s_st_snap[best].value;
        }
        v.n = (uint8_t)n;
        v.rescue = s_st_snap[STATUS_RESCUE_MODE].on;
        COMMIT(m->bar, v, fresh);
    }
    {   // 网络四态与地址
        typeof(m->net) v = m->net;
        const st_t *up = &s_st_snap[STATUS_WIFI_UP];
        v.state = up->on                                ? UI_NET_ONLINE
                  : s_st_snap[STATUS_PROVISIONING].on    ? UI_NET_SETUP
                  : s_st_snap[STATUS_WIFI_CONNECTING].on ? UI_NET_CONNECTING
                                                         : UI_NET_OFFLINE;
        strncpy(v.ip, up->on ? up->detail : "", sizeof(v.ip) - 1);   // 超长截到 39 字节；strncpy 补零，比较不受旧尾巴影响
        v.ip[sizeof(v.ip) - 1] = 0;
        COMMIT(m->net, v, fresh);
    }
    {   // 本地时间每秒换算一次；冒号按开机毫秒每 500 ms 亮暗交替，没对时一直暗
        typeof(m->clock) v = m->clock;
        const time_t t = time(NULL);
        if (t != s_clock_t) {
            s_clock_t = t;
            struct tm tm;
            localtime_r(&t, &tm);
            v.synced = tm.tm_year + 1900 >= 2024;   // 还没对时：时钟停在 1970 年
            v.hour = (uint8_t)tm.tm_hour;
            v.min = (uint8_t)tm.tm_min;
            v.sec = (uint8_t)tm.tm_sec;
            v.mon = (uint8_t)tm.tm_mon;
            v.mday = (uint8_t)tm.tm_mday;
            v.wday = (uint8_t)tm.tm_wday;
            v.year = (uint16_t)(tm.tm_year + 1900);
            // 时区偏移：本地与 UTC 的分钟差，跨日按年内天数差（跨年时 ±1）
            struct tm g;
            gmtime_r(&t, &g);
            int dd = tm.tm_year != g.tm_year ? (tm.tm_year > g.tm_year ? 1 : -1) : tm.tm_yday - g.tm_yday;
            v.utc_off_min = (int16_t)(dd * 1440 + (tm.tm_hour - g.tm_hour) * 60 + (tm.tm_min - g.tm_min));
        }
        v.colon_on = v.synced && now / 500 % 2 == 0;
        COMMIT(m->clock, v, fresh);
    }
    {   // 灯珠
        uint32_t seq;
        const int best = pick_top(now, true, &seq);
        SET1(m->led, sig, best < 0 ? UI_MODEL_LED_NONE : ui_model_led_of(best), fresh);
    }
    SET1(m->home, want, s_home_want, fresh);   // 主页
    return m;
}

// 提示条：显示 UI_MODEL_TOAST_MS → 淡出 fade_ms → 淡完再取下一条。监视页开着时「HID 已急停」由它的停止面板显示，跳过
static void toast_decide(typeof(s_m.toast) *c, uint32_t now, bool mon, uint32_t fade_ms)
{
    if (c->phase != UI_TOAST_NONE && (int32_t)(now - c->until) >= 0) {
        if (c->phase == UI_TOAST_SHOW) {   // 到时：淡出，这一轮不取下一条
            c->phase = UI_TOAST_FADE;
            c->until = now + fade_ms;
            return;
        }
        c->phase = UI_TOAST_NONE;
    }
    if (c->phase != UI_TOAST_NONE) return;
    toast_t t;
    bool have = false;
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
    c->phase = UI_TOAST_SHOW;
    c->id = t.id;
    memcpy(c->detail, t.detail, sizeof(c->detail));
    c->n++;
    c->since = now;
    c->until = now + UI_MODEL_TOAST_MS;
}

const ui_model_t *ui_model_finish(uint32_t now, bool mon_visible, uint32_t toast_fade_ms)
{
    ui_model_t *m = &s_m;
    const bool fresh = s_fresh2;
    s_fresh2 = false;
    SET1(m->mon, visible, mon_visible, fresh);
    {   // 提示条：阶段或条目变了才算变（until 等跟着阶段走）
        const ui_toast_phase_t ph = m->toast.phase;
        const uint32_t n = m->toast.n;
        toast_decide(&m->toast, now, mon_visible, toast_fade_ms);
        if (fresh || m->toast.phase != ph || m->toast.n != n) m->toast.seq++;
    }
    // 闲暇：只认 ui_activity（BOOT、监视页设置、样张预览）与系统页、提示条、安全描边在显示
    const bool busy = m->page.id >= 0 || m->toast.phase != UI_TOAST_NONE || m->hid.border;
    taskENTER_CRITICAL(&s_mux);
    if (busy) s_last_activity = now;
    uint32_t last = s_last_activity;
    // 封顶：空闲超过 IDLE_CAP_MS 就把起点挪到 now - IDLE_CAP_MS（写回源数据），差值永远到不了 2^31 而回绕成「刚有动静」
    if ((int32_t)(now - last) > 0 && now - last > IDLE_CAP_MS) s_last_activity = last = now - IDLE_CAP_MS;
    taskEXIT_CRITICAL(&s_mux);
    // 别的任务在本 tick 取 now 之后调了 ui_activity：last 比 now 新，按「刚有动静」算（不然减出个大数，背光闪一下）
    const uint32_t idle = (int32_t)(now - last) < 0 ? 0 : now - last;
    ui_display_cfg_t cfg;
    ui_display_get(&cfg);
    ui_idle_t st = UI_IDLE_WORK;   // 0 = 不调暗 / 不关
    if (cfg.dim_s && idle >= cfg.dim_s * 1000) st = UI_IDLE_REST;
    if (cfg.off_s && idle >= cfg.off_s * 1000) st = UI_IDLE_DARK;
    SET1(m->idle, state, st, fresh);   // seq 只随 state 变，last_ms 不算
    m->idle.last_ms = last;
    // 背光目标：跟着闲暇走，亮度按设置
    const uint8_t dim = cfg.brightness < UI_DISPLAY_DIM_PCT ? cfg.brightness : UI_DISPLAY_DIM_PCT;
    const uint8_t pct = st == UI_IDLE_WORK ? cfg.brightness : st == UI_IDLE_REST ? dim : 0;
    if (fresh || m->light.pct != pct) m->light.seq++;
    m->light.pct = pct;
    m->light.level = st == UI_IDLE_WORK ? UI_LIGHT_ON : st == UI_IDLE_REST ? UI_LIGHT_DIM : UI_LIGHT_OFF;
    // 特效档：HID 解锁或输出中 → 最低；否则闲暇（含背光关）→ 全开；否则 → 克制
    SET1(m->fx, level, (m->hid.armed || m->hid.border) ? UI_FX_MIN : st != UI_IDLE_WORK ? UI_FX_FULL : UI_FX_CALM, fresh);
    return m;
}
