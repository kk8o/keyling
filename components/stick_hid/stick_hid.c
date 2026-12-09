// 闸门、队列、输出任务、急停（docs/interfaces.md 第 8 节）
//
// 并发：HTTP 处理（httpd 任务）、BOOT 回调（按键任务）、解锁倒计时（esp_timer 任务）、
// USB 事件（TinyUSB 任务）都只改受 s_lock 保护的共享状态，再通知输出任务；
// 只有输出任务发报告、碰按键状态（s_held、s_btn、s_consumer），所以报告之间不会交错；
// 它在锁内给状态查询留一份快照（s_snap_*、s_batch）。
// 急停不等输出任务：清队列、加代号 s_gen，输出任务在每帧之前看代号，变了就放弃当前动作并发全零报告。
// 按来源清（租约到期清网络项、应用关闭清应用项）只删该来源的项，另一来源的保留，正在执行的项属于该来源才中止。
//
// done_seq：seq ≤ done_seq 的批次都已发完或已丢弃。队列按 seq 排序，所以不在执行时
// = 队首 seq − 1（队列空 = last_seq），只增不减。
// 它分不出执行完还是丢了：每项另记一次，执行完进 executed（s_sent，分来源 s_exec），丢了进 dropped
// （清队列时队列里的项与被中止的当前项，记 last_drop；执行失败的也算）。
//
// 电脑端卡键：设备重启（含崩溃）、拔插、挂起后，电脑把它当新设备或旧状态没收到松开，之前按住的键一直按着
// （补发全零报告没用，11-30 实测）。所以输出任务每发一帧就把电脑端的按住状态记进 RTC 不掉电内存（s_rtc_held）；
// 重新枚举或恢复后记录不空，就把记下的键 / 鼠标键 / 多媒体键补按一下再松开（电脑看来 = 多按了一会儿再松开）。
// 正常重启（esp_restart）前关机钩子先清队列、等输出任务发全零报告，记录随之清空。
//
// 时序：输出任务记着上一项执行完的时刻 s_t0_us（发完帧、等完、或任何项结束），
// 本项在 t0 + dt 执行，且每帧离上一帧不少于下限（JSON 动作 FRAME_US，时间线 TL_FRAME_US）。JSON 动作 dt 为 0。
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <stddef.h>
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_log.h"
#include "esp_check.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "esp_system.h"
#include "esp_rom_sys.h"
#include "nvs.h"
#include "stick_button.h"
#include "stick_net.h"
#include "stick_status.h"
#include "stick_ui.h"
#include "hid_priv.h"

static const char *TAG = "hid";

#define FRAME_US        8000    // JSON 动作每帧报告间隔下限
#define TL_FRAME_US     4000    // 时间线每帧报告间隔下限（按理想时刻排程时保证）
#define TL_GAP_SLACK_US 300     // 时间线帧按实际时刻只要求 ≥ 下限 − 这么多：唤醒晚几十微秒时不往后累积（12-09）
#define TL_RESYNC_US    20000   // 时间线落后理想时刻超过这么多就从现在重新排程
#define ACTIVE_HOLD_MS  300     // 队列空多久清 HID_ACTIVE
#define READY_WAIT_MS   100     // 等端点空闲的上限，超了按断开处理
#define HELD_MAGIC      0x48E1D5A1u
#define RECOVER_DELAY_MS 300    // 枚举后等电脑的键盘驱动接上再补发
#define SHUTDOWN_WAIT_MS 100    // 关机钩子等全零报告发出的上限
#define HELD_MAX        16      // 按住的键（含修饰键）；报告里普通键最多 6 个
#define RELEASE_SPAN_US (2 * TL_FRAME_US)   // 时间线 RELEASE_ALL 三帧：末帧离首帧
#define BATCH_RING      32      // 记最近几批的标签与条数（PSRAM），下标 seq % BATCH_RING
#define NET_IDLE_HELD_US (30 * 1000000LL)   // 网络来源按着键却这么久没有新动作 / 续期：当主机没了，提前按租约到期处理
#define DESYNC_RETRY_MS 50      // 发帧失败、电脑端与本地按住状态不一致：隔这么久重发一次当前状态

// 输出任务放 core 1：core 0 有 Wi-Fi / lwIP 与按键任务，core 1 上是 TinyUSB 任务（优先级 5）与 LVGL（4）。
// 和 TinyUSB 同核同优先级，帧间隔不受网络中断抖动影响，也不会被界面刷新压住。
#define OUT_CORE        1
#define OUT_PRIO        5
#define OUT_STACK       4096

// 队列项：text 已展开成逐字符的 HID_A_TAP；时间线记录入队时映射成同样的类型，tl 标记
typedef struct {
    uint32_t seq;
    uint16_t code;
    int16_t dx, dy;
    uint16_t ms;
    uint16_t dt;      // 距上一项执行完多少毫秒再执行；JSON 动作为 0
    uint8_t type;     // hid_action_type_t
    uint8_t mods;
    uint8_t src;      // hid_src_t
    bool tl;          // 时间线项：帧间隔下限 TL_FRAME_US，move 恰好发一帧（0,0 也发）
    bool mark;        // 卡上播放交的项（hid_submit_timeline_mark）：执行完另记 s_exec_mark；放在对齐空隙里，项大小不变
} hid_item_t;

_Static_assert(HID_TL_MAX <= HID_QUEUE_MAX, "时间线一批要装得进队列");
_Static_assert(HID_QUEUE_MAX <= UINT16_MAX, "s_head / s_count 是 u16");

typedef struct {
    uint8_t code, mods;
} held_t;

// 入队时记下的批次信息
typedef struct {
    uint32_t seq;
    uint16_t count;                 // 队列项数
    char tag[HID_TAG_MAX + 1];      // 空串 = 无标签
} batch_rec_t;

// 正在执行的批次（GET /v1/hid 的 batch）
typedef struct {
    bool on;
    uint8_t src;
    uint16_t done, count;           // 已执行 / 共几项
    uint32_t seq, started_ms;
    char tag[HID_TAG_MAX + 1];
} batch_cur_t;

// ---- 共享状态（s_lock） ----
static SemaphoreHandle_t s_lock;
static hid_item_t *s_q;
static uint16_t s_head, s_count;
static uint32_t s_last_seq, s_done_seq;
static uint32_t s_sent;                     // 实际执行完的项数，全部来源（text 按字符计，wait 也算一项）= executed
static uint32_t s_exec[2];                  // 同上，按来源分（hid_exec_count）
static uint32_t s_exec_mark;                // 同上，只算带 mark 的项（hid_exec_mark_count；卡上播放据此算 done，同来源别处发的不算）
// 丢弃计数：每一项要么执行完（s_sent）、要么丢弃（s_dropped），只算一次。
// 清队列时队列里的项与被中止的当前项算丢弃（记进 last_drop）；没被清却执行失败（帧没发出去）的项也算丢弃，但不改 last_drop
static uint32_t s_dropped;
static struct {
    const char *why;                        // 静态字符串；NULL = 还没丢过（只记丢了至少一项的那次清队列）
    uint32_t seq_from, seq_to, items;
} s_last_drop;
static bool s_armed, s_app, s_release;
static bool s_app_paused;                   // 急停关掉了开着的应用来源，等实体按键恢复
static volatile bool s_press_stop;          // 最近一次按下 BOOT 是急停
static int64_t s_arm_until_us;
static int64_t s_net_last_us;               // 网络来源最近一次入队、续期或执行完一项的时刻
static bool s_stopped;
static char s_stop_why[16];
static uint32_t s_stop_ms;
static volatile uint32_t s_gen;             // 每次清队列加一
static volatile bool s_active;
static bool s_running;                      // 输出任务正在执行一项
static uint32_t s_run_seq;                  // 正在执行的项的批次与来源（s_running 时有效）
static uint8_t s_run_src;
static batch_rec_t *s_batches;              // BATCH_RING 个（PSRAM）
static batch_cur_t s_batch;
// 输出任务留的按住状态快照
static uint8_t s_snap_keys[HELD_MAX + 8];   // 按住的键 + 修饰位折算的修饰键
static uint8_t s_snap_nkeys, s_snap_btn;
static uint16_t s_snap_consumer;
// 手柄（xinput 模式）：状态与片段在引擎里（hid_pad.c，只输出任务碰）；这里是给状态查询的快照
static pad_state_t s_snap_pad;              // 电脑看到的手柄状态（最近交出去的那份报告）
static pad_seg_info_t s_snap_segs[PAD_CH_N];   // 正在变化的通道
static uint8_t s_snap_nsegs;
static bool s_pad_varying;                  // 有片段在变化（hid_busy 用）
static uint8_t s_freeze;                    // 位 = 来源：输出任务把它正在变化的片段停在当前值（替换 / hid_clear）
static bool s_rebase;                       // 替换：下一项的理想时刻从现在算
static bool s_run_wait;                     // 正在执行的项还在等它的时刻（替换只中止还在等的项）
static struct {                             // 最近一次轮询探针（hid_pad_probe）：发了几份、用了多少毫秒
    uint32_t seq, sent, ms;
} s_probe;
// 监视页用的输入记录（输出任务执行完一项后在锁内记；ui_hid_snap_t 的字段，见 stick_ui.h）
static struct {
    uint8_t recent_code[UI_MON_RECENT], recent_mods[UI_MON_RECENT], nrecent;
    uint32_t key_seq, key_ms, btn_seq, btn_ms, wheel_ms, rel_ms, abs_seq, abs_ms;
    uint8_t btn_last;
    int32_t wheel_sum, rel_x, rel_y;
    uint16_t abs_x, abs_y;
} s_mon;

static hid_usb_mode_t s_mode;
static TaskHandle_t s_task;
static esp_timer_handle_t s_arm_timer, s_restart_timer;

// ---- 只在输出任务里用 ----
static held_t s_held[HELD_MAX];
static uint8_t s_nheld, s_btn;
static uint16_t s_consumer;                 // 按住的 Consumer 用途码（时间线 CONSUMER）
static uint8_t s_pad_sent[PAD_REPORT_LEN] = {0x00, PAD_REPORT_LEN};   // 最近交给电脑的那份手柄报告
static bool s_pad_unsent;                   // 引擎的值变了，端点忙着还没交出去
static bool s_pad_snap_dirty, s_pad_var_last;
static int64_t s_pad_snap_us;
static uint16_t s_seg_p[PAD_DATA_MAX];      // 刚取出的 PAD_SEG 的数据（和它一起从队列取出）
static uint8_t s_seg_q[PAD_DATA_MAX], s_seg_n;
static int16_t s_pad_x[2];                  // PAD_STICK_X 记下、等下一条 PAD_STICK 用的 X（左 / 右摇杆）
static bool s_pad_x_set[2];
static volatile bool s_pad_host_dirty;      // 电脑端最近收到的手柄报告不是回中状态（关机钩子等它回中）
static int64_t s_last_frame_us;
static int64_t s_t0_us;                     // 上一项执行完的时刻（时间线项取理想时刻）
static int64_t s_frame_ideal_us;            // 上一帧的理想时刻（时间线帧下限按它算，避免取整误差累积）

// 电脑端按住状态：最近一帧键盘报告、鼠标键、多媒体键。RAM 一份（只输出任务写），RTC 一份（重启后读）
typedef struct {
    uint32_t magic;
    uint8_t kb[8];
    uint8_t btn, pad;
    uint16_t consumer;
    uint32_t check;
} held_rec_t;
static RTC_NOINIT_ATTR held_rec_t s_rtc_held;
static held_rec_t s_hrec;
static volatile bool s_recover;             // 重新枚举 / 恢复了，输出任务看一下要不要补发
static bool s_desync;                       // 连着时有一帧没发出去：电脑端可能和本地按住状态不一致（只输出任务用）

#define LOCK()   xSemaphoreTake(s_lock, portMAX_DELAY)
#define UNLOCK() xSemaphoreGive(s_lock)

static inline int64_t now_us(void) { return esp_timer_get_time(); }
static void wake(void) { if (s_task) xTaskNotifyGive(s_task); }

