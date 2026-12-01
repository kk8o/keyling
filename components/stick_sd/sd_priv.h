// stick_sd 内部
#pragma once
#include "esp_err.h"
#include "cJSON.h"

void sd_http_routes(void);      // /v1/sd、/v1/sd/list（sd_http.c）
esp_err_t bb_start(void);       // 日志黑匣子写卡任务（sd_blackbox.c）
void bb_info(cJSON *root);      // /v1/info 的 blackbox 段
esp_err_t play_start(void);     // 卡上时间线播放任务与 /v1/hid/play_file*（sd_play.c）
void play_info(cJSON *root);    // /v1/info 的 hid 段加 play
void play_drop_file(void);      // 持卡锁调用：关掉播放任务开着的文件（卸载前，stick_sd.c 调）
