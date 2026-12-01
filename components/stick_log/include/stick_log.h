// 日志环形缓冲与崩溃转储。见 docs/interfaces.md 第 4 节 /v1/logs、/v1/crash。
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

// 尽早调用（app_main 第一件事）：挂 esp_log_set_vprintf，日志行进 PSRAM 环形缓冲，
// 同时照常输出到控制台。ring_bytes 0 = 默认 64 KB。去掉颜色码与行尾换行后存。
esp_err_t log_init(size_t ring_bytes);

// net_start 之后调用：注册 /v1/logs、/v1/crash（GET / DELETE），加 /v1/info 的 crash 段。
esp_err_t log_start_http(void);

// 当前最新行号（下一行将得到的 seq）
uint32_t log_next_seq(void);

// 开机标识（8 位十六进制，同 /v1/logs 的 boot）
const char *log_boot_id(void);

// 给黑匣子这类读者：从 since 起，把整行按 "text\n" 依次拷进 buf（放不下的行留到下次），返回字节数。
// *next = 下次的 since；*dropped = since 之后已被日志环覆盖、拿不到的行数。持日志锁只花在拷贝上。
size_t log_copy(uint32_t since, char *buf, size_t cap, uint32_t *next, uint32_t *dropped);

// 每提交一行调用一次（在打日志的任务里、持日志锁时）：只许做极快、不阻塞、不打日志的事，如 xTaskNotifyGive。
typedef void (*log_line_fn)(const char *text, size_t len);
void log_set_on_line(log_line_fn fn);

#ifdef __cplusplus
}
#endif