// ---------------- USB 模式 ----------------

hid_usb_mode_t hid_usb_mode(void)
{
    nvs_handle_t h;
    char v[8] = {0};
    size_t n = sizeof(v);
    if (nvs_open("hid", NVS_READONLY, &h) != ESP_OK) return HID_USB_HID;
    esp_err_t err = nvs_get_str(h, "usb", v, &n);
    nvs_close(h);
    if (err != ESP_OK) return HID_USB_HID;
    if (strcmp(v, "serial") == 0) return HID_USB_SERIAL;
    if (strcmp(v, "xinput") == 0) return HID_USB_XINPUT;
    return HID_USB_HID;
}

const char *hid_usb_mode_name(hid_usb_mode_t mode)
{
    return mode == HID_USB_SERIAL ? "serial" : mode == HID_USB_XINPUT ? "xinput" : "hid";
}

esp_err_t hid_usb_mode_set(hid_usb_mode_t mode)
{
    nvs_handle_t h;
    ESP_RETURN_ON_ERROR(nvs_open("hid", NVS_READWRITE, &h), TAG, "nvs_open");
    esp_err_t err = nvs_set_str(h, "usb", hid_usb_mode_name(mode));
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

hid_usb_mode_t hid_usb_mode_now(void) { return s_mode; }

// ---------------- 队列 ----------------

static uint32_t s_flushes[2];               // 各来源被清过几次（卡上播放据此发现被清、就此停下）

// 调用方持锁：记下一次清队列丢掉的项（0 项不记，免得正常收尾的空清盖掉有内容的那次）。
// why：lease / idle / disarm / stop / lock / cancel / app_off / usb / reboot（GET /v1/hid 的 last_drop.why）
static void drop_note_locked(const char *why, uint32_t seq_from, uint32_t seq_to, uint32_t items)
{
    if (!items) return;
    s_dropped += items;
    s_last_drop.why = why;
    s_last_drop.seq_from = seq_from;
    s_last_drop.seq_to = seq_to;
    s_last_drop.items = items;
}

// 调用方持锁：丢掉整个队列、中止当前项，要求输出任务松开一切。返回丢掉几项（含被中止的当前项）
static uint32_t flush_locked(const char *why)
{
    s_flushes[HID_SRC_NET]++;
    s_flushes[HID_SRC_APP]++;
    // 队列按 seq 排序，正在执行的项不晚于队首
    const uint32_t items = (uint32_t)s_count + (s_running ? 1 : 0);
    const uint32_t from = s_running ? s_run_seq : (s_count ? s_q[s_head].seq : 0);
    const uint32_t to = s_count ? s_q[(s_head + s_count - 1) % HID_QUEUE_MAX].seq : s_run_seq;
    drop_note_locked(why, from, to, items);
    s_count = 0;
    s_head = 0;
    s_done_seq = s_last_seq;
    s_batch.on = false;
    s_gen++;
    s_release = true;
    return items;
}

// 调用方持锁：只丢掉 src 来源的项（另一来源的保留、次序不变），要求输出任务松开一切。
// 正在执行的项属于 src 才中止；done_seq 按剩余项重算，不回退。返回丢掉几项（含被中止的当前项）
static uint32_t flush_src_locked(hid_src_t src, const char *why)
{
    s_flushes[src]++;
    const bool stop_run = s_running && s_run_src == src;
    uint32_t items = stop_run ? 1 : 0, from = stop_run ? s_run_seq : 0, to = stop_run ? s_run_seq : 0;
    uint16_t keep = 0;
    for (uint16_t i = 0; i < s_count; i++) {
        const hid_item_t *it = &s_q[(s_head + i) % HID_QUEUE_MAX];
        if (it->src == src) {   // 队列按 seq 排序：第一个丢的最小、最后一个最大
            if (!items) from = it->seq;
            to = it->seq;
            items++;
            continue;
        }
        if (keep != i) s_q[(s_head + keep) % HID_QUEUE_MAX] = *it;
        keep++;
    }
    s_count = keep;
    drop_note_locked(why, from, to, items);
    if (stop_run) s_gen++;
    uint32_t done = s_last_seq;
    if (s_running && !stop_run) done = s_run_seq - 1;
    else if (s_count) done = s_q[s_head].seq - 1;
    if (done > s_done_seq) s_done_seq = done;
    if (s_batch.on && s_batch.src == src) s_batch.on = false;
    s_release = true;
    return items;
}

bool hid_tag_valid(const char *tag)
{
    if (!tag) return false;
    size_t n = 0;
    for (; tag[n]; n++) {
        const char c = tag[n];
        if (n >= HID_TAG_MAX) return false;
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
              c == '_' || c == '.' || c == ':' || c == '-')) return false;
    }
    return n > 0;
}

// 调用方持锁：记下新批次的标签与项数（环满了覆盖最老的；查不到时输出任务自己数）
static void batch_record_locked(uint32_t seq, size_t count, const char *tag)
{
    batch_rec_t *b = &s_batches[seq % BATCH_RING];
    b->seq = seq;
    b->count = (uint16_t)count;
    snprintf(b->tag, sizeof(b->tag), "%s", tag ? tag : "");
}

static bool armed_locked(void) { return s_armed && now_us() < s_arm_until_us; }

size_t hid_count_items(const hid_action_t *actions, size_t n)
{
    size_t total = 0;
    for (size_t i = 0; i < n; i++) total += actions[i].type == HID_A_TEXT ? strlen(actions[i].text) : 1;
    return total;
}

static bool action_valid(const hid_action_t *a)
{
    switch (a->type) {
    case HID_A_TAP:
    case HID_A_DOWN:
        return hid_key_code_valid(a->code);
    case HID_A_UP:
        return a->code == 0 || hid_key_code_valid(a->code);
    case HID_A_TEXT: {
        if (!a->text) return false;
        size_t len = strlen(a->text);
        if (len == 0 || len > HID_TEXT_MAX) return false;
        uint8_t code;
        bool shift;
        for (size_t i = 0; i < len; i++) {
            if (!hid_ascii_key(a->text[i], &code, &shift)) return false;
        }
        return true;
    }
    case HID_A_MOVE:
        return abs(a->dx) <= HID_MOVE_MAX && abs(a->dy) <= HID_MOVE_MAX;
    case HID_A_BTN_DOWN:
    case HID_A_BTN_UP:
    case HID_A_CLICK:
        return a->code != 0 && (a->code & ~0x1F) == 0;
    case HID_A_WHEEL:
        return abs(a->dx) <= 127 && abs(a->dy) <= 127;
    case HID_A_MEDIA:
        return a->code != 0 && a->code <= HID_MEDIA_MAX;
    case HID_A_WAIT:
        return a->ms <= HID_WAIT_MAX;
    case HID_A_RELEASE_ALL:   // 只走时间线
    case HID_A_CONSUMER:
    case HID_A_ABS_X:
    case HID_A_MOVETO:
    case HID_A_PAD_DOWN:
    case HID_A_PAD_UP:
    case HID_A_PAD_TRIGGER:
    case HID_A_PAD_STICK_X:
    case HID_A_PAD_STICK:
    case HID_A_PAD_PROBE:
    case HID_A_PAD_SEG:
    case HID_A_PAD_DATA:
        return false;
    }
    return false;
}

static void push_locked(const hid_item_t *it)
{
    s_q[(s_head + s_count) % HID_QUEUE_MAX] = *it;
    s_count++;
}

esp_err_t hid_submit(const hid_action_t *actions, size_t n, hid_src_t src, uint32_t *seq)
{
    return hid_submit_tag(actions, n, src, NULL, seq);
}

esp_err_t hid_submit_tag(const hid_action_t *actions, size_t n, hid_src_t src, const char *tag, uint32_t *seq)
{
    if (!s_lock) return ESP_ERR_INVALID_STATE;
    if (!actions || n == 0) return ESP_ERR_INVALID_ARG;
    if (tag && !hid_tag_valid(tag)) return ESP_ERR_INVALID_ARG;
    for (size_t i = 0; i < n; i++) {
        if (!action_valid(&actions[i])) return ESP_ERR_INVALID_ARG;
    }
    // JSON 动作都是键盘鼠标：xinput 模式下只许 wait（手柄只走时间线）
    if (s_mode == HID_USB_XINPUT) {
        for (size_t i = 0; i < n; i++) {
            if (actions[i].type != HID_A_WAIT) return ESP_ERR_NOT_SUPPORTED;
        }
    }
    const size_t need = hid_count_items(actions, n);

    LOCK();
    const bool open = src == HID_SRC_NET ? armed_locked() : s_app;
    esp_err_t err = ESP_OK;
    if (!open) err = ESP_ERR_INVALID_STATE;
    else if (!hid_mounted()) err = ESP_ERR_NOT_FINISHED;
    else if (need > (size_t)(HID_QUEUE_MAX - s_count)) err = ESP_ERR_NO_MEM;
    if (err != ESP_OK) {
        UNLOCK();
        return err;
    }
    const uint32_t id = ++s_last_seq;
    if (src == HID_SRC_NET) s_net_last_us = now_us();
    batch_record_locked(id, need, tag);
    for (size_t i = 0; i < n; i++) {
        const hid_action_t *a = &actions[i];
        hid_item_t it = {.type = a->type, .mods = a->mods, .code = a->code,
                         .dx = a->dx, .dy = a->dy, .ms = a->ms, .seq = id, .src = (uint8_t)src};
        if (a->type == HID_A_TEXT) {
            for (const char *p = a->text; *p; p++) {
                uint8_t code;
                bool shift;
                hid_ascii_key(*p, &code, &shift);
                hid_item_t k = {.type = HID_A_TAP, .mods = shift ? 0x02 : 0, .code = code, .seq = id,
                                .src = (uint8_t)src};
                push_locked(&k);
            }
        } else {
            push_locked(&it);
        }
    }
    UNLOCK();
    if (seq) *seq = id;
    wake();
    return ESP_OK;
}

// ---------------- 时间线 ----------------

