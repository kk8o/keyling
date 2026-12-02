// stick_apps 内部共用（不对外）
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "esp_http_server.h"
#include "cJSON.h"

#define APPS_PATH_MAX   96                  // 接口里 path 的上限（相对存储区根）
#define APPS_FULL_MAX   (APPS_PATH_MAX + 16) // 加上 BOARD_FS_ROOT 与临时后缀
#define APPS_FILE_MAX   (2 * 1024 * 1024)   // PUT /v1/fs 上限
#define APPS_JSON_MAX   (16 * 1024)         // /v1/apps/* 请求体上限
#define APPS_EVAL_MAX   (64 * 1024)         // /v1/eval 请求体上限

// ---- 文件工具（apps_fs.c）----
// 接口 path 合法性：以 / 开头，≤ 96 字节，没有 ..、//、反斜杠、控制字符、"." 段
bool apps_path_valid(const char *path);
// "/apps/x" → "/fs/apps/x"；末尾的 / 去掉（根除外）
void apps_path_full(const char *path, char *out, size_t len);
// 逐级建目录（full 是含 /fs 的完整路径，最后一段也建）
esp_err_t apps_mkdirs(const char *full);
// 删文件或整个目录（深度上限 8）
esp_err_t apps_rmrf(const char *full);
// 目录里所有文件的字节数（递归）
size_t apps_dir_size(const char *full);
bool apps_is_dir(const char *full);
bool apps_exists(const char *full);
// 查询串里取参数并做 URL 解码；没有返回 false
bool apps_query(httpd_req_t *req, const char *key, char *out, size_t len);
void apps_fs_routes(void);
void apps_monitor_routes(void);   // GET / POST /v1/monitor
void apps_preview_routes(void);   // GET / PUT / DELETE /v1/ui/preview（整屏样张预览）
void apps_fs_usage(size_t *total, size_t *used);   // 带缓存（写删时作废，另有 10 秒有效期）
void apps_fs_dirty(void);                           // 存储区内容变了：下次重算用量、重读网页清单

// ---- 网页工具（apps_www.c）：/fs/www 静态托管 ----
void apps_www_start(void);          // 经 net_static_set 接管没有路由的 GET
void apps_www_dirty(void);          // 下次用到时重读 /fs/www/manifest.json
void apps_www_info(cJSON *root);    // /v1/info 的 "www"：{"version","api"} 或 null

// ---- 应用（stick_apps.c）----
// 自启动应用编号；没有返回 false
bool apps_auto_get(char *out, size_t len);
// 设或清（id NULL）自启动，同时清连续失败计数
esp_err_t apps_auto_set(const char *id);
int apps_fonts_loaded(int *sizes, int max);
bool apps_time_synced(void);
bool apps_mounted(void);

// ---- 接口（apps_api.c / apps_ui.c）----
void apps_api_routes(void);
void apps_ui_routes(void);

// ---- 时区（apps_time.c）----
// 从 NVS 读时区并生效（没设过用 CST-8）；sntp_begin 里调用
void apps_tz_load(void);
void apps_time_routes(void);
void apps_display_routes(void);   // GET / POST /v1/display（屏幕设置）
