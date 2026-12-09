// USB HID：键盘 + 鼠标 + 多媒体键复合设备（TinyUSB），闸门、限速、急停、动作队列。
// 只在内核里用；规则见 docs/interfaces.md 第 8 节。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "cJSON.h"

#ifdef __cplusplus
extern "C" {
#endif

// ---- USB 模式（NVS hid 命名空间 usb：hid 默认 / serial / xinput） ----
// xinput：整个设备只当一个 XInput 手柄（与 Xbox 360 有线手柄兼容），没有键盘鼠标；hid 模式没有手柄。
typedef enum { HID_USB_HID, HID_USB_SERIAL, HID_USB_XINPUT } hid_usb_mode_t;
hid_usb_mode_t hid_usb_mode(void);                 // 读 NVS（nvs_flash_init 之后）
esp_err_t hid_usb_mode_set(hid_usb_mode_t mode);   // 只写 NVS，下次启动生效
const char *hid_usb_mode_name(hid_usb_mode_t mode);   // "hid" / "serial" / "xinput"
hid_usb_mode_t hid_usb_mode_now(void);             // 这次开机实际用的模式（hid_init 之后）

// usb 模式为 hid / xinput 时装 TinyUSB（USB 串口 / JTAG 随之消失）并起输出任务；serial 模式只起任务、不装 USB。
// 注册 /v1/hid* 与 /v1/usb 路由、订阅 BOOT 键（急停）、往 /v1/info 加 hid 段。在 net_start 之后调用。
esp_err_t hid_init(void);
bool hid_mounted(void);                            // 电脑已枚举且未挂起

// ---- 动作 ----
typedef enum {
    HID_A_TAP,        // 按下再松开 code（带 mods）
    HID_A_DOWN,       // 按住 code（带 mods）
    HID_A_UP,         // 松开 code；code 0 = 全部松开
    HID_A_TEXT,       // 打字：text，ASCII 可打印字符与 \n \t，美式布局
    HID_A_MOVE,       // 鼠标相对位移 dx dy（自动拆成 ±127 一帧）
    HID_A_BTN_DOWN,   // 鼠标键按住：code = HID_BTN_*
    HID_A_BTN_UP,
    HID_A_CLICK,      // 鼠标键单击
    HID_A_WHEEL,      // 滚轮：dy 竖向、dx 横向（向上 / 向右为正）
    HID_A_MEDIA,      // 多媒体键单击：code = Consumer 用途码
    HID_A_WAIT,       // 停 ms 毫秒（≤ 5000）
    // 内部：只由时间线记录映射，hid_submit 不收
    HID_A_RELEASE_ALL,  // 松开所有键、鼠标键与多媒体键（键盘、鼠标、Consumer 各一帧）
    HID_A_CONSUMER,     // 按住 Consumer 用途码 code（0 = 松开），直到下一条
    HID_A_ABS_X,        // 记下绝对坐标 X = code（不发帧，等下一条 MOVETO）
    HID_A_MOVETO,       // 绝对指针移到（上一条 ABS_X，Y = code），发一帧
    HID_A_PAD_DOWN,     // 手柄键按住：code = 键位 0–15（HID_PAD_*）
    HID_A_PAD_UP,       // 手柄键松开：code = 键位
    HID_A_PAD_TRIGGER,  // 扳机：code 0 左 / 1 右，ms = 0–255
    HID_A_PAD_STICK_X,  // 记下摇杆 code（0 左 / 1 右）的 X = dx（不发帧，等下一条 PAD_STICK）
    HID_A_PAD_STICK,    // 摇杆 code 的 Y = dy（X 取上一条同摇杆的 PAD_STICK_X，没有就不变），发一帧
    HID_A_PAD_PROBE,    // 轮询探针（只由 hid_pad_probe 入队）：ms 毫秒内电脑每取走一份报告就换一个左摇杆 X，结束回中
    HID_A_PAD_SEG,      // 手柄片段：code 通道，mods 曲线 + 16 × 标志，ms 后面跟几条 PAD_DATA（输出任务一并取出）
    HID_A_PAD_DATA,     // 片段的数据：code 16 位参数，mods 8 位参数
} hid_action_type_t;

// 手柄键位（XInput 按键字的位，docs/interfaces.md 第 8 节「XInput 模式」）；11 不用
#define HID_PAD_DPAD_UP    0
#define HID_PAD_DPAD_DOWN  1
#define HID_PAD_DPAD_LEFT  2
#define HID_PAD_DPAD_RIGHT 3
#define HID_PAD_START      4
#define HID_PAD_BACK       5
#define HID_PAD_LS         6
#define HID_PAD_RS         7
#define HID_PAD_LB         8
#define HID_PAD_RB         9
#define HID_PAD_GUIDE      10
#define HID_PAD_A          12
#define HID_PAD_B          13
#define HID_PAD_X          14
#define HID_PAD_Y          15
const char *hid_pad_button_name(int bit);   // "a" "dpad_up" …；不用的位返回 NULL

#define HID_BTN_LEFT   0x01
#define HID_BTN_RIGHT  0x02
#define HID_BTN_MIDDLE 0x04
#define HID_BTN_BACK   0x08
#define HID_BTN_FWD    0x10

typedef struct {
    hid_action_type_t type;
    uint8_t mods;        // 键盘修饰位：bit0 lctrl 1 lshift 2 lalt 3 lgui 4 rctrl 5 rshift 6 ralt 7 rgui
    uint16_t code;       // 键盘用途码 / 鼠标键位 / Consumer 用途码
    int16_t dx, dy;
    uint16_t ms;
    const char *text;    // HID_A_TEXT；hid_submit 会复制
} hid_action_t;

// 名字 → 码（不分大小写），认不出返回 -1。名字表见 docs/interfaces.md 第 8 节。
int hid_key_code(const char *name);    // "A" "F13" "ENTER" "UP" …
int hid_mod_bit(const char *name);     // "ctrl" "shift" "alt" "gui" "rctrl" …，返回位掩码
int hid_media_code(const char *name);  // "volume_up" "mute" "play_pause" …
int hid_button_bit(const char *name);  // "left" "right" "middle" "back" "forward"

// ---- 闸门 ----
typedef enum { HID_SRC_NET, HID_SRC_APP } hid_src_t;
// 网络来源租约：开始或续期 1–600 秒（剩余改为新值）；HID_ARMED 状态。
// 到期：清掉队列里的网络项、松开全部、上锁，stopped 记 lease，发 HID_STOPPED（detail lease）；应用来源不受影响
esp_err_t hid_arm(uint32_t seconds);
void hid_disarm(void);                 // 只上锁（不清队列、不发事件）
bool hid_armed(void);
// 应用来源总开关：应用管理器启动有 hid 权限的应用时开，停应用（停止、出错、被替换）时关；
// 关时清掉队列里的应用项并松开全部
void hid_app_allow(bool allow);
// 急停：清队列、松开全部键、解除解锁、关应用来源；发 HID_STOPPED。why 写进日志与事件 detail。
// 应用来源原来开着的话记为「暂停」：之后实体按 BOOT（不是急停的那一按）由 hid_app_resume 重新打开
void hid_stop(const char *why);
// 正常收尾上锁（POST /v1/hid/lock）：同租约到期，清掉网络来源的项、松开全部、上锁；但不算急停：
// 不记 stopped、不发 HID_STOPPED，不碰应用来源。没解锁时照样松开网络项（幂等）
void hid_lock(void);
// 应用来源是不是被急停暂停着（等实体按 BOOT 恢复）
bool hid_app_paused(void);
// 急停暂停的应用来源重新打开（只该在实体按键的手势里调）；没暂停返回 false
bool hid_app_resume(void);
// 最近一次按下 BOOT 是不是急停（按下时网络来源已解锁或在输出）
bool hid_press_was_stop(void);

// 批次标签：1–HID_TAG_MAX 字节，只许 [A-Za-z0-9_.:-]；只用于对照，不参与执行
#define HID_TAG_MAX 32
bool hid_tag_valid(const char *tag);

// 入队。拒绝：未解锁 / 应用来源未开 ESP_ERR_INVALID_STATE；没枚举 ESP_ERR_NOT_FINISHED；
// 队列满 ESP_ERR_NO_MEM；动作非法 ESP_ERR_INVALID_ARG；USB 模式 xinput 下有 wait 以外的动作 ESP_ERR_NOT_SUPPORTED。
// *seq 是这批的编号（可传 NULL）。
// 等执行完：查 hid_state_json 的 done_seq（seq ≤ done_seq 的批次都已发完或已丢弃）。
esp_err_t hid_submit(const hid_action_t *actions, size_t n, hid_src_t src, uint32_t *seq);
// 同上，带批次标签（NULL = 无；不合法 ESP_ERR_INVALID_ARG）
esp_err_t hid_submit_tag(const hid_action_t *actions, size_t n, hid_src_t src, const char *tag, uint32_t *seq);

// ---- 时间线（docs/interfaces.md 第 8 节「时间线」） ----
#define HID_TL_REC_SIZE  6       // u16 dt、u8 op、u8 a、i8 b、i8 c，小端
#define HID_TL_MAX       4096    // 一批最多几条（= 队列容量）
#define HID_TL_DT_MAX    5000
typedef enum {
    HID_TL_NOP = 0,       // 只占时间
    HID_TL_KEY_DOWN = 1,  // a 用途码，b 修饰位
    HID_TL_KEY_UP = 2,    // a 用途码，0 = 全部
    HID_TL_MOVE = 3,      // b dx，c dy
    HID_TL_BTN_DOWN = 4,  // a 键位
    HID_TL_BTN_UP = 5,
    HID_TL_WHEEL = 6,     // b 竖向，c 横向
    HID_TL_RELEASE_ALL = 7,  // 松开全部：键盘、鼠标、Consumer 各一帧（帧间守下限）
    HID_TL_CONSUMER = 8,  // a 低 8 位、b（按 u8 读）高 8 位，Consumer 用途码 0–0x3FF；0 = 松开
    HID_TL_ABS_X = 9,     // a 低 8 位、b（按 u8 读）高 8 位，绝对 X 0–0x7FFF；不发帧
    HID_TL_MOVETO = 10,   // 同上编码的绝对 Y；与上一条 ABS_X 一起发一帧绝对指针
    // 手柄（只在 USB 模式 xinput）
    HID_TL_PAD_DOWN = 11,     // a 键位 0–15（11 不用）
    HID_TL_PAD_UP = 12,       // a 键位
    HID_TL_PAD_TRIGGER = 13,  // a 0 左 / 1 右，b（按 u8 读）0–255
    HID_TL_PAD_STICK_X = 14,  // a 0 左 / 1 右，b（按 u8 读）低 8 位、c 高 8 位，X −32768–32767（向右为正）；不发帧
    HID_TL_PAD_STICK = 15,    // 同上编码的 Y（向上为正）；X 取上一条同摇杆的 PAD_STICK_X
    // 手柄片段（docs/pad-actions.md 第 8.2 节）：一条 PAD_SEG 后面紧跟 c 条 PAD_DATA，在 PAD_SEG 的理想时刻生效
    HID_TL_PAD_SEG = 16,      // a 通道（0–15 按钮位、16 lt、17 rt、18 left、19 right），b 曲线（0 hold 1 ramp 2 osc）+ 16 × 标志，c 数据条数
    HID_TL_PAD_DATA = 17,     // a 低 8 位、b（按 u8 读）高 8 位：16 位参数；c（按 u8 读）8 位参数；dt 必须为 0
} hid_tl_op_t;
#define HID_TL_OP_MAX HID_TL_PAD_DATA
// xinput 模式里手柄记录都只改引擎的状态、不各自发帧：报告由引擎在电脑每次来取时按当前时刻求值后交出

// 校验一条记录：合法返回 NULL，否则返回原因（静态字符串，中文，不含序号）。只查写法，不看 USB 模式
const char *hid_timeline_check(const uint8_t rec[HID_TL_REC_SIZE]);
// 整批校验（含 PAD_SEG + PAD_DATA 的成组关系与参数范围）：合法返回 NULL，否则返回原因、*bad = 出问题那条的下标
const char *hid_timeline_scan(const uint8_t *rec, size_t n, size_t *bad);
// 这条记录在 mode 下能不能执行：NOP、RELEASE_ALL 都能；手柄记录只在 xinput，其余只在 hid / serial
bool hid_timeline_op_fits(uint8_t op, hid_usb_mode_t mode);
// 整批入队（n 条，rec 指向 n * HID_TL_REC_SIZE 字节）。先全部校验：有不合法的返回 ESP_ERR_INVALID_ARG，
// 有和当前 USB 模式不符的返回 ESP_ERR_NOT_SUPPORTED，*bad = 第一条出问题的下标（从 0 起，可传 NULL），
// 整批不入队。其余返回值同 hid_submit。
esp_err_t hid_submit_timeline(const uint8_t *rec, size_t n, hid_src_t src, uint32_t *seq, size_t *bad);
esp_err_t hid_submit_timeline_tag(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, uint32_t *seq,
                                  size_t *bad);
// 替换（POST /v1/hid/timeline?replace=）：入队前原子地扔掉 src 排着还没执行的项（不松开），这一批从现在开始。
// HID_TLF_REPLACE：并把 src 正在变化的手柄片段停在当前值；HID_TLF_KEEP：正在变化的片段接着跑
#define HID_TLF_REPLACE 1
#define HID_TLF_KEEP    2
esp_err_t hid_submit_timeline_ex(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, unsigned flags,
                                 uint32_t *seq, size_t *bad);
// 同 hid_submit_timeline_tag，这批的项执行完另记进 hid_exec_mark_count（卡上播放用：同来源别处发的不算进它的 done）
esp_err_t hid_submit_timeline_mark(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, uint32_t *seq,
                                   size_t *bad);
// 手柄轮询探针（POST /v1/hid/pad_probe，只在 USB 模式 xinput）：网络来源入队一项，执行时 ms 毫秒（100–10000）内
// 电脑每取走一份报告就换一个左摇杆 X 值（每份都不同），主机用 XInput 回读就能量出 USB 轮询率；结束手柄回中。
// 结果（发了几份、用了多久）在 hid_state_json 的 pad.probe。拒绝：参数 ESP_ERR_INVALID_ARG；不是 xinput ESP_ERR_NOT_SUPPORTED；
// 其余同 hid_submit
esp_err_t hid_pad_probe(uint16_t ms, uint32_t *seq);
// 队列里还有没发完的项，或正在输出，或有手柄片段在变化（ramp / osc）
bool hid_busy(void);
// 清掉 src 排着还没执行的项、把它正在变化的手柄片段停在当前值；不松开、不上锁、不算急停。返回清掉几项
uint32_t hid_clear(hid_src_t src);
// 清掉 src 来源队列里的项、中止它正在执行的项、松开全部；不上锁、不关应用来源、不算急停
void hid_cancel(hid_src_t src);
// src 来源被清过几次（急停、租约到期、应用来源关闭、hid_cancel 都算）：变了就说明之前入队的被丢了
uint32_t hid_flush_count(hid_src_t src);
// src 来源开机以来实际执行完的项数（text 按字符计，wait 也算一项；被清队列中止或执行失败的不算）。
// 只增不减；要算某一段执行了几项，开始时取一次作基数再相减（同来源别处入队的也会算进去）
uint32_t hid_exec_count(hid_src_t src);
// 带 mark 的项（hid_submit_timeline_mark 交的）开机以来实际执行完的项数；只增不减，用法同 hid_exec_count
uint32_t hid_exec_mark_count(void);
bool hid_src_open(hid_src_t src); // 网络来源已解锁 / 应用来源开着
size_t hid_queue_free(void);      // 队列还能放几项
uint32_t hid_done_seq(void);      // 同 hid_state_json 的 done_seq

// /v1/hid 的状态（含 held、batch；hid.ready 也读 app_allowed）。
// executed（= 旧名 sent）开机以来实际执行完的项数，dropped 丢弃的项数（清队列丢的 + 执行失败的），
// last_drop 最近一次丢了项的清队列 {why, seq_from, seq_to, items} 或 null；
// why：lease 租约到期 / idle 按着键空等太久 / disarm 主机急停 / stop BOOT 急停 / lock 收尾上锁 /
// cancel 取消（卡上停播等）/ app_off 应用来源关闭 / usb 断开或挂起 / reboot 重启前
void hid_state_json(cJSON *o);

#ifdef __cplusplus
}
#endif