// 规则与 host/stick/hidtl.py 的 check 一致（原因不带数值，好用静态字符串）
const char *hid_timeline_check(const uint8_t rec[HID_TL_REC_SIZE])
{
    if (!rec) return "记录为空";
    const unsigned dt = rec[0] | (unsigned)rec[1] << 8;
    const uint8_t op = rec[2], a = rec[3];
    const int8_t b = (int8_t)rec[4], c = (int8_t)rec[5];
    if (dt > HID_TL_DT_MAX) return "dt 超出 0–5000";
    if (op > HID_TL_OP_MAX) return "op 认不出";
    // a 按 u8、c 按 i8 读，不会越界；b 除 KEY_DOWN（修饰位）、CONSUMER / ABS_X / MOVETO（高 8 位）、
    // PAD_TRIGGER（扳机值）、PAD_STICK_X / PAD_STICK（低 8 位）按 u8 读外限 ±127
    const bool b_u8 = op == HID_TL_KEY_DOWN || op == HID_TL_CONSUMER || op == HID_TL_ABS_X || op == HID_TL_MOVETO ||
                      op == HID_TL_PAD_TRIGGER || op == HID_TL_PAD_STICK_X || op == HID_TL_PAD_STICK ||
                      op == HID_TL_PAD_SEG || op == HID_TL_PAD_DATA;
    if (!b_u8 && b == -128) return "字段超出范围";
    switch ((hid_tl_op_t)op) {
    case HID_TL_PAD_DOWN:
    case HID_TL_PAD_UP:
        if (!hid_pad_button_name(a)) return "手柄键位超出 0–15（11 不用）";
        if (b == 0 && c == 0) return NULL;
        return op == HID_TL_PAD_DOWN ? "pad_down 的 b c 必须为 0" : "pad_up 的 b c 必须为 0";
    case HID_TL_PAD_TRIGGER:
        if (a > 1) return "扳机只有 0 左 / 1 右";
        return c == 0 ? NULL : "pad_trigger 的 c 必须为 0";
    case HID_TL_PAD_STICK_X:
    case HID_TL_PAD_STICK:
        return a <= 1 ? NULL : "摇杆只有 0 左 / 1 右";   // b c 合成 −32768–32767，都合法
    case HID_TL_PAD_SEG:   // 成组关系与数据范围在 hid_timeline_scan 里查
        return pad_seg_check_head(a, (uint8_t)b, (uint8_t)c);
    case HID_TL_PAD_DATA:
        return dt == 0 ? NULL : "pad_data 的 dt 必须为 0";
    case HID_TL_NOP:
        return a == 0 && b == 0 && c == 0 ? NULL : "nop 的 a b c 必须为 0";
    case HID_TL_RELEASE_ALL:
        return a == 0 && b == 0 && c == 0 ? NULL : "release_all 的 a b c 必须为 0";
    case HID_TL_CONSUMER:
        if ((a | (unsigned)(uint8_t)b << 8) > HID_MEDIA_MAX) return "Consumer 用途码超出 0–0x3FF";
        return c == 0 ? NULL : "consumer 的 c 必须为 0";
    case HID_TL_ABS_X:
    case HID_TL_MOVETO:
        if ((a | (unsigned)(uint8_t)b << 8) > HID_ABS_MAX) return "绝对坐标超出 0–32767";
        return c == 0 ? NULL : "abs_x / moveto 的 c 必须为 0";
    case HID_TL_KEY_DOWN:
        if (!hid_key_code_valid(a)) return "键码不在键名表里";
        return c == 0 ? NULL : "key_down 的 c 必须为 0";
    case HID_TL_KEY_UP:
        if (a != 0 && !hid_key_code_valid(a)) return "键码不在键名表里";
        return b == 0 && c == 0 ? NULL : "key_up 的 b c 必须为 0";
    case HID_TL_MOVE:
        if (a != 0) return "move 的 a 必须为 0";
        return c == -128 ? "位移超出 ±127" : NULL;
    case HID_TL_WHEEL:
        if (a != 0) return "wheel 的 a 必须为 0";
        return c == -128 ? "位移超出 ±127" : NULL;
    case HID_TL_BTN_DOWN:
    case HID_TL_BTN_UP:
        if (a < 1 || a > 0x1F) return "鼠标键位超出 1–0x1F";
        if (b == 0 && c == 0) return NULL;
        return op == HID_TL_BTN_DOWN ? "btn_down 的 b c 必须为 0" : "btn_up 的 b c 必须为 0";
    }
    return "op 认不出";
}

// 已校验的记录 → 队列项（按住表、鼠标键状态与 JSON 动作共用同一套执行逻辑）
static hid_item_t tl_item(const uint8_t *r, uint32_t seq, hid_src_t src)
{
    const uint8_t a = r[3];
    const int8_t b = (int8_t)r[4], c = (int8_t)r[5];
    hid_item_t it = {.seq = seq, .dt = (uint16_t)(r[0] | r[1] << 8), .tl = true, .src = (uint8_t)src};
    switch ((hid_tl_op_t)r[2]) {
    case HID_TL_NOP:      it.type = HID_A_WAIT; break;   // ms 0：只占 dt
    case HID_TL_KEY_DOWN: it.type = HID_A_DOWN; it.code = a; it.mods = (uint8_t)b; break;
    case HID_TL_KEY_UP:   it.type = HID_A_UP; it.code = a; break;
    case HID_TL_MOVE:     it.type = HID_A_MOVE; it.dx = b; it.dy = c; break;
    case HID_TL_BTN_DOWN: it.type = HID_A_BTN_DOWN; it.code = a; break;
    case HID_TL_BTN_UP:   it.type = HID_A_BTN_UP; it.code = a; break;
    case HID_TL_WHEEL:    it.type = HID_A_WHEEL; it.dy = b; it.dx = c; break;
    case HID_TL_RELEASE_ALL: it.type = HID_A_RELEASE_ALL; break;
    case HID_TL_CONSUMER: it.type = HID_A_CONSUMER; it.code = (uint16_t)(a | (uint8_t)b << 8); break;
    case HID_TL_ABS_X:    it.type = HID_A_ABS_X; it.code = (uint16_t)(a | (uint8_t)b << 8); break;
    case HID_TL_MOVETO:   it.type = HID_A_MOVETO; it.code = (uint16_t)(a | (uint8_t)b << 8); break;
    case HID_TL_PAD_DOWN: it.type = HID_A_PAD_DOWN; it.code = a; break;
    case HID_TL_PAD_UP:   it.type = HID_A_PAD_UP; it.code = a; break;
    case HID_TL_PAD_TRIGGER: it.type = HID_A_PAD_TRIGGER; it.code = a; it.ms = (uint8_t)b; break;
    case HID_TL_PAD_STICK_X:
        it.type = HID_A_PAD_STICK_X; it.code = a; it.dx = (int16_t)((uint8_t)b | (uint16_t)(uint8_t)c << 8); break;
    case HID_TL_PAD_STICK:
        it.type = HID_A_PAD_STICK; it.code = a; it.dy = (int16_t)((uint8_t)b | (uint16_t)(uint8_t)c << 8); break;
    case HID_TL_PAD_SEG:  it.type = HID_A_PAD_SEG; it.code = a; it.mods = (uint8_t)b; it.ms = (uint8_t)c; break;
    case HID_TL_PAD_DATA: it.type = HID_A_PAD_DATA; it.code = (uint16_t)(a | (uint8_t)b << 8); it.mods = (uint8_t)c; break;
    }
    return it;
}

const char *hid_timeline_scan(const uint8_t *rec, size_t n, size_t *bad)
{
    for (size_t i = 0; i < n; i++) {
        const uint8_t *r = rec + i * HID_TL_REC_SIZE;
        const char *why = hid_timeline_check(r);
        if (!why && r[2] == HID_TL_PAD_DATA) why = "pad_data 前面要有 pad_seg";
        if (why) {
            if (bad) *bad = i;
            return why;
        }
        if (r[2] != HID_TL_PAD_SEG) continue;
        const uint8_t cnt = r[5];
        uint16_t p[PAD_DATA_MAX] = {0};
        uint8_t q[PAD_DATA_MAX] = {0};
        if (cnt > n - 1 - i) {
            if (bad) *bad = i;
            return "pad_seg 后面的 pad_data 不够（一组不能拆在两批）";
        }
        for (uint8_t k = 0; k < cnt; k++) {
            const uint8_t *d = r + (size_t)(k + 1) * HID_TL_REC_SIZE;
            why = hid_timeline_check(d);
            if (!why && d[2] != HID_TL_PAD_DATA) why = "pad_seg 后面的 pad_data 条数不对";
            if (why) {
                if (bad) *bad = i + 1 + k;
                return why;
            }
            p[k] = (uint16_t)(d[3] | d[4] << 8);
            q[k] = d[5];
        }
        why = pad_seg_check(r[3], r[4], p, q, cnt);
        if (why) {
            if (bad) *bad = i;
            return why;
        }
        i += cnt;
    }
    return NULL;
}

bool hid_timeline_op_fits(uint8_t op, hid_usb_mode_t mode)
{
    if (op == HID_TL_NOP || op == HID_TL_RELEASE_ALL) return true;
    const bool pad = op >= HID_TL_PAD_DOWN && op <= HID_TL_PAD_DATA;
    return pad == (mode == HID_USB_XINPUT);
}

esp_err_t hid_submit_timeline(const uint8_t *rec, size_t n, hid_src_t src, uint32_t *seq, size_t *bad)
{
    return hid_submit_timeline_tag(rec, n, src, NULL, seq, bad);
}

static esp_err_t submit_timeline(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, bool mark,
                                 unsigned flags, uint32_t *seq, size_t *bad);

esp_err_t hid_submit_timeline_tag(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, uint32_t *seq,
                                  size_t *bad)
{
    return submit_timeline(rec, n, src, tag, false, 0, seq, bad);
}

esp_err_t hid_submit_timeline_ex(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, unsigned flags,
                                 uint32_t *seq, size_t *bad)
{
    return submit_timeline(rec, n, src, tag, false, flags, seq, bad);
}

esp_err_t hid_submit_timeline_mark(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, uint32_t *seq,
                                   size_t *bad)
{
    return submit_timeline(rec, n, src, tag, true, 0, seq, bad);
}

// 调用方持锁：扔掉 src 排着还没执行的项，不松开（替换 / hid_clear）。正在执行的项只有还在等它的时刻才中止
//（已经在发帧的让它发完，免得留下半个按键）。返回扔掉几项
static uint32_t drop_queued_locked(hid_src_t src, const char *why)
{
    s_flushes[src]++;
    const bool stop_run = s_running && s_run_src == src && s_run_wait;
    uint32_t items = stop_run ? 1 : 0, from = stop_run ? s_run_seq : 0, to = stop_run ? s_run_seq : 0;
    uint16_t keep = 0;
    for (uint16_t i = 0; i < s_count; i++) {
        const hid_item_t *it = &s_q[(s_head + i) % HID_QUEUE_MAX];
        if (it->src == src) {
            if (!items) from = it->seq;
            to = it->seq;
            items++;
            continue;
        }
        if (keep != i) s_q[(s_head + keep) % HID_QUEUE_MAX] = *it;
        keep++;
    }
    s_count = keep;
    drop_note_locked(why, from, to, items);
    if (stop_run) s_gen++;
    uint32_t done = s_last_seq;
    if (s_running && !stop_run) done = s_run_seq - 1;
    else if (s_count) done = s_q[s_head].seq - 1;
    if (done > s_done_seq) s_done_seq = done;
    if (s_batch.on && s_batch.src == src && (stop_run || !s_running)) s_batch.on = false;
    return items;
}

uint32_t hid_clear(hid_src_t src)
{
    if (!s_lock) return 0;
    LOCK();
    const uint32_t n = drop_queued_locked(src, "clear");
    s_freeze |= (uint8_t)(1u << src);
    UNLOCK();
    wake();
    return n;
}

static esp_err_t submit_timeline(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, bool mark,
                                 unsigned flags, uint32_t *seq, size_t *bad)
{
    if (bad) *bad = n;
    if (!s_lock) return ESP_ERR_INVALID_STATE;
    if (!rec || n == 0) {
        if (bad) *bad = 0;
        return ESP_ERR_INVALID_ARG;
    }
    if (tag && !hid_tag_valid(tag)) return ESP_ERR_INVALID_ARG;   // *bad = n：不是记录的错
    {
        size_t at = n;
        if (hid_timeline_scan(rec, n, &at)) {
            if (bad) *bad = at;
            return ESP_ERR_INVALID_ARG;
        }
    }
    for (size_t i = 0; i < n; i++) {   // 写法都对，再看和这次开机的 USB 模式合不合
        if (!hid_timeline_op_fits(rec[i * HID_TL_REC_SIZE + 2], s_mode)) {
            if (bad) *bad = i;
            return ESP_ERR_NOT_SUPPORTED;
        }
    }

    LOCK();
    const bool open = src == HID_SRC_NET ? armed_locked() : s_app;
    esp_err_t err = ESP_OK;
    if (!open) err = ESP_ERR_INVALID_STATE;
    else if (!hid_mounted()) err = ESP_ERR_NOT_FINISHED;
    else {
        size_t used = s_count;
        if (flags & (HID_TLF_REPLACE | HID_TLF_KEEP)) {   // 替换会先扔掉这个来源排着的：按扔掉之后算空位
            used = 0;
            for (uint16_t i = 0; i < s_count; i++) used += s_q[(s_head + i) % HID_QUEUE_MAX].src != src;
        }
        if (n > (size_t)HID_QUEUE_MAX - used) err = ESP_ERR_NO_MEM;
    }
    if (err != ESP_OK) {
        UNLOCK();
        return err;
    }
    if (flags & (HID_TLF_REPLACE | HID_TLF_KEEP)) {
        drop_queued_locked(src, "replace");
        if (!(flags & HID_TLF_KEEP)) s_freeze |= (uint8_t)(1u << src);
        s_rebase = true;
    }
    const uint32_t id = ++s_last_seq;
    if (src == HID_SRC_NET) s_net_last_us = now_us();
    batch_record_locked(id, n, tag);
    for (size_t i = 0; i < n; i++) {
        hid_item_t it = tl_item(rec + i * HID_TL_REC_SIZE, id, src);
        it.mark = mark;
        push_locked(&it);
    }
    UNLOCK();
    if (seq) *seq = id;
    wake();
    return ESP_OK;
}

