// 日志黑匣子：把日志环里的新行追加写到 /sd/stick/logs/（docs/interfaces.md 第 9 节「日志黑匣子」）。
// 只从日志环读，不改打日志的路径；没新行就不碰卡。
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs.h"
#include "stick_board.h"
#include "stick_log.h"
#include "stick_net.h"
#include "stick_ota.h"
#include "stick_sd.h"
#include "sd_priv.h"

static const char *TAG = "blackbox";

#define DIR_REL      "/stick/logs"
#define DIR_FULL     BOARD_SD_ROOT DIR_REL
#define BUF_CAP      (8 * 1024)              // 一次从日志环拷出的上限（PSRAM）
#define FILE_MAX     (16u * 1024 * 1024)     // 单个文件上限
#define KEEP_FILES   100
#define KEEP_BYTES   (256ull * 1024 * 1024)
#define LIST_CAP     512                      // 轮换时最多看这么多个文件
#define FLUSH_MS     1000
#define ERR_DELAY_MS 100                      // 有 E 级行时攒 100 ms 再写
#define RETRY_MS     10000                    // 卡不在时多久试一次
#define TIME_VALID   1700000000               // 系统时间大于它就算校过时

typedef enum { BB_WAITING, BB_WRITING, BB_FULL, BB_ERROR } bb_state_t;
static const char *const STATE_NAME[] = {"waiting", "writing", "full", "error"};

static TaskHandle_t s_task;
static volatile bb_state_t s_state = BB_WAITING;
static char s_file[64];          // 卡上路径（相对卡根），空 = 还没建
static uint32_t s_since;         // 下一行要写的日志行号
static volatile uint32_t s_bytes, s_lost;
static bool s_time_noted;
static uint32_t s_boot_n;        // 本次开机的编号（NVS 开机计数），0 = NVS 不可用

// 打日志的任务里调用：E 级行叫醒写卡任务（只发通知，不阻塞、不打日志）
static void on_line(const char *text, size_t len)
{
    if (s_task && len > 2 && text[0] == 'E' && text[1] == ' ' && text[2] == '(') xTaskNotifyGive(s_task);
}

// ---------------- 文件与轮换 ----------------

typedef struct {
    uint32_t n;
    uint32_t size;
    char name[40];
} entry_t;

// 认 "000123-d801ac74-poweron.log"；不是这个样子的一律不碰
static bool parse_name(const char *name, uint32_t *n)
{
    size_t len = strlen(name);
    if (len < 6 + 1 + 8 + 1 + 1 + 4 || len >= sizeof(((entry_t *)0)->name)) return false;
    for (int i = 0; i < 6; i++) if (name[i] < '0' || name[i] > '9') return false;
    if (name[6] != '-') return false;
    for (int i = 7; i < 15; i++) {
        char c = name[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    if (name[15] != '-' || strcmp(name + len - 4, ".log") != 0) return false;
    for (size_t i = 16; i < len - 4; i++) {
        char c = name[i];
        if (!((c >= 'a' && c <= 'z') || c == '_')) return false;
    }
    *n = (uint32_t)atoi(name);   // 前 6 位
    return true;
}

static int cmp_entry(const void *a, const void *b)
{
    uint32_t x = ((const entry_t *)a)->n, y = ((const entry_t *)b)->n;
    return x < y ? -1 : x > y;
}

static bool mkdir_p(void)
{
    struct stat st;
    if (stat(BOARD_SD_ROOT "/stick", &st) != 0 && mkdir(BOARD_SD_ROOT "/stick", 0775) != 0) return false;
    if (stat(DIR_FULL, &st) != 0 && mkdir(DIR_FULL, 0775) != 0) return false;
    return stat(DIR_FULL, &st) == 0 && S_ISDIR(st.st_mode);
}

// 持卡锁调用：删到能再放一个新文件，返回下一个编号（0 = 出错）
static uint32_t rotate(void)
{
    entry_t *list = heap_caps_malloc(sizeof(entry_t) * LIST_CAP, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!list) return 0;
    DIR *d = opendir(DIR_FULL);
    if (!d) {
        heap_caps_free(list);
        return 0;
    }
    int cnt = 0;
    uint32_t max_n = 0;
    uint64_t total = 0;
    char path[sizeof(DIR_FULL) + 64];
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        uint32_t n;
        if (!parse_name(e->d_name, &n)) continue;
        if (n > max_n) max_n = n;
        if (cnt >= LIST_CAP) continue;
        strlcpy(list[cnt].name, e->d_name, sizeof(list[cnt].name));   // parse_name 已保证放得下
        snprintf(path, sizeof(path), DIR_FULL "/%s", list[cnt].name);
        struct stat st;
        list[cnt].n = n;
        list[cnt].size = stat(path, &st) == 0 ? (uint32_t)st.st_size : 0;
        total += list[cnt].size;
        cnt++;
    }
    closedir(d);
    qsort(list, cnt, sizeof(entry_t), cmp_entry);
    int i = 0, removed = 0;
    while (i < cnt && (cnt - i + 1 > KEEP_FILES || total > KEEP_BYTES)) {
        snprintf(path, sizeof(path), DIR_FULL "/%s", list[i].name);
        if (unlink(path) == 0) {
            total -= list[i].size;
            removed++;
        }
        i++;
    }
    heap_caps_free(list);
    if (removed) ESP_LOGI(TAG, "轮换：删掉最早的 %d 个日志文件", removed);
    return max_n >= 999999 ? 1 : max_n + 1;
}

// ---------------- 开机编号 ----------------
// 文件编号 = 开机计数：没卡的那次开机也占一个号，主机看编号断开就知道中间少了几次。
// 卡上已有更大的编号（换了卡、NVS 被擦）时接着卡上的编号走，并把计数写回 NVS。

#define NVS_NS  "blackbox"
#define NVS_KEY "boot"

static uint32_t boot_count_next(void)
{
    nvs_handle_t h;
    uint32_t c = 0;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK) return 0;
    nvs_get_u32(h, NVS_KEY, &c);
    c = c >= 999999 ? 1 : c + 1;
    esp_err_t err = nvs_set_u32(h, NVS_KEY, c);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err == ESP_OK ? c : 0;
}

