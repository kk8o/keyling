// TF 卡：挂载状态、互斥、热插拔重挂、/v1/info 的 sd 段、开机探测。HTTP 接口在 sd_http.c。
#include <dirent.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include "driver/sdmmc_host.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "sd_protocol_defs.h"
#include "sdmmc_cmd.h"
#include "stick_board.h"
#include "stick_net.h"
#include "stick_sd.h"
#include "sd_priv.h"

static const char *TAG = "sd";

#define RETRY_US   (2 * 1000 * 1000)   // 挂载失败后至少隔 2 秒再试

static SemaphoreHandle_t s_lock;
static sdmmc_card_t *s_card;
static volatile bool s_mounted;
static volatile sd_state_t s_state = SD_RETRY_LATER;  // 最近一次的真实结果；初值只为让第一次失败也记日志
static int64_t s_last_try;                          // 上次挂载尝试的时刻，0 = 立即可试

static esp_err_t mount_at(int khz)
{
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    host.max_freq_khz = khz;
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.width = 4;
    slot.clk = BOARD_SD_CLK;
    slot.cmd = BOARD_SD_CMD;
    slot.d0 = BOARD_SD_D0;
    slot.d1 = BOARD_SD_D1;
    slot.d2 = BOARD_SD_D2;
    slot.d3 = BOARD_SD_D3;
    slot.flags |= SDMMC_SLOT_FLAG_INTERNAL_PULLUP;
    esp_vfs_fat_sdmmc_mount_config_t cfg = {
        .format_if_mount_failed = false,  // 卡上的东西是站长的，绝不自动格式化
        .max_files = 4,
    };
    return esp_vfs_fat_sdmmc_mount(BOARD_SD_ROOT, &host, &slot, &cfg, &s_card);
}

// 持锁调用
static void try_mount(void)
{
    s_last_try = esp_timer_get_time();
    esp_err_t err = mount_at(SDMMC_FREQ_HIGHSPEED);
    if (err != ESP_OK && err != ESP_FAIL) err = mount_at(SDMMC_FREQ_DEFAULT);  // 40 MHz 不行降 20 MHz
    if (err == ESP_OK) {
        s_mounted = true;
        s_state = SD_OK;
        ESP_LOGI(TAG, "已挂载 %s（%d kHz）", BOARD_SD_ROOT, s_card->real_freq_khz);
    } else {
        sd_state_t st = err == ESP_FAIL ? SD_NOT_FAT : SD_NO_CARD;
        if (st != s_state) ESP_LOGW(TAG, "%s（%s）", sd_state_text(st), esp_err_to_name(err));  // 只在变化时记
        s_state = st;
    }
}

// 没卡时每 2 秒试挂一次，IDF 每次各刷几行 E 日志；静音，由上面按状态变化记一行
static void quiet_idf_logs(void)
{
    static const char *const tags[] = {"vfs_fat_sdmmc", "sdmmc_common", "sdmmc_sd", "sdmmc_init",
                                       "sdmmc_cmd", "sdmmc_req", "sdmmc_periph"};
    for (size_t i = 0; i < sizeof(tags) / sizeof(tags[0]); i++) esp_log_level_set(tags[i], ESP_LOG_NONE);
    esp_log_level_set("SD_HOST", ESP_LOG_ERROR);   // 每次挂载两行「input line delay not supported」
}

// 持锁调用：已挂载时直接问卡一次状态（CMD13，不经文件系统缓存）。卡不应答就卸载，按没卡处理。
// 只靠读写出错发现不了：FatFs 把根目录等扇区缓存在内存里，拔了卡照样「读得到」。
static void check_alive(void)
{
    if (!s_mounted || sdmmc_get_status(s_card) == ESP_OK) return;
    ESP_LOGW(TAG, "卡不应答，卸载（被拔了？）");
    play_drop_file();   // 开着的文件句柄卸载后就失效，先关
    esp_vfs_fat_sdcard_unmount(BOARD_SD_ROOT, s_card);
    s_card = NULL;
    s_mounted = false;
    s_state = SD_NO_CARD;
    s_last_try = 0;
}

sd_state_t sd_acquire(void)
{
    return sd_acquire_wait(UINT32_MAX);
}

sd_state_t sd_acquire_wait(uint32_t ms)
{
    if (!s_lock) return SD_NO_CARD;
    if (xSemaphoreTakeRecursive(s_lock, ms == UINT32_MAX ? portMAX_DELAY : pdMS_TO_TICKS(ms)) != pdTRUE)
        return SD_BUSY;
    check_alive();
    if (s_mounted) return SD_OK;
    if (s_last_try && esp_timer_get_time() - s_last_try < RETRY_US) {
        xSemaphoreGiveRecursive(s_lock);
        return SD_RETRY_LATER;
    }
    try_mount();
    if (s_mounted) return SD_OK;
    sd_state_t st = s_state;
    xSemaphoreGiveRecursive(s_lock);
    return st;
}

void sd_release(void)
{
    if (s_lock) xSemaphoreGiveRecursive(s_lock);
}