esp_err_t hid_pad_probe(uint16_t ms, uint32_t *seq)
{
    if (!s_lock) return ESP_ERR_INVALID_STATE;
    if (ms < HID_PROBE_MS_MIN || ms > HID_PROBE_MS_MAX) return ESP_ERR_INVALID_ARG;
    if (s_mode != HID_USB_XINPUT) return ESP_ERR_NOT_SUPPORTED;
    LOCK();
    esp_err_t err = ESP_OK;
    if (!armed_locked()) err = ESP_ERR_INVALID_STATE;
    else if (!hid_mounted()) err = ESP_ERR_NOT_FINISHED;
    else if (s_count >= HID_QUEUE_MAX) err = ESP_ERR_NO_MEM;
    if (err != ESP_OK) {
        UNLOCK();
        return err;
    }
    const uint32_t id = ++s_last_seq;
    s_net_last_us = now_us();
    batch_record_locked(id, 1, "pad_probe");
    const hid_item_t it = {.type = HID_A_PAD_PROBE, .ms = ms, .seq = id, .src = HID_SRC_NET};
    push_locked(&it);
    UNLOCK();
    if (seq) *seq = id;
    wake();
    return ESP_OK;
}

void hid_cancel(hid_src_t src)
{
    if (!s_lock) return;
    LOCK();
    flush_src_locked(src, "cancel");
    UNLOCK();
    wake();
}

uint32_t hid_flush_count(hid_src_t src)
{
    if (!s_lock) return 0;
    LOCK();
    const uint32_t n = s_flushes[src];
    UNLOCK();
    return n;
}

uint32_t hid_exec_mark_count(void)
{
    if (!s_lock) return 0;
    LOCK();
    const uint32_t n = s_exec_mark;
    UNLOCK();
    return n;
}

uint32_t hid_exec_count(hid_src_t src)
{
    if (!s_lock || (unsigned)src >= sizeof(s_exec) / sizeof(s_exec[0])) return 0;
    LOCK();
    const uint32_t n = s_exec[src];
    UNLOCK();
    return n;
}

bool hid_src_open(hid_src_t src)
{
    if (!s_lock) return false;
    LOCK();
    const bool open = src == HID_SRC_NET ? armed_locked() : s_app;
    UNLOCK();
    return open;
}

size_t hid_queue_free(void)
{
    if (!s_lock) return 0;
    LOCK();
    const size_t n = HID_QUEUE_MAX - s_count;
    UNLOCK();
    return n;
}

uint32_t hid_done_seq(void)
{
    if (!s_lock) return 0;
    LOCK();
    const uint32_t n = s_done_seq;
    UNLOCK();
    return n;
}

bool hid_busy(void)
{
    if (!s_lock) return false;
    LOCK();
    const bool busy = s_count > 0 || s_running || s_pad_varying;
    UNLOCK();
    return busy;
}

// ---------------- 闸门 ----------------

static int32_t armed_left_s_locked(void)
{
    if (!armed_locked()) return 0;
    return (int32_t)((s_arm_until_us - now_us() + 999999) / 1000000);
}

static void set_stopped_locked(const char *why)
{
    s_stopped = true;
    strncpy(s_stop_why, why, sizeof(s_stop_why) - 1);
    s_stop_why[sizeof(s_stop_why) - 1] = 0;
    s_stop_ms = (uint32_t)(now_us() / 1000);
}

// 租约到期（why "lease"），或网络来源按着键空等太久（why "idle"，租约提前到期）：
// 清掉网络项、松开全部、上锁；应用来源照常
static void lease_expire(bool idle)
{
    const char *why = idle ? "idle" : "lease";
    LOCK();
    if (!s_armed || (!idle && armed_locked())) {   // 已上锁，或刚续期
        UNLOCK();
        return;
    }
    const uint32_t dropped = flush_src_locked(HID_SRC_NET, why);
    s_armed = false;
    set_stopped_locked(why);
    esp_timer_stop(s_arm_timer);        // 锁内停：不会和并发的续期打架
    UNLOCK();
    wake();
    status_clear(STATUS_HID_ARMED);
    status_event(STATUS_HID_STOPPED, -1, why);
    if (idle) ESP_LOGW(TAG, "网络来源按着键 %lld 秒没有新动作：当主机没了，清网络来源（丢 %lu 项）、松开全部、上锁",
                       NET_IDLE_HELD_US / 1000000, (unsigned long)dropped);
    else ESP_LOGW(TAG, "租约到期：清网络来源（丢 %lu 项）、松开全部、上锁", (unsigned long)dropped);
}

// 持锁：网络来源按着键（应用来源关着，按着的只能是网络来源的）、没有排队或在执行的项，
// 且 NET_IDLE_HELD_US 内没有入队、续期、执行完一项。主机被杀或断网时不必等满整个租约（最长 600 秒）
static bool net_idle_held_locked(void)
{
    if (!armed_locked() || s_app || s_count || s_running) return false;
    const pad_state_t *p = &s_snap_pad;
    const bool pad_held = p->buttons || p->lt || p->rt || p->lx || p->ly || p->rx || p->ry;
    if (!s_snap_nkeys && !s_snap_btn && !s_snap_consumer && !pad_held) return false;
    return now_us() - s_net_last_us > NET_IDLE_HELD_US;
}

// 每秒一次：更新倒计时，到期按租约到期处理。HID_ARMED 在锁内置：不会和 hid_stop 的清除交错、留下残影
static void arm_tick(void *arg)
{
    LOCK();
    const int32_t left = armed_left_s_locked();
    const bool idle = left > 0 && net_idle_held_locked();
    if (left > 0 && !idle) status_set(STATUS_HID_ARMED, left, NULL);
    UNLOCK();
    if (left <= 0 || idle) lease_expire(idle);
}

esp_err_t hid_arm(uint32_t seconds)
{
    if (!s_lock) return ESP_ERR_INVALID_STATE;
    if (seconds < 1 || seconds > 600) return ESP_ERR_INVALID_ARG;
    LOCK();
    const bool renew = armed_locked();
    s_armed = true;
    s_arm_until_us = now_us() + (int64_t)seconds * 1000000;
    s_net_last_us = now_us();
    esp_timer_stop(s_arm_timer);
    esp_timer_start_periodic(s_arm_timer, 1000000);
    UNLOCK();
    status_set(STATUS_HID_ARMED, (int32_t)seconds, NULL);
    ESP_LOGI(TAG, "网络来源%s %u 秒", renew ? "续期" : "解锁", (unsigned)seconds);
    return ESP_OK;
}

// 只上锁；已入队的动作照常发完。主机的 disarm 走 hid_stop
void hid_disarm(void)
{
    if (!s_lock) return;
    LOCK();
    s_armed = false;
    esp_timer_stop(s_arm_timer);
    UNLOCK();
    status_clear(STATUS_HID_ARMED);
}

bool hid_armed(void)
{
    if (!s_lock) return false;
    LOCK();
    const bool a = armed_locked();
    UNLOCK();
    return a;
}

void hid_app_allow(bool allow)
{
    if (!s_lock) return;
    LOCK();
    const bool closing = s_app && !allow;
    s_app = allow;
    s_app_paused = false;
    if (closing) flush_src_locked(HID_SRC_APP, "app_off");   // 清掉应用项、松开全部；网络项照常
    UNLOCK();
    if (closing) wake();
    ESP_LOGI(TAG, "应用来源%s", allow ? "开" : "关");
}

void hid_stop(const char *why)
{
    if (!s_lock) return;
    if (!why) why = "";
    LOCK();
    // last_drop.why：主机急停（POST /v1/hid/disarm 调 hid_stop("host")）记 disarm，其余（BOOT 等）记 stop
    const uint32_t dropped = flush_locked(strcmp(why, "host") == 0 ? "disarm" : "stop");
    s_armed = false;
    if (s_app) s_app_paused = true;
    s_app = false;
    set_stopped_locked(why);
    esp_timer_stop(s_arm_timer);
    UNLOCK();
    wake();
    status_clear(STATUS_HID_ARMED);
    status_event(STATUS_HID_STOPPED, -1, why);
    ESP_LOGW(TAG, "急停：%s（丢 %lu 项）", why, (unsigned long)dropped);
}

void hid_lock(void)
{
    if (!s_lock) return;
    LOCK();
    const bool was = s_armed;
    const uint32_t dropped = flush_src_locked(HID_SRC_NET, "lock");
    s_armed = false;
    esp_timer_stop(s_arm_timer);
    UNLOCK();
    wake();
    status_clear(STATUS_HID_ARMED);
    if (was || dropped) ESP_LOGI(TAG, "网络来源收尾上锁：清网络来源（丢 %lu 项）、松开全部", (unsigned long)dropped);
}

bool hid_app_paused(void)
{
    if (!s_lock) return false;
    LOCK();
    const bool p = s_app_paused;
    UNLOCK();
    return p;
}

bool hid_app_resume(void)
{
    if (!s_lock) return false;
    LOCK();
    const bool resume = s_app_paused;
    if (resume) {
        s_app_paused = false;
        s_app = true;
    }
    UNLOCK();
    if (resume) ESP_LOGI(TAG, "应用来源恢复（BOOT）");
    return resume;
}

// 这一手势有没有急停的一按：双击里第一下是急停、第二下不是，第二下与双击事件也算（docs/interfaces.md 第 2 节）。
// stick_button 在新手势按下时清标记、双击的第二下保留第一下的
bool hid_press_was_stop(void) { return s_press_stop || button_press_stop(); }

void hid_core_usb_up(void)
{
    s_recover = true;
    wake();
}

void hid_core_pad_in_done(void) { wake(); }

void hid_core_usb_lost(void)
{
    if (!s_lock) return;
    LOCK();
    const bool busy = s_count > 0 || s_active;
    const uint32_t dropped = flush_locked("usb");
    UNLOCK();
    wake();
    if (busy) ESP_LOGW(TAG, "USB 断开或挂起，丢掉未发的动作（%lu 项）", (unsigned long)dropped);
}

// ---------------- 输出 ----------------

static inline bool aborted(uint32_t gen) { return gen != s_gen; }

static void set_active(bool on)
{
    if (s_active == on) return;
    s_active = on;
    if (on) status_set(STATUS_HID_ACTIVE, -1, NULL);
    else status_clear(STATUS_HID_ACTIVE);
}

static uint32_t held_check(const held_rec_t *r)
{
    uint32_t h = r->magic ^ 0x9E3779B9u;
    const uint8_t *p = r->kb;
    for (size_t i = 0; i < offsetof(held_rec_t, check) - offsetof(held_rec_t, kb); i++) h = (h ^ p[i]) * 16777619u;
    return h;
}

static bool held_dirty(const held_rec_t *r)
{
    if (r->btn || r->consumer) return true;
    for (int i = 0; i < 8; i++) {
        if (r->kb[i]) return true;
    }
    return false;
}

// 发出一帧后记下电脑端的按住状态（只输出任务调）
static void held_note(uint8_t rid, const uint8_t *d)
{
    switch (rid) {
    case HID_RID_KEYBOARD: memcpy(s_hrec.kb, d, 8); break;
    case HID_RID_MOUSE:    s_hrec.btn = d[0]; break;
    case HID_RID_CONSUMER: s_hrec.consumer = (uint16_t)(d[0] | d[1] << 8); break;
    default: return;
    }
    s_hrec.magic = HELD_MAGIC;
    s_hrec.check = held_check(&s_hrec);
    s_rtc_held = s_hrec;
}

