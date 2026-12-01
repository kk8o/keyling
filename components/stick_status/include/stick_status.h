// 状态总线：组件只报状态，屏幕、灯珠、/v1/status 三个视图各自订阅。
// 状态表见 status_map.def；协议见 docs/interfaces.md 第 5 节。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
#define STATUS(id, kind, view, prio, led, icon, text, text_en) STATUS_##id,
#include "status_map.def"
#undef STATUS
    STATUS__COUNT
} status_id_t;

typedef enum { STATUS_KIND_STATE, STATUS_KIND_EVENT } status_kind_t;
typedef enum { STATUS_VIEW_NONE, STATUS_VIEW_BAR, STATUS_VIEW_TOAST, STATUS_VIEW_PAGE } status_view_t;
typedef enum { STATUS_OP_SET, STATUS_OP_CLEAR, STATUS_OP_EVENT } status_op_t;

#define STATUS_DETAIL_MAX 64

typedef struct {
    const char   *name;   // "WIFI_UP"
    status_kind_t kind;
    status_view_t view;
    uint8_t       prio;
    const char   *text;   // 屏幕标题（中文；对外 JSON 也用它）
    const char   *text_en;   // 英文界面的标题（只是数据，stick_ui 按界面语言选）
} status_info_t;

typedef struct {
    status_id_t id;
    status_op_t op;
    int32_t     value;                     // 进度 % / 倒计时秒；不用 -1
    char        detail[STATUS_DETAIL_MAX];
    uint32_t    t_ms;                      // 开机以来毫秒
} status_msg_t;

typedef void (*status_listener_t)(const status_msg_t *msg, void *ctx);

// 最先初始化（其它组件之前）。重复调用无害。
esp_err_t status_init(void);

// 持续状态：置位或更新（value、detail 都没变时不通知）。detail 可 NULL。
void status_set(status_id_t id, int32_t value, const char *detail);
void status_clear(status_id_t id);
// 一次性事件
void status_event(status_id_t id, int32_t value, const char *detail);

// 当前是否置位；value / detail 可 NULL
bool status_get(status_id_t id, int32_t *value, char *detail, size_t detail_len);
const status_info_t *status_info(status_id_t id);

// 订阅：最多 4 个。回调在状态任务里串行调用，不要阻塞超过几十毫秒。
// 订阅时会先把当前所有置位的状态补发一遍（op = SET）。
esp_err_t status_subscribe(status_listener_t fn, void *ctx);

// /v1/status 的 JSON：{"ok":true,"active":[{"id","value","detail","since_ms"}],"recent":[{"id","value","detail","t_ms"}]}
// 返回写入长度（不含 \0）；buf 不够时截断并返回 0。
size_t status_json(char *buf, size_t len);

#ifdef __cplusplus
}
#endif