void sd_io_failed(void)
{
    if (!s_mounted) return;
    ESP_LOGW(TAG, "读写出错，卸载，下次请求重挂（卡被拔了？）");
    play_drop_file();
    esp_vfs_fat_sdcard_unmount(BOARD_SD_ROOT, s_card);
    s_card = NULL;
    s_mounted = false;
    s_state = SD_IO_ERROR;
    s_last_try = 0;
}

bool sd_usage(uint64_t *total, uint64_t *used)
{
    uint64_t t = 0, f = 0;
    if (!s_mounted || esp_vfs_fat_info(BOARD_SD_ROOT, &t, &f) != ESP_OK) return false;
    *total = t;
    *used = t - f;
    return true;
}

const char *sd_state_text(sd_state_t s)
{
    switch (s) {
    case SD_OK:          return "已挂载";
    case SD_NO_CARD:     return "没检测到 TF 卡";
    case SD_NOT_FAT:     return "卡上没有可挂载的 FAT 文件系统";
    case SD_IO_ERROR:    return "读写出错，已卸载";
    case SD_RETRY_LATER: return "刚试过挂载，2 秒后再试";
    case SD_BUSY:        return "卡正被别的请求占着";
    }
    return "?";
}

static const char *state_code(sd_state_t s)
{
    switch (s) {
    case SD_NOT_FAT:  return "not_fat";
    case SD_IO_ERROR: return "io_error";
    default:          return "no_card";
    }
}

static const char *card_kind(const sdmmc_card_t *c)
{
    if (c->is_mmc) return "MMC";
    if (c->is_sdio) return "SDIO";
    return (c->ocr & SD_OCR_SDHC_CAP) ? "SDHC/SDXC" : "SDSC";
}

static void card_name(const sdmmc_card_t *c, char *out, size_t len)
{
    size_t n = 0;
    for (size_t i = 0; i < sizeof(c->cid.name) && c->cid.name[i] && n + 1 < len; i++) out[n++] = c->cid.name[i];
    while (n && out[n - 1] == ' ') n--;
    out[n] = 0;
}

// /v1/info：不触发挂载；锁被别人长时间占着时只报 present，不读统计
static void info_fn(cJSON *root)
{
    cJSON *o = cJSON_AddObjectToObject(root, "sd");
    if (!o) return;
    bool locked = s_lock && xSemaphoreTakeRecursive(s_lock, pdMS_TO_TICKS(50)) == pdTRUE;
    if (locked) check_alive();
    if (s_mounted && s_card) {
        cJSON_AddBoolToObject(o, "present", true);
        char name[sizeof(s_card->cid.name) + 1];
        card_name(s_card, name, sizeof(name));
        cJSON_AddStringToObject(o, "card", name);
        cJSON_AddStringToObject(o, "kind", card_kind(s_card));
        cJSON_AddNumberToObject(o, "bus_khz", s_card->real_freq_khz);
        uint64_t total, used;
        if (locked && sd_usage(&total, &used)) {
            cJSON_AddNumberToObject(o, "total", (double)total);
            cJSON_AddNumberToObject(o, "used", (double)used);
        }
    } else {
        cJSON_AddBoolToObject(o, "present", false);
        cJSON_AddStringToObject(o, "reason", state_code(s_state));
    }
    if (locked) xSemaphoreGiveRecursive(s_lock);
    bb_info(root);
    play_info(root);
}

static void log_card(void)
{
    const sdmmc_card_t *c = s_card;
    uint64_t bytes = (uint64_t)c->csd.capacity * c->csd.sector_size;
    char name[sizeof(c->cid.name) + 1];
    card_name(c, name, sizeof(name));
    ESP_LOGI(TAG, "卡 %s  %s  %.2f GB（%u 扇区 × %d B）", name, card_kind(c), bytes / 1e9,
             (unsigned)c->csd.capacity, c->csd.sector_size);
    ESP_LOGI(TAG, "厂商 0x%02x  OEM 0x%04x  序列号 %08x  生产 %d-%02d", c->cid.mfg_id, c->cid.oem_id,
             (unsigned)c->cid.serial, c->cid.date / 16 + 2000, c->cid.date % 16);
    ESP_LOGI(TAG, "总线 %d 线  %d kHz（卡最高 %u kHz）%s", 1 << c->log_bus_width, c->real_freq_khz,
             (unsigned)c->max_freq_khz, c->is_ddr ? "  DDR" : "");
    uint64_t total, used;
    if (sd_usage(&total, &used))
        ESP_LOGI(TAG, "FAT 文件系统  共 %.2f GB  已用 %.2f GB", total / 1e9, used / 1e9);
}

static void probe_task(void *arg)
{
    (void)arg;
    if (sd_acquire() == SD_OK) {
        log_card();
        sd_release();
    }   // 挂不上时 try_mount 已记过原因
    vTaskDelete(NULL);
}

esp_err_t sd_start(void)
{
    s_lock = xSemaphoreCreateRecursiveMutex();
    if (!s_lock) return ESP_ERR_NO_MEM;
    quiet_idf_logs();
    net_info_add(info_fn);
    sd_http_routes();
    if (xTaskCreatePinnedToCore(probe_task, "sd_probe", 4096, NULL, 2, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    esp_err_t err = play_start();
    return err == ESP_OK ? bb_start() : err;
}
