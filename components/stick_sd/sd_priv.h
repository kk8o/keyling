// stick_sd 内部
#pragma once
#include <errno.h>
#include <stdbool.h>
#include "esp_err.h"
#include "cJSON.h"

// 卡真的读写出错（FatFs 的 FR_DISK_ERR / FR_INT_ERR → EIO，卡不应答 → ENODEV / ETIMEDOUT / ENXIO）。
// 只有这些才 sd_io_failed() 卸载待重挂；找不到、只读、内存不够、打开的文件太多都不算。
static inline bool sd_is_io_errno(int e)
{
    return e == EIO || e == ENODEV || e == ETIMEDOUT || e == ENXIO;
}

void sd_http_routes(void);      // /v1/sd、/v1/sd/list（sd_http.c）
esp_err_t bb_start(void);       // 日志黑匣子写卡任务（sd_blackbox.c）
void bb_info(cJSON *root);      // /v1/info 的 blackbox 段
esp_err_t play_start(void);     // 卡上时间线播放任务与 /v1/hid/play_file*（sd_play.c）
void play_info(cJSON *root);    // /v1/info 的 hid 段加 play
void play_drop_file(void);      // 持卡锁调用：关掉播放任务开着的文件（卸载前，stick_sd.c 调）
