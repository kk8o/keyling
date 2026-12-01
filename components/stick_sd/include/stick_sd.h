// TF 卡（SDMMC 4 线，引脚见 stick_board.h）。FAT 挂在 BOARD_SD_ROOT，长文件名 UTF-8。
// 卡只是扩展：没卡时其它功能照常；绝不自动格式化。接口见 docs/interfaces.md 第 9 节「TF 卡」。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define SD_CHUNK_MAX   (1024 * 1024)   // /v1/sd 每个请求的数据上限
#define SD_PATH_MAX    160             // /v1/sd 的 path 上限（字节，相对卡根）

typedef enum {
    SD_OK = 0,          // 已挂载
    SD_NO_CARD,         // 没检测到卡
    SD_NOT_FAT,         // 卡在，但没有可挂载的 FAT
    SD_IO_ERROR,        // 读写出错，已卸载，待重挂
    SD_RETRY_LATER,     // 刚试过挂载，不到 2 秒不重试
    SD_BUSY,            // sd_acquire_wait 等锁超时（卡被别的请求占着）
} sd_state_t;

esp_err_t sd_start(void);   // 注册 /v1/info 的 sd 段；起开机探测任务（挂载并记日志）

// 拿锁并确保已挂载（没挂上就试一次，受 2 秒间隔限制）。返回 SD_OK 时持锁，用完 sd_release()；
// 其它返回值时不持锁。可重入。
sd_state_t sd_acquire(void);
sd_state_t sd_acquire_wait(uint32_t ms);   // 同上，等锁最多 ms 毫秒，等不到返回 SD_BUSY（Lua 用，受回调时限）
void sd_release(void);

// 卡上路径（相对卡根，以 / 开头）合不合规矩：≤ SD_PATH_MAX，不许 .. // 、"." 段、控制字符与 \:*?"<>|
bool sd_path_ok(const char *path);

// ---- 卡上的时间线播放（docs/interfaces.md 第 9 节「卡上的时间线与应用素材」） ----
#define SD_PLAY_FILE_MAX (16u * 1024 * 1024)

typedef struct {
    int status;            // HTTP 状态码
    const char *code;      // no_card not_found is_dir bad_action busy hid_locked not_mounted bad_args io_error
    char message[96];
} sd_err_t;

typedef struct {
    const char *state;     // idle checking playing done stopped
    char path[SD_PATH_MAX + 1];   // 空 = 没播过
    bool app;              // 应用来源
    char tag[33];
    uint32_t records, sent, done, duration_ms, elapsed_ms;
    const char *why;       // NULL 或 stop flushed locked not_mounted sd_read file_changed bad_action
    char message[96];      // why 的细节（bad_action 时「第 N 条记录：原因」）
} sd_play_info_t;

// 开播。先做便宜的检查（忙、闸门、卡、文件在不在、长度），不过返回 false 并填 err；
// 过了交给播放任务整文件校验（checking），再等最多 wait_ms 毫秒校验结果：等到了按结果返回（不合法返回 false），
// 没等到返回 true、*records = 0（结果看 sd_play_get）。app = 应用来源（否则网络来源）；tag 可 NULL。
bool sd_play_start(const char *path, bool app, const char *tag, uint32_t wait_ms, uint32_t *records,
                   uint32_t *duration_ms, sd_err_t *err);
// 停播：只停 app 来源的（app_only）或不管来源；没在播什么也不做
void sd_play_stop(bool app_only);
void sd_play_get(sd_play_info_t *o);

void sd_io_failed(void);    // 持锁时调用：读写出 I/O 错，卸载，下次 sd_acquire 重挂
bool sd_usage(uint64_t *total, uint64_t *used);   // 持锁时调用：FAT 统计（字节）
const char *sd_state_text(sd_state_t s);          // 给 message 用的中文原因

#ifdef __cplusplus
}
#endif
