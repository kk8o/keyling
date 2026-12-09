// 界面数据快照（docs/ui-arch.md 第 2.1 节）：「该显示什么」的结论，视图只读它，不再自己取状态、算规则。
// 不碰 LVGL：只依赖 stick_status、esp_timer、FreeRTOS 与 C 库（以后可在主机上单独编译做单元测试）。
// 线程：状态回调（状态任务）只写缓冲；ui_model_update / ui_model_finish 与读快照只在 LVGL 任务里；
// ui_model_activity、ui_model_home_want 任何任务都能调。
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "stick_status.h"

#define UI_MODEL_BAR_SLOTS 4      // 状态栏右边最多几个图标
#define UI_MODEL_IP_MAX    40     // IP 文本（含 \0）
#define UI_MODEL_TOAST_MS  2500   // 提示条停留多久（不含淡出）

// 灯珠信号（status_map.def 的 led 列）。与 ui_priv.h 的 ui_led_sig_t 同序同值（stick_ui.c 有静态断言），
// 这里另起名字是因为 ui_priv.h 带着 lvgl.h；以后两者合并成一个
typedef enum {
    UI_MODEL_LED_NONE,
    UI_MODEL_LED_RESCUE,
    UI_MODEL_LED_PROVISION,
    UI_MODEL_LED_BUSY,
    UI_MODEL_LED_FAULT,
    UI_MODEL_LED_IDENTIFY,
    UI_MODEL_LED_HID,
} ui_model_led_t;

typedef enum { UI_NET_ONLINE, UI_NET_CONNECTING, UI_NET_SETUP, UI_NET_OFFLINE } ui_net_state_t;   // 在线 / 连接中 / 配网中 / 未联网
typedef enum { UI_TOAST_NONE, UI_TOAST_SHOW, UI_TOAST_FADE } ui_toast_phase_t;                    // 没有 / 显示中 / 淡出中
typedef enum { UI_IDLE_WORK, UI_IDLE_REST, UI_IDLE_DARK } ui_idle_t;                              // 工作 / 闲暇（调暗）/ 背光关
typedef enum { UI_LIGHT_ON, UI_LIGHT_DIM, UI_LIGHT_OFF } ui_light_t;                              // 背光目标档：亮 / 暗 / 关
typedef enum { UI_FX_FULL, UI_FX_CALM, UI_FX_MIN } ui_fx_t;                                       // 特效档：全开 / 克制 / 最低

// 每段一个 seq（必须是段里第一个字段）：这一段的内容变了就加一（第一轮各段都加一，之后 ≥ 1），
// 视图记下自己画过的 seq，不同才重画
typedef struct {
    uint32_t now_ms;   // 这份快照的时刻（开机毫秒）

    struct {           // HID 安全
        uint32_t    seq;
        bool        border;     // 安全描边该亮：HID 输出中
        bool        armed;      // HID 已解锁
        bool        gamepad;    // USB 模式 xinput（STATUS_USB_XINPUT）：主页右上角「手柄」标识
        bool        stop_new;   // 这一轮来了新的急停事件
        const char *stop_why;   // 最近一次急停的细节代码（指向快照，下一轮前有效）
    } hid;

    struct {           // 系统页（按 prio 高、同级 seq 新的选一个）
        uint32_t    seq;
        int16_t     id;          // status_id_t；-1 = 不显示系统页
        bool        fullscreen;  // 整屏（开机页盖住状态栏）
        uint32_t    src;         // 来源状态的序号（id 同、序号同 = value 与 detail 没变）
        int32_t     value;
        const char *detail;      // 指向快照，下一轮前有效
    } page;

    struct {           // 状态栏右边的图标（BAR 类置位状态，prio 高到低、同级新的在前）
        uint32_t seq;
        bool     rescue;                       // STATUS_RESCUE_MODE 置位（徽标；恢复固件另由 ui_mode 定）
        uint8_t  n;
        uint8_t  id[UI_MODEL_BAR_SLOTS];       // status_id_t；[0] 优先级最高，贴右
        int32_t  value[UI_MODEL_BAR_SLOTS];    // 各自的 value（待确认倒计时秒数等）
    } bar;

    struct ui_model_toast {   // 提示条：正在显示的那一条
        uint32_t         seq;
        ui_toast_phase_t phase;
        status_id_t      id;
        uint32_t         n;          // 第几条（每取出一条加一）
        uint32_t         since;      // 出现时刻
        uint32_t         until;      // 当前阶段到哪一刻（显示中：since + UI_MODEL_TOAST_MS；淡出中：淡完）
        char             detail[STATUS_DETAIL_MAX];
    } toast;

    struct {
        uint32_t       seq;
        ui_net_state_t state;
        char           ip[UI_MODEL_IP_MAX];   // 已联网且有地址时的地址；否则空（视图按 state 显示文字）
    } net;

    struct {           // 本地时间
        uint32_t seq;
        bool     synced;     // 对过时（年份 ≥ 2024）；没对时下面几项无意义
        bool     colon_on;   // 冒号亮（每 500 ms 亮暗交替；没对时一直暗）
        uint8_t  hour, min, sec;
        uint8_t  mon;        // 0–11
        uint8_t  mday;       // 1–31
        uint8_t  wday;       // 0 = 星期日
        uint16_t year;       // 如 2026
        int16_t  utc_off_min;   // 本地时间比 UTC 快多少分钟（C 风格的 UTC+10 标签）
    } clock;

    struct {
        uint32_t       seq;
        ui_model_led_t sig;
    } led;

    struct {
        uint32_t seq;
        bool     want;       // 主页该显示（没有前台应用；ui_home_show）
    } home;

    struct {
        uint32_t seq;
        bool     visible;    // 监视页在显示（提示条、状态栏让位用）
    } mon;

    struct {           // 闲暇（第 2.8 节）：现在就是背光用的空闲计时
        uint32_t  seq;       // 只随 state 变
        ui_idle_t state;
        uint32_t  last_ms;   // 最近一次活动的时刻
    } idle;

    struct {           // 背光目标（屏幕设置 ui_display.h 决定亮度与时间）
        uint32_t   seq;      // 随 pct 变
        ui_light_t level;
        uint8_t    pct;      // 目标亮度 0–100（%）：亮 = 设置的亮度，暗 = min(20, 亮度)，关 = 0
    } light;

    struct {           // 特效档（第 2.9 节）：这一轮只算，不被使用
        uint32_t seq;
        ui_fx_t  level;
    } fx;
} ui_model_t;

// ui_init 开头调一次：空闲计时从现在起算
void ui_model_init(void);
// 订阅 stick_status（ui_init 建好界面后调；订阅时会补发已置位的状态）
esp_err_t ui_model_subscribe(void);

// 每个刷新周期先调：取快照，算不依赖监视页的结论（hid、page、bar、net、clock、led、home）
const ui_model_t *ui_model_update(uint32_t now_ms);
// 监视页 tick 之后调：报监视页在不在显示，据此选提示条（监视页开着时不弹「HID 已急停」），再算 idle、light、fx。
// toast_fade_ms 是提示条淡出的时长（主题的 UI_ANIM_FADE），淡完才取下一条
const ui_model_t *ui_model_finish(uint32_t now_ms, bool mon_visible, uint32_t toast_fade_ms);
// 上一轮的快照（换语言重排时用；持 display_lock）
const ui_model_t *ui_model_get(void);

void ui_model_activity(void);         // 有交互：重置空闲计时（ui_activity）
void ui_model_home_want(bool want);   // ui_home_show
ui_model_led_t ui_model_led_of(status_id_t id);   // status_map.def 的 led 列
