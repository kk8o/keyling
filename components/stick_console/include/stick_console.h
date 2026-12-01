// USB 串口 / JTAG 行命令控制台。命令与回复格式见 docs/interfaces.md 第 6 节。
#pragma once
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

// 命令处理：argv[0] 是命令名。自己打印回复（以 "OK" 或 "ERR " 开头的一行），返回 0。
typedef int (*console_cmd_fn)(int argc, char **argv);

// 注册命令，console_start 前后都可以。最多 16 条。
esp_err_t console_register(const char *name, const char *help, console_cmd_fn fn);

// 起控制台任务。内置 info、key、boot、reboot、wifi-forget、help。
// 需要 stick_net、stick_ota 已初始化（info / key / boot 要用）。
esp_err_t console_start(void);

#ifdef __cplusplus
}
#endif