// 睡到 end（esp_timer 微秒），只在输出任务里调；急停（代号变了）时提前返回 false。
// 不能只靠 ulTaskNotifyTake 的节拍超时：1 kHz 节拍向上取整，每次晚 0–1 ms。贴着 4 ms 帧下限时，
// 上一帧晚了，下一帧又得从它的实际时刻再等满 4 ms，每帧累积约 1 ms，名义 250 Hz 只跑到约 200 Hz（12-09 pad-rate 实测）。
// 所以到点由 esp_timer 单次定时器叫醒（微秒级），节拍超时只兜底；剩不到 WAKE_SPIN_US 就原地忙等
#define WAKE_SPIN_US 60
static esp_timer_handle_t s_wake_timer;

static void wake_cb(void *arg) { wake(); }

static bool sleep_until(uint32_t gen, int64_t end)
{
    for (int64_t left = end - now_us(); left > 0; left = end - now_us()) {
        if (aborted(gen)) return false;
        if (left <= WAKE_SPIN_US) {
            esp_rom_delay_us((uint32_t)left);
            break;
        }
        esp_timer_stop(s_wake_timer);
        esp_timer_start_once(s_wake_timer, (uint64_t)(left - WAKE_SPIN_US / 2));
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(left / 1000 + 2));
    }
    return !aborted(gen);
}

// 发一帧：离上一帧不少于 gap_us，等端点空闲；被急停或断开就返回 false
static bool send_frame(uint32_t gen, uint32_t gap_us, uint8_t rid, const void *data, uint16_t len)
{
    if (!sleep_until(gen, s_last_frame_us + gap_us)) return false;
    // 还连着却没发出去：本地按住状态已经改了，电脑端没跟上（例如松键那帧丢了，电脑一直按着）。
    // 记下 s_desync，输出任务空下来时重发当前状态。急停或断开不算：前者随后松开一切，后者重新枚举时 recover_held 补
    for (int i = 0; !hid_usb_ready(); i++) {
        if (aborted(gen) || !hid_mounted()) return false;
        if (i >= READY_WAIT_MS) {
            s_desync = true;
            return false;
        }
        vTaskDelay(1);
    }
    if (aborted(gen)) return false;
    const int64_t t_send = now_us();   // 帧的时刻记发出那一刻，不含发送本身的耗时（否则每帧把它累积进下一帧的间隔）
    if (!hid_usb_send(rid, data, len)) {
        if (hid_mounted()) s_desync = true;
        return false;
    }
    s_last_frame_us = t_send;
    held_note(rid, data);
    return true;
}

// 重新枚举 / 恢复后：电脑端还记着按住的，补按一下再松开（输出任务里调）。
// xinput 模式没有键盘鼠标可补：手柄重新枚举后电脑当新手柄、状态从回中开始，记录作废即可
static void recover_held(void)
{
    if (s_mode == HID_USB_XINPUT) {
        if (held_dirty(&s_hrec)) {
            memset(&s_hrec, 0, sizeof(s_hrec));
            s_rtc_held = s_hrec;
        }
        return;
    }
    if (!held_dirty(&s_hrec) || !hid_mounted()) return;
    vTaskDelay(pdMS_TO_TICKS(RECOVER_DELAY_MS));
    const held_rec_t r = s_hrec;
    const uint32_t gen = s_gen;
    static const uint8_t z[8] = {0};
    bool ok = true;
    for (int i = 0; i < 8; i++) {
        if (r.kb[i]) {
            ok = send_frame(gen, FRAME_US, HID_RID_KEYBOARD, r.kb, 8) && send_frame(gen, FRAME_US, HID_RID_KEYBOARD, z, 8);
            break;
        }
    }
    if (ok && r.btn) {
        const uint8_t m[5] = {r.btn};
        ok = send_frame(gen, FRAME_US, HID_RID_MOUSE, m, 5) && send_frame(gen, FRAME_US, HID_RID_MOUSE, z, 5);
    }
    if (ok && r.consumer) {
        const uint8_t c[2] = {(uint8_t)(r.consumer & 0xFF), (uint8_t)(r.consumer >> 8)};
        ok = send_frame(gen, FRAME_US, HID_RID_CONSUMER, c, 2) && send_frame(gen, FRAME_US, HID_RID_CONSUMER, z, 2);
    }
    ESP_LOGW(TAG, "电脑端还按着（修饰 %02X 键 %02X %02X %02X 鼠标键 %02X 多媒体 %04X），补按再松开%s",
             r.kb[0], r.kb[2], r.kb[3], r.kb[4], r.btn, r.consumer, ok ? "" : "：没发完，下次枚举再补");
}

// 正常重启前（esp_restart 的关机钩子，崩溃不走这里）：清队列、等输出任务发全零报告
static void hid_shutdown(void)
{
    if (!s_lock || !hid_mounted()) return;
    if (xSemaphoreTake(s_lock, pdMS_TO_TICKS(SHUTDOWN_WAIT_MS)) != pdTRUE) return;
    flush_locked("reboot");
    xSemaphoreGive(s_lock);
    wake();
    for (int i = 0; i < SHUTDOWN_WAIT_MS / 5 && (held_dirty(&s_hrec) || s_pad_host_dirty); i++) vTaskDelay(pdMS_TO_TICKS(5));
}

// 手柄报告（XInput 输入报告 20 字节：类型 0、长度 0x14、键位字、LT、RT、LX、LY、RX、RY，小端，其余 0）
static void pad_after_send(const uint8_t *r)
{
    memcpy(s_pad_sent, r, PAD_REPORT_LEN);
    pad_eng_sent(r);
    bool dirty = false;
    for (int i = 2; i < 14; i++) dirty |= r[i] != 0;
    s_pad_host_dirty = dirty;
    s_pad_unsent = false;
    s_pad_snap_dirty = true;
}

// 等着发：急停回中、重发、探针收尾用（离上一帧不少于 gap_us，等端点空）
static bool send_pad(uint32_t gen, uint32_t gap_us)
{
    uint8_t r[PAD_REPORT_LEN];
    pad_eng_eval(now_us());
    pad_eng_report(r);
    const bool ok = send_frame(gen, gap_us, HID_RID_PAD, r, sizeof(r));
    if (ok) pad_after_send(r);
    return ok;
}

static void snap_held_locked(void);

// 引擎的一拍（不等）：按现在求值，和上一份不同且端点空着就交出一份；端点忙就留到下一拍（电脑取走上一份会叫醒）
static void pad_flush(void)
{
    const int64_t now = now_us();
    pad_eng_eval(now);
    uint8_t r[PAD_REPORT_LEN];
    pad_eng_report(r);
    if (memcmp(r, s_pad_sent, sizeof(r)) == 0) {
        s_pad_unsent = false;
    } else if (hid_mounted() && hid_usb_ready() && hid_usb_send(HID_RID_PAD, r, sizeof(r))) {
        s_last_frame_us = now;
        pad_after_send(r);
    } else {
        s_pad_unsent = true;
    }
    // 给状态查询留快照：在变化时最多每 5 毫秒一次，停下来那一刻必留
    const bool varying = pad_eng_active();
    if (varying != s_pad_var_last || (s_pad_snap_dirty && (!varying || now - s_pad_snap_us > 5000))) {
        LOCK();
        snap_held_locked();
        UNLOCK();
        s_pad_var_last = varying;
        s_pad_snap_dirty = false;
        s_pad_snap_us = now;
    }
}

static void pad_neutral(void)
{
    pad_eng_reset();
    s_pad_x_set[0] = s_pad_x_set[1] = false;
}

// 键盘报告：按住的键 + 额外一个键（0 = 无）
static bool send_keyboard(uint32_t gen, uint32_t gap_us, uint8_t extra_code, uint8_t extra_mods)
{
    uint8_t r[8] = {0};   // 修饰位、保留、6 个键
    uint8_t mods = extra_mods;
    int k = 2;
    for (int i = 0; i < s_nheld; i++) {
        const held_t *h = &s_held[i];
        mods |= h->mods;
        if (h->code >= HID_KEY_MOD_MIN && h->code <= HID_KEY_MOD_MAX) mods |= 1u << (h->code - HID_KEY_MOD_MIN);
        else if (k < 8) r[k++] = h->code;
    }
    if (extra_code >= HID_KEY_MOD_MIN && extra_code <= HID_KEY_MOD_MAX) mods |= 1u << (extra_code - HID_KEY_MOD_MIN);
    else if (extra_code && k < 8) r[k++] = extra_code;
    r[0] = mods;
    return send_frame(gen, gap_us, HID_RID_KEYBOARD, r, sizeof(r));
}

static bool send_mouse(uint32_t gen, uint32_t gap_us, int8_t x, int8_t y, int8_t wheel, int8_t pan)
{
    const uint8_t r[5] = {s_btn, (uint8_t)x, (uint8_t)y, (uint8_t)wheel, (uint8_t)pan};
    return send_frame(gen, gap_us, HID_RID_MOUSE, r, sizeof(r));
}

static bool send_consumer(uint32_t gen, uint32_t gap_us, uint16_t code)
{
    const uint8_t r[2] = {(uint8_t)(code & 0xFF), (uint8_t)(code >> 8)};
    return send_frame(gen, gap_us, HID_RID_CONSUMER, r, sizeof(r));
}

static int held_find(uint8_t code)
{
    for (int i = 0; i < s_nheld; i++) {
        if (s_held[i].code == code) return i;
    }
    return -1;
}

static int held_plain_count(void)
{
    int n = 0;
    for (int i = 0; i < s_nheld; i++) {
        if (s_held[i].code < HID_KEY_MOD_MIN) n++;
    }
    return n;
}

// 持锁、只在输出任务里调：给状态查询留一份按住状态。键 = 按住的用途码，
// 再加上按住时带的修饰位折算成的修饰键（0xE0–0xE7），即电脑看到的按住状态
static void snap_held_locked(void)
{
    uint8_t n = 0, mods = 0;
    for (int i = 0; i < s_nheld; i++) {
        s_snap_keys[n++] = s_held[i].code;
        mods |= s_held[i].mods;
    }
    for (int bit = 0; bit < 8; bit++) {
        const uint8_t code = HID_KEY_MOD_MIN + bit;
        if ((mods & (1u << bit)) && held_find(code) < 0) s_snap_keys[n++] = code;
    }
    s_snap_nkeys = n;
    s_snap_btn = s_btn;
    s_snap_consumer = s_consumer;
    pad_report_state(s_pad_sent, &s_snap_pad);
    s_snap_nsegs = (uint8_t)pad_eng_segs(s_snap_segs, PAD_CH_N, now_us());
    s_pad_varying = pad_eng_active();
}

// 持锁：输出任务取出一批的第一项时，开始记这一批（标签、项数从环里查，查不到就数队列里剩下的同批项）
static void batch_begin_locked(const hid_item_t *it)
{
    const batch_rec_t *b = &s_batches[it->seq % BATCH_RING];
    s_batch.on = true;
    s_batch.src = it->src;
    s_batch.seq = it->seq;
    s_batch.done = 0;
    s_batch.started_ms = (uint32_t)(now_us() / 1000);
    if (b->seq == it->seq) {
        s_batch.count = b->count;
        memcpy(s_batch.tag, b->tag, sizeof(s_batch.tag));
    } else {
        uint16_t n = 1;
        while (n <= s_count && s_q[(s_head + n - 1) % HID_QUEUE_MAX].seq == it->seq) n++;
        s_batch.count = n;
        s_batch.tag[0] = 0;
    }
}

// 等到 end（esp_timer 微秒）；急停时提前返回 false（微秒级准时，见 sleep_until）
static bool wait_until(uint32_t gen, int64_t end) { return sleep_until(gen, end); }

