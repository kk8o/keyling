// 存储区与应用管理：挂载 littlefs、文件接口、应用清单与自启动、/v1/apps* /v1/fs* /v1/eval /v1/ui、完整字库、校时。
// 只在内核里用；规则见 docs/interfaces.md 第 9 节。
#pragma once
#include <stdbool.h>
#include "esp_err.h"
#include "cJSON.h"

#ifdef __cplusplus
extern "C" {
#endif

// 挂载 BOARD_FS_PARTITION 到 BOARD_FS_ROOT（挂不上就格式化，发 FAULT 之外的日志警告），
// 建 apps/ fonts/ data/ 目录，注册 LVGL 文件系统盘符 'S'（S:/x → BOARD_FS_ROOT/x），载入完整字库并 ui_font_register，
// 起 SNTP（ntp.aliyun.com、pool.ntp.org；时区读 NVS，没设过 CST-8）。ui_init 之后、lua_rt_init 之前调用。
esp_err_t apps_init(void);

// 注册 /v1/apps* /v1/fs* /v1/eval /v1/ui 路由、接管 /fs/www 静态网页、往 /v1/info 加 apps 与 www 段、按 NVS 记录启动自启动应用。
// net_start、lua_rt_init 之后调用。
esp_err_t apps_start(void);

// 读清单（BOARD_FS_ROOT/apps/<id>/manifest.json）。*out 由调用方 cJSON_Delete。
// 不存在 ESP_ERR_NOT_FOUND；格式或 id 不对 ESP_ERR_INVALID_ARG。（stick_lua 自己读清单，不依赖本组件，免得循环依赖）
esp_err_t apps_manifest(const char *id, cJSON **out);

// 应用编号是否合法：[a-z0-9_-]{1,24}，且不以 _ 开头（_ 开头留给主机临时用，如 _try）——临时应用 allow_tmp 为 true 时放行
bool apps_id_valid(const char *id, bool allow_tmp);

#ifdef __cplusplus
}
#endif
