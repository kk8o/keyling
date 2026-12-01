// BOOT 键（GPIO0，按下为低）。去抖 20 ms。手势见 docs/interfaces.md 第 2 节「BOOT 键」。
#pragma once
#include <stdbool.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    BUTTON_DOWN,    // 按下（去抖后立即）
    BUTTON_UP,      // 松开
    BUTTON_CLICK,   // 单击：短按松开，且 BUTTON_DOUBLE_MS 内没有第二下（所以晚这么久才发）
    BUTTON_DOUBLE,  // 双击：两次短按，第二下在第一下松开后 BUTTON_DOUBLE_MS 内按下并短按松开
    BUTTON_LONG,    // 长按：按住满 BUTTON_LONG_MS（不等松开，只发一次；之后松开不再发单击）
    BUTTON_HOLD,    // 按住满 BUTTON_HOLD_MS（系统用：进配网）
} button_event_t;

#define BUTTON_DOUBLE_MS 300
#define BUTTON_LONG_MS   800
#define BUTTON_HOLD_MS   5000

typedef void (*button_cb_t)(button_event_t ev, void *ctx);

esp_err_t button_init(void);  // 起按键任务（core 0）
bool button_is_down(void);
// 最多 4 个；回调在按键任务里调用，不要阻塞。
esp_err_t button_subscribe(button_cb_t cb, void *ctx);

// 系统过滤：只有一个（stick_core 定系统手势），在全部订阅者之前、同一按键任务里调用；
// 返回 true 吞掉这个事件，订阅者（应用、主机事件环）都收不到。只吞手势事件，DOWN 一律放行（急停靠它）。
typedef bool (*button_filter_t)(button_event_t ev, void *ctx);
esp_err_t button_set_filter(button_filter_t fn, void *ctx);

// 急停标记：stick_hid 判定这一按是急停时在 BUTTON_DOWN 里调用。
// button_press_stop 在之后的手势事件里读：这一手势（双击算两按）里有急停的一按；新手势开始时清零。
void button_mark_stop(void);
bool button_press_stop(void);

#ifdef __cplusplus
}
#endif