// xinput 模式的等：等到 end 的同时让引擎照常出报告。已经到点就立刻返回、不求值——
// 同一时刻（dt 为 0）的一串记录要全部执行完才求值，电脑的轮询不会插在中间（同一刻的变化进同一份报告）。
// 有片段在变化、或有报告没交出去时每毫秒醒一次；电脑取走上一份（hid_core_pad_in_done）也会叫醒
static bool pad_wait_until(uint32_t gen, int64_t end)
{
    for (;;) {
        if (aborted(gen)) return false;
        if (end - now_us() <= 0) return true;
        pad_flush();
        int64_t left = end - now_us();
        if (left <= 0) return !aborted(gen);
        if (left <= WAKE_SPIN_US) {
            esp_rom_delay_us((uint32_t)left);
            return !aborted(gen);
        }
        if ((pad_eng_active() || s_pad_unsent) && left > 1000) left = 1000;
        esp_timer_stop(s_wake_timer);
        esp_timer_start_once(s_wake_timer, (uint64_t)(left - WAKE_SPIN_US / 2));
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(left / 1000 + 2));
    }
}

// 绝对指针报告。键位恒为 0：按键只走相对鼠标报告，免得两个集合各记一份按键状态而卡键
static uint16_t s_abs_x;   // 只在输出任务里用

static bool send_absmouse(uint32_t gen, uint32_t gap_us, uint16_t x, uint16_t y)
{
    if (x == 0 && y == 0) y = 1;   // Windows 忽略 X、Y 都为 0 的绝对报告（11-30 实测）；(0,1) 仍落在像素 (0,0)
    const uint8_t r[7] = {0, (uint8_t)x, (uint8_t)(x >> 8), (uint8_t)y, (uint8_t)(y >> 8), 0, 0};
    return send_frame(gen, gap_us, HID_RID_ABSMOUSE, r, sizeof(r));
}

// 不发帧的项：排程时不受帧间隔下限约束，也不更新上一帧时刻
// 手柄记录都不发帧（只改引擎的状态，报告由引擎出）；xinput 模式的 RELEASE_ALL 也是
static bool no_frame(uint8_t type)
{
    if (type >= HID_A_PAD_DOWN && type <= HID_A_PAD_STICK) return true;
    if (type == HID_A_PAD_SEG || type == HID_A_PAD_DATA) return true;
    if (type == HID_A_RELEASE_ALL && s_mode == HID_USB_XINPUT) return true;
    return type == HID_A_WAIT || type == HID_A_ABS_X;
}

// RELEASE_ALL 末帧离首帧多久：hid 模式键盘、鼠标、Consumer 三帧；xinput 模式回中一帧
static int64_t release_span_us(void) { return s_mode == HID_USB_XINPUT ? 0 : RELEASE_SPAN_US; }

static int8_t clamp127(int v) { return (int8_t)(v > 127 ? 127 : v < -127 ? -127 : v); }

// ideal：时间线项的理想时刻（JSON 动作为 0）；多帧的时间线项按它排后面几帧
static bool run_item(const hid_item_t *it, uint32_t gen, int64_t ideal)
{
    const uint8_t code = (uint8_t)it->code;
    // 时间线帧：理想时刻已经相隔 ≥ TL_FRAME_US（排程保证平均间隔），实际间隔只留 TL_GAP_SLACK_US 的容差
    const uint32_t gap = it->tl ? TL_FRAME_US - TL_GAP_SLACK_US : FRAME_US;
    const int64_t pad_t = ideal ? ideal : now_us();   // 手柄记录生效的时刻
    switch ((hid_action_type_t)it->type) {
    case HID_A_TAP:
    case HID_A_TEXT:   // 入队时已展开，不会出现
        return send_keyboard(gen, gap, code, it->mods) && send_keyboard(gen, gap, 0, 0);
    case HID_A_DOWN: {
        const int i = held_find(code);
        if (i >= 0) {
            s_held[i].mods = it->mods;
        } else if (s_nheld >= HELD_MAX || (code < HID_KEY_MOD_MIN && held_plain_count() >= 6)) {
            ESP_LOGW(TAG, "同时按住的键超过 6 个，忽略 0x%02X", code);
            return true;
        } else {
            s_held[s_nheld++] = (held_t){.code = code, .mods = it->mods};
        }
        return send_keyboard(gen, gap, 0, 0);
    }
    case HID_A_UP:
        if (code == 0) {
            s_nheld = 0;
        } else {
            const int i = held_find(code);
            if (i >= 0) s_held[i] = s_held[--s_nheld];
        }
        return send_keyboard(gen, gap, 0, 0);
    case HID_A_MOVE: {
        if (it->tl) return send_mouse(gen, gap, (int8_t)it->dx, (int8_t)it->dy, 0, 0);   // 恰好一帧
        int dx = it->dx, dy = it->dy;
        while (dx || dy) {
            const int8_t sx = clamp127(dx), sy = clamp127(dy);
            if (!send_mouse(gen, gap, sx, sy, 0, 0)) return false;
            dx -= sx;
            dy -= sy;
        }
        return true;
    }
    case HID_A_BTN_DOWN:
        s_btn |= code;
        return send_mouse(gen, gap, 0, 0, 0, 0);
    case HID_A_BTN_UP:
        s_btn &= ~code;
        return send_mouse(gen, gap, 0, 0, 0, 0);
    case HID_A_CLICK: {
        const uint8_t keep = s_btn;
        s_btn = keep | code;
        const bool ok = send_mouse(gen, gap, 0, 0, 0, 0);
        s_btn = keep & ~code;
        return ok && send_mouse(gen, gap, 0, 0, 0, 0);
    }
    case HID_A_WHEEL:
        return send_mouse(gen, gap, 0, 0, (int8_t)it->dy, (int8_t)it->dx);
    case HID_A_MEDIA:   // 单击之后 Consumer 归零（也松开了时间线按住的码）
        s_consumer = 0;
        return send_consumer(gen, gap, it->code) && send_consumer(gen, gap, 0);
    case HID_A_CONSUMER:
        s_consumer = it->code;
        return send_consumer(gen, gap, s_consumer);
    // 手柄：先把引擎求到这条记录的时刻，再换上新的状态 / 片段；不发帧，报告由 pad_flush 出
    case HID_A_PAD_DOWN:
    case HID_A_PAD_UP:
        pad_eng_eval(pad_t);
        pad_eng_button((uint8_t)it->code, it->type == HID_A_PAD_DOWN, it->src);
        return true;
    case HID_A_PAD_TRIGGER:
        pad_eng_eval(pad_t);
        pad_eng_trigger((uint8_t)(it->code & 1), (uint8_t)it->ms, it->src);
        return true;
    case HID_A_PAD_SEG:
        if (s_seg_n != it->ms) return true;   // 数据没取全（不会发生：入队时成组校验过）
        pad_eng_eval(pad_t);
        pad_eng_seg((uint8_t)it->code, it->mods, s_seg_p, s_seg_q, s_seg_n, pad_t, it->src);
        return true;
    case HID_A_PAD_DATA:
        return true;
    case HID_A_PAD_STICK_X:
        s_pad_x[it->code & 1] = it->dx;
        s_pad_x_set[it->code & 1] = true;
        return true;
    case HID_A_PAD_STICK: {
        const int s = it->code & 1;
        pad_eng_eval(pad_t);
        pad_eng_stick((uint8_t)s, s_pad_x_set[s], s_pad_x[s], it->dy, it->src);
        s_pad_x_set[s] = false;
        return true;
    }
    case HID_A_PAD_PROBE: {   // 轮询探针：电脑每取走一份报告（IN 端点空出来）就换一个左摇杆 X，量 USB 轮询率
        // 不忙等：端点没空就等 hid_xinput.c 在 IN 发完时叫醒（最多一个节拍），不占死 core 1 上的低优先级任务
        const int64_t t0 = now_us(), end = t0 + (int64_t)it->ms * 1000;
        uint8_t r[HID_PAD_REPORT] = {0x00, HID_PAD_REPORT};
        uint32_t sent = 0;
        while (now_us() < end && !aborted(gen) && hid_mounted()) {
            if (!hid_usb_ready()) {
                ulTaskNotifyTake(pdTRUE, 1);
                continue;
            }
            const uint16_t v = (uint16_t)(sent * 997u + 1);   // 每份都不同，XInput 才会给新的包号
            r[6] = (uint8_t)v;
            r[7] = (uint8_t)(v >> 8);
            if (hid_usb_send(HID_RID_PAD, r, sizeof(r))) sent++;
        }
        const bool ok = !aborted(gen) && hid_mounted();
        LOCK();
        s_probe.seq = it->seq;
        s_probe.sent = sent;
        s_probe.ms = (uint32_t)((now_us() - t0) / 1000);
        UNLOCK();
        ESP_LOGI(TAG, "轮询探针：%lu 毫秒发了 %lu 份手柄报告%s", (unsigned long)s_probe.ms, (unsigned long)sent,
                 ok ? "" : "（中途停下）");
        s_last_frame_us = now_us();
        pad_neutral();
        memset(s_pad_sent, 0xFF, sizeof(s_pad_sent));   // 探针直接发的报告不经引擎：作废「上一份」，回中这份必发
        return ok && send_pad(gen, gap);
    }
    case HID_A_RELEASE_ALL:   // xinput：手柄回中（引擎清空，报告由 pad_flush 出）
        if (s_mode == HID_USB_XINPUT) {
            pad_neutral();
            return true;
        }
        // hid：三帧，后两帧在理想时刻 + 4 / 8 ms（另守实际帧间隔下限）
        s_nheld = 0;
        s_btn = 0;
        s_consumer = 0;
        return send_keyboard(gen, gap, 0, 0) &&
               (!ideal || wait_until(gen, ideal + TL_FRAME_US)) && send_mouse(gen, gap, 0, 0, 0, 0) &&
               (!ideal || wait_until(gen, ideal + 2 * TL_FRAME_US)) && send_consumer(gen, gap, 0);
    case HID_A_ABS_X:
        s_abs_x = it->code;
        return true;
    case HID_A_MOVETO:
        return send_absmouse(gen, gap, s_abs_x, it->code);
    case HID_A_WAIT:   // 时间线 NOP 也映射到这里（ms 0）
        if (it->ms == 0) return true;
        return s_mode == HID_USB_XINPUT ? pad_wait_until(gen, now_us() + (int64_t)it->ms * 1000)
                                        : wait_until(gen, now_us() + (int64_t)it->ms * 1000);
    }
    return true;
}

// 急停或断开之后：本地状态清零；还连着就发全零报告，让电脑松开一切
static void release_all(uint32_t gen)
{
    s_nheld = 0;
    s_btn = 0;
    s_consumer = 0;
    pad_neutral();
    if (!hid_mounted()) return;
    if (s_mode == HID_USB_XINPUT) {
        send_pad(gen, FRAME_US);
        return;
    }
    send_keyboard(gen, FRAME_US, 0, 0);
    send_mouse(gen, FRAME_US, 0, 0, 0, 0);
    send_consumer(gen, FRAME_US, 0);
}

// 持锁、只在输出任务里调：记下刚执行完的一项给监视页（只记电脑实际收到的输入）
static void mon_note_locked(const hid_item_t *it)
{
    const uint32_t ms = (uint32_t)(now_us() / 1000) | 1;   // 0 留给「没有过」
    switch ((hid_action_type_t)it->type) {
    case HID_A_TAP:
    case HID_A_DOWN:
        if (s_mon.nrecent == UI_MON_RECENT) {
            memmove(s_mon.recent_code, s_mon.recent_code + 1, UI_MON_RECENT - 1);
            memmove(s_mon.recent_mods, s_mon.recent_mods + 1, UI_MON_RECENT - 1);
            s_mon.nrecent--;
        }
        s_mon.recent_code[s_mon.nrecent] = (uint8_t)it->code;
        s_mon.recent_mods[s_mon.nrecent++] = it->mods;
        s_mon.key_seq++;
        s_mon.key_ms = ms;
        break;
    case HID_A_MOVE:
        s_mon.rel_x += it->dx;
        s_mon.rel_y += it->dy;
        s_mon.rel_ms = ms;
        break;
    case HID_A_BTN_DOWN:
    case HID_A_CLICK:
        s_mon.btn_last = (uint8_t)it->code;
        s_mon.btn_seq++;
        s_mon.btn_ms = ms;
        break;
    case HID_A_WHEEL:
        s_mon.wheel_sum += it->dy ? it->dy : it->dx;
        s_mon.wheel_ms = ms;
        break;
    case HID_A_MOVETO:
        s_mon.abs_x = s_abs_x;
        s_mon.abs_y = it->code;
        s_mon.abs_seq++;
        s_mon.abs_ms = ms;
        break;
    default: break;
    }
}