// 写内部 flash 的代码不能跑在 PSRAM 栈上：另起一个内部内存的小任务写完就退
static void store_task(void *arg)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) == ESP_OK) {
        if (nvs_set_u32(h, NVS_KEY, (uint32_t)(uintptr_t)arg) == ESP_OK) nvs_commit(h);
        nvs_close(h);
    }
    vTaskDelete(NULL);
}

// 持卡锁调用：建这次开机的文件并写头
static bool create_file(void)
{
    if (!mkdir_p()) return false;
    uint32_t n = rotate();
    if (!n) return false;
    if (s_boot_n >= n) n = s_boot_n;
    else if (s_boot_n) {   // 卡上编号更大：接着走，计数跟上
        s_boot_n = n;
        xTaskCreatePinnedToCore(store_task, "bb_nvs", 3072, (void *)(uintptr_t)n, 1, NULL, 0);
    }
    const esp_app_desc_t *app = esp_app_get_description();
    const char *build = ota_build_id();
    char name[40];
    snprintf(name, sizeof(name), "%06lu-%.8s-%s.log", (unsigned long)n, build, net_reset_reason());
    char full[sizeof(DIR_FULL) + 64];
    snprintf(full, sizeof(full), DIR_FULL "/%s", name);
    FILE *f = fopen(full, "wb");
    if (!f) return false;
    int w = fprintf(f, "# stick 黑匣子 %06lu %s %s %s %s 重启原因 %s 开机标识 %s\n", (unsigned long)n,
                    net_device_id(), app->project_name, app->version, build, net_reset_reason(), log_boot_id());
    if (fclose(f) != 0 || w <= 0) return false;
    snprintf(s_file, sizeof(s_file), DIR_REL "/%s", name);
    s_bytes = (uint32_t)w;
    ESP_LOGI(TAG, "写到 %s", s_file);
    return true;
}

// ---------------- 写入 ----------------

static bool put(FILE *f, const void *p, size_t n)
{
    if (s_bytes + n > FILE_MAX) {
        static const char full_msg[] = "# 本次开机日志超过 16 MB，后面不再写\n";
        fwrite(full_msg, 1, sizeof(full_msg) - 1, f);
        s_state = BB_FULL;
        return false;
    }
    if (fwrite(p, 1, n, f) != n) return false;
    s_bytes += n;
    return true;
}

// 持卡锁调用：把日志环里的新行追加进文件。返回 false = 写卡出错
static int s_flush_errno;        // flush 失败时的 errno：只有真 I/O 错才卸载卡

