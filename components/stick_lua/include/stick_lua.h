// Lua 5.4 应用运行时：单任务（core 1）、沙盒、超时、内存上限、绑定（docs/lua.md）。
// 同一时间只跑一个应用；应用文件在 BOARD_FS_ROOT/apps/<id>/。规则见 docs/interfaces.md 第 9 节。
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "cJSON.h"

#ifdef __cplusplus
extern "C" {
#endif

// 起 Lua 任务。存储区已挂载、ui_init 之后调用。
esp_err_t lua_rt_init(void);

// 启动应用：停掉当前应用 → 自己读 BOARD_FS_ROOT/apps/<id>/manifest.json（规则同 docs/interfaces.md 第 9 节）→ 新建 Lua 状态 → 跑 main 文件顶层。
// id 允许 _ 开头（主机临时应用 _try）。
// 顶层出错时应用进入 error 态（不自动重启），发 APP_ERROR。成功或失败都会 ui_home_show(false)；
// 返回 ESP_ERR_NOT_FOUND（没有这个应用）/ ESP_ERR_INVALID_ARG（清单不对）/ ESP_FAIL（顶层出错）/ ESP_OK。
// 会等启动完成（顶层跑完或超时）再返回。
esp_err_t lua_app_start(const char *id);

// 停当前应用：调 app.on_stop（限时 200 ms）→ 释放状态 → 清应用区 → hid_app_allow(false) → ui_home_show(true)。
// Lua 任务卡在不受时限管的 C 代码里、8 秒等不到时返回 ESP_ERR_TIMEOUT（start、eval 同理）
esp_err_t lua_app_stop(void);

// 当前应用编号；没有返回 NULL（返回的指针到下次 start / stop 前有效）
const char *lua_app_running(void);

// {"running":"clock"|null,"state":"running|error|stopped","error":"..","mem":n,"mem_max":n,"started_ms":n}
void lua_app_state_json(cJSON *o);

// 在当前应用的状态里跑一段代码（没有应用就用一个临时状态，跑完即弃）。
// 结果 *out = {"ok":true,"result":<值转 JSON>,"prints":["..",..]} 或 {"ok":false,"error":"lua_error|timeout|no_mem","message":"..","prints":[..]}
// *out 由调用方 cJSON_Delete。timeout_ms 0 = 2000，上限 10000。
esp_err_t lua_eval(const char *code, uint32_t timeout_ms, cJSON **out);

// 把主机发来的消息交给当前应用的 app.on_message(data)；data 是 JSON 文本。入队即返回 ESP_OK。
// 送不到时不入队：没有应用 ESP_ERR_INVALID_STATE；应用处于 error 态 ESP_FAIL（报错原文看 lua_app_state_json 的 error）；
// 应用没注册 app.on_message ESP_ERR_NOT_SUPPORTED；队列满 ESP_ERR_TIMEOUT
esp_err_t lua_app_message(const char *json);

// app.emit(data) 的事件环（最近 64 条）：{"next":n,"events":[{"seq":n,"ms":n,"app":"..","data":<JSON>}]}
// since 规则同 /v1/logs；max 0 = 64
void lua_events_json(uint32_t since, uint32_t max, cJSON *o);

#ifdef __cplusplus
}
#endif