// 监视页的数据源（LVGL 任务里调，每 50 ms 一次）
static void monitor_fill(ui_hid_snap_t *o)
{
    memset(o, 0, sizeof(*o));
    if (!s_lock) return;
    LOCK();
    o->armed = armed_locked();
    o->armed_left_s = armed_left_s_locked();
    o->app_allowed = s_app;
    o->active = s_active;
    o->queue = s_count;
    o->batch_on = s_batch.on;
    o->batch_src = s_batch.src;
    o->batch_done = s_batch.done;
    o->batch_count = s_batch.count;
    memcpy(o->batch_tag, s_batch.tag, sizeof(o->batch_tag));
    o->nkeys = s_snap_nkeys < sizeof(o->keys) ? s_snap_nkeys : sizeof(o->keys);
    memcpy(o->keys, s_snap_keys, o->nkeys);
    o->btn = s_snap_btn;
    memcpy(o->recent_code, s_mon.recent_code, sizeof(o->recent_code));
    memcpy(o->recent_mods, s_mon.recent_mods, sizeof(o->recent_mods));
    o->nrecent = s_mon.nrecent;
    o->key_seq = s_mon.key_seq;
    o->key_ms = s_mon.key_ms;
    o->btn_seq = s_mon.btn_seq;
    o->btn_ms = s_mon.btn_ms;
    o->btn_last = s_mon.btn_last;
    o->wheel_sum = s_mon.wheel_sum;
    o->wheel_ms = s_mon.wheel_ms;
    o->rel_x = s_mon.rel_x;
    o->rel_y = s_mon.rel_y;
    o->rel_ms = s_mon.rel_ms;
    o->abs_x = s_mon.abs_x;
    o->abs_y = s_mon.abs_y;
    o->abs_seq = s_mon.abs_seq;
    o->abs_ms = s_mon.abs_ms;
    o->gamepad = s_mode == HID_USB_XINPUT;
    UNLOCK();
}

static void out_task(void *arg)
{
    int64_t idle_since = 0;
    for (;;) {
        if (s_recover) {
            s_recover = false;
            recover_held();
        }
        hid_item_t it = {0};
        bool have = false, rel, rebase;
        uint8_t frz;
        LOCK();
        rel = s_release;
        s_release = false;
        frz = s_freeze;
        s_freeze = 0;
        rebase = s_rebase;
        s_rebase = false;
        if (!rel && !frz && s_count) {
            it = s_q[s_head];
            s_head = (s_head + 1) % HID_QUEUE_MAX;
            s_count--;
            if (it.type == HID_A_PAD_SEG) {   // 片段的数据和它一起取出：两个来源交替执行也不会串
                s_seg_n = 0;
                while (s_seg_n < it.ms && s_seg_n < PAD_DATA_MAX && s_count &&
                       s_q[s_head].type == HID_A_PAD_DATA && s_q[s_head].seq == it.seq) {
                    s_seg_p[s_seg_n] = s_q[s_head].code;
                    s_seg_q[s_seg_n] = s_q[s_head].mods;
                    s_seg_n++;
                    s_head = (s_head + 1) % HID_QUEUE_MAX;
                    s_count--;
                }
            }
            have = true;
            s_running = true;
            s_run_wait = true;
            s_run_seq = it.seq;
            s_run_src = it.src;
            if (!s_batch.on || s_batch.seq != it.seq) batch_begin_locked(&it);
        }
        const uint32_t gen = s_gen;
        UNLOCK();

        if (frz) {   // 替换 / hid_clear：这些来源正在变化的片段停在当前值
            pad_eng_eval(now_us());
            for (uint8_t src = 0; src < 2; src++) {
                if (frz & (1u << src)) pad_eng_freeze(src);
            }
        }
        if (rebase) s_t0_us = now_us();   // 替换的那一批从现在开始
        if (frz && !rel) {
            LOCK();
            snap_held_locked();
            UNLOCK();
            continue;   // 下一圈再取新的一批
        }
        if (rel) {
            release_all(gen);
            s_t0_us = now_us();
            s_frame_ideal_us = s_last_frame_us;
            LOCK();
            snap_held_locked();
            UNLOCK();
            set_active(false);
            continue;
        }
        if (have) {
            set_active(true);
            // 时间线按理想时刻排程：本项理想时刻 = 上一项理想完成时刻 + dt，帧再不早于上一帧理想时刻 + 下限。
            // 下一项从理想时刻算起，节拍取整（每项晚 0–1 ms）不累积；落后超过 TL_RESYNC_US
            // （含空闲后的第一项）就从现在重新算，不连发补课。帧间隔下限另由 send_frame 按实际时刻保证。
            bool ok = true;
            int64_t ideal = 0;
            if (it.tl) {
                const int64_t now0 = now_us();
                ideal = s_t0_us + (int64_t)it.dt * 1000;
                if (!no_frame(it.type) && ideal < s_frame_ideal_us + TL_FRAME_US) ideal = s_frame_ideal_us + TL_FRAME_US;
                if (ideal < now0 - TL_RESYNC_US) ideal = now0;
                ok = s_mode == HID_USB_XINPUT ? pad_wait_until(gen, ideal) : wait_until(gen, ideal);
            }
            LOCK();   // 等完了：从这里起替换不再中止它
            if (gen != s_gen) ok = false;
            s_run_wait = false;
            UNLOCK();
            if (ok) ok = run_item(&it, gen, ideal);
            const uint32_t nrec = it.type == HID_A_PAD_SEG ? 1u + s_seg_n : 1u;   // 片段连同它的数据记录一起算
            const int64_t end = now_us();
            // 多帧的时间线项（RELEASE_ALL）以末帧的理想时刻为执行完的时刻
            const int64_t ideal_end = ideal + (it.type == HID_A_RELEASE_ALL ? release_span_us() : 0);
            if (it.tl && ok && end - ideal_end <= TL_RESYNC_US) {
                s_t0_us = ideal_end;
                if (!no_frame(it.type)) s_frame_ideal_us = ideal_end;
            } else {
                s_t0_us = end;
                s_frame_ideal_us = s_last_frame_us;
            }
            LOCK();
            s_running = false;
            if (it.src == HID_SRC_NET) s_net_last_us = end;
            // 代号变了：这项被清队列中止，清的时候已算进丢弃；没变却失败（帧没发出去）在这里算丢弃
            if (ok && gen == s_gen) {
                mon_note_locked(&it);
                s_sent += nrec;
                s_exec[it.src] += nrec;
                if (it.mark) s_exec_mark += nrec;
                if (s_batch.on && s_batch.seq == it.seq) s_batch.done += (uint16_t)nrec;
            } else if (gen == s_gen) {
                s_dropped++;
            }
            // 不在执行了：队首之前的批次都已发完或已丢弃（失败的项也算丢弃）
            const uint32_t done = s_count ? s_q[s_head].seq - 1 : s_last_seq;
            if (done > s_done_seq) s_done_seq = done;
            if (s_batch.on && (s_count == 0 || s_q[s_head].seq != s_batch.seq)) s_batch.on = false;
            snap_held_locked();
            UNLOCK();
            idle_since = now_us();
            continue;
        }
        if (s_desync) {   // 有帧没发出去：空下来重发当前按住状态（全量报告），直到发出去或断开
            s_desync = false;
            if (hid_mounted()) {
                if (s_mode == HID_USB_XINPUT) {
                    send_pad(gen, FRAME_US);
                } else {
                    send_keyboard(gen, FRAME_US, 0, 0);
                    send_mouse(gen, FRAME_US, 0, 0, 0, 0);
                    send_consumer(gen, FRAME_US, s_consumer);
                }
                if (s_desync) ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(DESYNC_RETRY_MS));
                else ESP_LOGW(TAG, "有一帧没发出去，已重发当前按住状态");
                continue;
            }
        }
        if (s_mode == HID_USB_XINPUT && hid_mounted()) {   // 队列空着：引擎照常出报告
            pad_flush();
            if (pad_eng_active() || s_pad_unsent) {
                set_active(true);
                idle_since = now_us();
                ulTaskNotifyTake(pdTRUE, 1);   // 电脑取走上一份会叫醒；否则最多一个节拍（1 毫秒）
                continue;
            }
        }
        if (s_active) {
            const int64_t left_ms = ACTIVE_HOLD_MS - (now_us() - idle_since) / 1000;
            if (left_ms <= 0) set_active(false);
            else ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(left_ms));
        } else {
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        }
    }
}

// ---------------- 状态 ----------------