static bool flush(char *buf)
{
    s_flush_errno = 0;
    char full[sizeof(BOARD_SD_ROOT) + sizeof(s_file)];
    snprintf(full, sizeof(full), BOARD_SD_ROOT "%s", s_file);
    struct stat st;
    if (stat(full, &st) != 0) {          // 换了一张卡：在新卡上另起一个文件（带头）
        s_file[0] = 0;
        errno = 0;
        if (!create_file()) {
            s_flush_errno = errno;
            return false;
        }
        snprintf(full, sizeof(full), BOARD_SD_ROOT "%s", s_file);
    }
    errno = 0;
    FILE *f = fopen(full, "ab");
    if (!f) {
        s_flush_errno = errno;   // 打开的文件太多（ENFILE）等不卸载，过会儿再试
        return false;
    }
    bool ok = true;
    char line[96];
    errno = 0;
    for (int round = 0; ok && s_state == BB_WRITING && round < 32; round++) {   // 一次最多 256 KB
        uint32_t next, dropped;
        size_t n = log_copy(s_since, buf, BUF_CAP, &next, &dropped);
        if (dropped) {
            int k = snprintf(line, sizeof(line), "# 丢了 %lu 行\n", (unsigned long)dropped);
            ok = put(f, line, k);
            s_lost += dropped;
        }
        if (ok && n) ok = put(f, buf, n);
        if (!ok) break;
        s_since = next;
        if (n == 0) break;
    }
    if (ok && !s_time_noted && time(NULL) > TIME_VALID) {
        time_t now = time(NULL);
        struct tm tm;
        localtime_r(&now, &tm);
        char ts[24];
        strftime(ts, sizeof(ts), "%Y-%m-%d %H:%M:%S", &tm);
        int k = snprintf(line, sizeof(line), "# 校时 %s = 开机后 %lld ms\n", ts, esp_timer_get_time() / 1000);
        ok = put(f, line, k);
        s_time_noted = ok;
    }
    if (!ok) s_flush_errno = errno;   // 写失败当场取（fclose 会改 errno）
    if (fclose(f) != 0) {             // fclose 即 f_close，FAT 目录项与链表落盘
        if (ok) s_flush_errno = errno;
        ok = false;
    }
    if (!ok && s_state == BB_FULL) return true;   // 到上限不算出错
    return ok;
}

static void task(void *arg)
{
    (void)arg;
    char *buf = heap_caps_malloc(BUF_CAP, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    int64_t retry_at = 0;
    for (;;) {
        if (ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(FLUSH_MS))) vTaskDelay(pdMS_TO_TICKS(ERR_DELAY_MS));
        if (!buf || s_state == BB_FULL) continue;
        bool time_due = !s_time_noted && s_file[0] && time(NULL) > TIME_VALID;
        if (log_next_seq() == s_since && !time_due) continue;      // 没新东西，不碰卡
        int64_t now = esp_timer_get_time();
        if (now < retry_at) continue;
        if (sd_acquire() != SD_OK) {
            s_state = BB_WAITING;
            retry_at = now + RETRY_MS * 1000LL;
            continue;
        }
        if (!s_file[0] && !create_file()) {
            sd_release();
            if (s_state != BB_ERROR) ESP_LOGW(TAG, "建不了日志文件（%s）", DIR_FULL);
            s_state = BB_ERROR;
            retry_at = now + RETRY_MS * 1000LL;
            continue;
        }
        if (s_state != BB_FULL) s_state = BB_WRITING;
        if (!flush(buf)) {
            // 真 I/O 错多半是卡被拔了：卸载，下次重挂后接着写同一个文件。卡满、打开的文件太多等不卸载
            // （卸载会停掉正在播的卡上宏），过 RETRY_MS 再试；拔卡另有 sd_acquire 的 CMD13 查出来
            if (sd_is_io_errno(s_flush_errno)) sd_io_failed();
            s_state = BB_WAITING;
            retry_at = now + RETRY_MS * 1000LL;
        }
        sd_release();
    }
}

void bb_info(cJSON *root)
{
    cJSON *o = cJSON_AddObjectToObject(root, "blackbox");
    if (!o) return;
    cJSON_AddStringToObject(o, "state", STATE_NAME[s_state]);
    if (s_file[0]) cJSON_AddStringToObject(o, "file", s_file);
    else cJSON_AddNullToObject(o, "file");
    cJSON_AddNumberToObject(o, "bytes", s_bytes);
    cJSON_AddNumberToObject(o, "lost", s_lost);
}

esp_err_t bb_start(void)
{
    s_boot_n = boot_count_next();   // 在调用方（内部内存栈）里写 NVS
    if (xTaskCreatePinnedToCoreWithCaps(task, "blackbox", 4096, NULL, 1, &s_task, 0, MALLOC_CAP_SPIRAM) != pdPASS)
        return ESP_ERR_NO_MEM;
    log_set_on_line(on_line);
    return ESP_OK;
}