void hid_state_json(cJSON *o)
{
    LOCK();
    const bool armed = armed_locked();
    const int32_t left = armed_left_s_locked();
    const bool app = s_app, app_paused = s_app_paused;
    const uint32_t queue = s_count, sent = s_sent, last = s_last_seq, done = s_done_seq, dropped = s_dropped;
    const typeof(s_last_drop) last_drop = s_last_drop;
    const bool stopped = s_stopped;
    char why[sizeof(s_stop_why)];
    memcpy(why, s_stop_why, sizeof(why));
    const uint32_t stop_ms = s_stop_ms;
    uint8_t keys[sizeof(s_snap_keys)];
    const uint8_t nkeys = s_snap_nkeys, btn = s_snap_btn;
    const uint16_t consumer = s_snap_consumer;
    memcpy(keys, s_snap_keys, nkeys);
    const batch_cur_t batch = s_batch;
    const pad_state_t pad = s_snap_pad;
    pad_seg_info_t segs[PAD_CH_N];
    const uint8_t nsegs = s_snap_nsegs;
    memcpy(segs, s_snap_segs, sizeof(segs));
    const typeof(s_probe) probe = s_probe;
    UNLOCK();
    const uint8_t leds = hid_usb_leds();

    cJSON_AddStringToObject(o, "usb", hid_usb_mode_name(s_mode));
    cJSON_AddBoolToObject(o, "mounted", hid_mounted());
    cJSON_AddBoolToObject(o, "armed", armed);
    cJSON_AddNumberToObject(o, "armed_left_s", left);
    cJSON_AddBoolToObject(o, "app_allowed", app);
    cJSON_AddBoolToObject(o, "app_paused", app_paused);
    cJSON_AddBoolToObject(o, "active", s_active);
    cJSON_AddNumberToObject(o, "queue", queue);
    cJSON_AddNumberToObject(o, "queue_max", HID_QUEUE_MAX);
    cJSON_AddNumberToObject(o, "sent", sent);            // 旧名，同 executed，留着兼容
    cJSON_AddNumberToObject(o, "executed", sent);        // 开机以来实际执行完的项数（全部来源）
    cJSON_AddNumberToObject(o, "dropped", dropped);      // 开机以来丢弃的项数（清队列丢的 + 执行失败的）
    cJSON_AddNumberToObject(o, "last_seq", last);
    cJSON_AddNumberToObject(o, "done_seq", done);        // seq ≤ done_seq 的批次都已执行完或已丢弃
    if (last_drop.why) {   // 最近一次丢了项的清队列
        cJSON *d = cJSON_AddObjectToObject(o, "last_drop");
        cJSON_AddStringToObject(d, "why", last_drop.why);
        cJSON_AddNumberToObject(d, "seq_from", last_drop.seq_from);
        cJSON_AddNumberToObject(d, "seq_to", last_drop.seq_to);
        cJSON_AddNumberToObject(d, "items", last_drop.items);
    } else {
        cJSON_AddNullToObject(o, "last_drop");
    }
    cJSON *l = cJSON_AddObjectToObject(o, "leds");
    cJSON_AddBoolToObject(l, "num", leds & 0x01);
    cJSON_AddBoolToObject(l, "caps", leds & 0x02);
    cJSON_AddBoolToObject(l, "scroll", leds & 0x04);
    cJSON *h = cJSON_AddObjectToObject(o, "held");
    cJSON *k = cJSON_AddArrayToObject(h, "keys");
    for (int i = 0; i < nkeys; i++) cJSON_AddItemToArray(k, cJSON_CreateNumber(keys[i]));
    cJSON_AddNumberToObject(h, "buttons", btn);
    cJSON_AddNumberToObject(h, "consumer", consumer);
    // 手柄（只在 xinput 模式）：电脑看到的状态，以及电脑发来的震动与玩家灯
    if (s_mode == HID_USB_XINPUT) {
        cJSON *p = cJSON_AddObjectToObject(o, "pad");
        cJSON *pb = cJSON_AddArrayToObject(p, "buttons");
        for (int bit = 0; bit < 16; bit++) {
            if ((pad.buttons & (1u << bit)) && hid_pad_button_name(bit))
                cJSON_AddItemToArray(pb, cJSON_CreateString(hid_pad_button_name(bit)));
        }
        cJSON_AddNumberToObject(p, "lt", pad.lt);
        cJSON_AddNumberToObject(p, "rt", pad.rt);
        cJSON_AddNumberToObject(p, "lx", pad.lx);
        cJSON_AddNumberToObject(p, "ly", pad.ly);
        cJSON_AddNumberToObject(p, "rx", pad.rx);
        cJSON_AddNumberToObject(p, "ry", pad.ry);
        cJSON *sg = cJSON_AddArrayToObject(p, "segs");   // 正在变化的通道（docs/pad-actions.md 第 8.5 节）
        for (uint8_t i = 0; i < nsegs; i++) {
            static const char *const CH[4] = {"lt", "rt", "left", "right"};
            cJSON *e = cJSON_CreateObject();
            const uint8_t ch = segs[i].ch;
            cJSON_AddStringToObject(e, "ch", ch < 16 ? hid_pad_button_name(ch) : CH[ch - 16]);
            cJSON_AddStringToObject(e, "curve", segs[i].curve == PAD_CURVE_RAMP ? "ramp" : "osc");
            if (segs[i].left_ms < 0) cJSON_AddNullToObject(e, "left_ms");
            else cJSON_AddNumberToObject(e, "left_ms", segs[i].left_ms);
            cJSON_AddItemToArray(sg, e);
        }
        uint8_t rl, rr, led;
        hid_usb_pad_feedback(&rl, &rr, &led);
        cJSON *ru = cJSON_AddArrayToObject(p, "rumble");
        cJSON_AddItemToArray(ru, cJSON_CreateNumber(rl));
        cJSON_AddItemToArray(ru, cJSON_CreateNumber(rr));
        cJSON_AddNumberToObject(p, "led", led);
        if (probe.seq) {   // 最近一次轮询探针（POST /v1/hid/pad_probe）
            cJSON *pr = cJSON_AddObjectToObject(p, "probe");
            cJSON_AddNumberToObject(pr, "seq", probe.seq);
            cJSON_AddNumberToObject(pr, "sent", probe.sent);
            cJSON_AddNumberToObject(pr, "ms", probe.ms);
        } else {
            cJSON_AddNullToObject(p, "probe");
        }
    } else {
        cJSON_AddNullToObject(o, "pad");
    }
    if (batch.on) {
        cJSON *b = cJSON_AddObjectToObject(o, "batch");
        cJSON_AddNumberToObject(b, "seq", batch.seq);
        if (batch.tag[0]) cJSON_AddStringToObject(b, "tag", batch.tag);
        else cJSON_AddNullToObject(b, "tag");
        cJSON_AddNumberToObject(b, "started_ms", batch.started_ms);
        cJSON_AddNumberToObject(b, "done", batch.done);
        cJSON_AddNumberToObject(b, "count", batch.count);
    } else {
        cJSON_AddNullToObject(o, "batch");
    }
    if (stopped) {
        cJSON *s = cJSON_AddObjectToObject(o, "stopped");
        cJSON_AddStringToObject(s, "why", why);
        cJSON_AddNumberToObject(s, "ms", stop_ms);
    } else {
        cJSON_AddNullToObject(o, "stopped");
    }
}

static void info_hid(cJSON *root)
{
    cJSON *h = cJSON_AddObjectToObject(root, "hid");
    cJSON_AddStringToObject(h, "usb", hid_usb_mode_name(s_mode));
    cJSON_AddBoolToObject(h, "mounted", hid_mounted());
    cJSON_AddBoolToObject(h, "armed", hid_armed());
}

// ---------------- BOOT 急停 ----------------

// 只旁听：解锁或输出期间按下即急停，平时不管（BOOT 还用于进恢复、配网）
// BOOT 事件环（GET /v1/button）：主机按 since 增量取。只在按键任务里写，读的时候持 s_btn_mux
#define BTN_RING 32
static struct {
    uint32_t seq, ms;
    uint8_t ev;
    bool stop;
} s_btn_ring[BTN_RING];
static uint32_t s_btn_seq;
static portMUX_TYPE s_btn_mux = portMUX_INITIALIZER_UNLOCKED;
static const char *const s_btn_names[] = {"down", "up", "click", "double", "long", "hold"};

static void on_button(button_event_t ev, void *ctx)
{
    if (ev == BUTTON_DOWN) {
        // 电脑端还按着键（应用 hid.down 后在定时器里等、队列早空了）也算输出中：急停要松开它
        LOCK();
        const bool held = s_snap_nkeys || s_snap_btn || s_snap_consumer;
        const bool live = armed_locked() || s_count > 0 || s_active || s_running || held;
        UNLOCK();
        s_press_stop = live;
        if (live) {
            button_mark_stop();   // 系统手势（配对允许 / 拒绝）据此不认这一按
            hid_stop("boot");
        }
    }
    if ((unsigned)ev >= sizeof(s_btn_names) / sizeof(s_btn_names[0])) return;
    taskENTER_CRITICAL(&s_btn_mux);
    const uint32_t seq = ++s_btn_seq;
    s_btn_ring[seq % BTN_RING].seq = seq;
    s_btn_ring[seq % BTN_RING].ms = (uint32_t)(now_us() / 1000);
    s_btn_ring[seq % BTN_RING].ev = (uint8_t)ev;
    s_btn_ring[seq % BTN_RING].stop = hid_press_was_stop();
    taskEXIT_CRITICAL(&s_btn_mux);
}

void hid_button_json(uint32_t since, uint32_t max, cJSON *o)
{
    typeof(s_btn_ring) ring;
    taskENTER_CRITICAL(&s_btn_mux);
    const uint32_t last = s_btn_seq;
    memcpy(ring, s_btn_ring, sizeof(ring));
    taskEXIT_CRITICAL(&s_btn_mux);
    if (max < 1 || max > BTN_RING) max = BTN_RING;
    uint32_t from = since + 1;
    if (last >= BTN_RING && from < last - BTN_RING + 1) from = last - BTN_RING + 1;   // 太旧的已被覆盖
    if (last >= from && last - from + 1 > max) from = last - max + 1;
    cJSON_AddNumberToObject(o, "next", last);
    cJSON_AddBoolToObject(o, "down", button_is_down());
    cJSON_AddBoolToObject(o, "press_stop", hid_press_was_stop());
    cJSON *arr = cJSON_AddArrayToObject(o, "events");
    for (uint32_t s = from; s <= last && s != 0; s++) {
        const typeof(ring[0]) *e = &ring[s % BTN_RING];
        if (e->seq != s) continue;
        cJSON *j = cJSON_CreateObject();
        cJSON_AddNumberToObject(j, "seq", e->seq);
        cJSON_AddNumberToObject(j, "ms", e->ms);
        cJSON_AddStringToObject(j, "ev", s_btn_names[e->ev]);
        cJSON_AddBoolToObject(j, "stop", e->stop);
        cJSON_AddItemToArray(arr, j);
    }
}

// ---------------- /v1/usb 的重启 ----------------

static void restart_cb(void *arg) { esp_restart(); }

void hid_schedule_restart(uint32_t delay_ms)
{
    net_set_restart_cause("usb");   // 下次开机黑匣子文件名记 sw_usb
    esp_timer_stop(s_restart_timer);
    esp_timer_start_once(s_restart_timer, (uint64_t)delay_ms * 1000);
}

// ---------------- 启动 ----------------

esp_err_t hid_init(void)
{
    if (s_lock) return ESP_ERR_INVALID_STATE;
    s_q = heap_caps_malloc(sizeof(hid_item_t) * HID_QUEUE_MAX, MALLOC_CAP_SPIRAM);
    if (!s_q) s_q = malloc(sizeof(hid_item_t) * HID_QUEUE_MAX);
    ESP_RETURN_ON_FALSE(s_q, ESP_ERR_NO_MEM, TAG, "队列内存不足");
    s_batches = heap_caps_calloc(BATCH_RING, sizeof(batch_rec_t), MALLOC_CAP_SPIRAM);
    if (!s_batches) s_batches = calloc(BATCH_RING, sizeof(batch_rec_t));
    ESP_RETURN_ON_FALSE(s_batches, ESP_ERR_NO_MEM, TAG, "批次表内存不足");

    const esp_timer_create_args_t arm_args = {.callback = arm_tick, .name = "hid_arm"};
    ESP_RETURN_ON_ERROR(esp_timer_create(&arm_args, &s_arm_timer), TAG, "arm timer");
    const esp_timer_create_args_t rst_args = {.callback = restart_cb, .name = "hid_rst"};
    ESP_RETURN_ON_ERROR(esp_timer_create(&rst_args, &s_restart_timer), TAG, "restart timer");
    const esp_timer_create_args_t wake_args = {.callback = wake_cb, .name = "hid_wake"};
    ESP_RETURN_ON_ERROR(esp_timer_create(&wake_args, &s_wake_timer), TAG, "wake timer");

    // 上次开机最后记下的电脑端按住状态（上电时 RTC 是乱的，校验不过就当没有）
    if (s_rtc_held.magic == HELD_MAGIC && s_rtc_held.check == held_check(&s_rtc_held)) s_hrec = s_rtc_held;
    if (held_dirty(&s_hrec)) ESP_LOGW(TAG, "上次开机结束时电脑端还按着键，枚举后补按再松开");

    s_lock = xSemaphoreCreateMutex();
    ESP_RETURN_ON_FALSE(s_lock, ESP_ERR_NO_MEM, TAG, "mutex");
    ESP_RETURN_ON_FALSE(xTaskCreatePinnedToCore(out_task, "hid_out", OUT_STACK, NULL, OUT_PRIO, &s_task, OUT_CORE) == pdPASS,
                        ESP_ERR_NO_MEM, TAG, "输出任务");

    s_mode = hid_usb_mode();
    if (s_mode == HID_USB_HID || s_mode == HID_USB_XINPUT) {
        ESP_LOGW(TAG, "USB 模式 %s：安装 TinyUSB，USB 串口 / JTAG 随之断开", hid_usb_mode_name(s_mode));
        ESP_RETURN_ON_ERROR(hid_usb_install(s_mode == HID_USB_XINPUT), TAG, "TinyUSB");
        if (s_mode == HID_USB_XINPUT) status_set(STATUS_USB_XINPUT, -1, NULL);   // 屏幕：主页「手柄」标识、状态栏图标
    } else {
        ESP_LOGI(TAG, "USB 模式 serial：不装 TinyUSB，保留 USB 串口");
    }

    ESP_RETURN_ON_ERROR(esp_register_shutdown_handler(hid_shutdown), TAG, "关机钩子");
    ESP_RETURN_ON_ERROR(hid_api_register(), TAG, "路由");
    ESP_RETURN_ON_ERROR(button_subscribe(on_button, NULL), TAG, "BOOT 键");
    ESP_RETURN_ON_ERROR(net_info_add(info_hid), TAG, "info");
    ui_monitor_source(monitor_fill);   // 监视页左边的数据
    return ESP_OK;
}
