// 更新、确认、回滚与进恢复（docs/interfaces.md 第 1 节、第 4 节 /v1/ota）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_log.h"
#include "esp_attr.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_app_desc.h"
#include "esp_app_format.h"
#include "esp_image_format.h"
#include "esp_secure_boot.h"
#include "esp_rom_crc.h"
#include "mbedtls/md.h"
#include "nvs.h"
#include <stddef.h>
#include "stick_status.h"
#include "stick_net.h"
#include "stick_ota.h"

static const char *TAG = "ota";

#define PROJECT_KERNEL "stick_kernel"
#define PROJECT_RESCUE "stick_rescue"
#define CRASH_MAGIC    0x5717C0DEu
#define CRASH_SALT     0xA5A5A5A5u
#define STABLE_MS      30000
#define CHUNK          4096

typedef struct {
    uint32_t magic, count, check;
} crash_rec_t;
static RTC_NOINIT_ATTR crash_rec_t s_crash;

static ota_config_t s_cfg = {.confirm_timeout_s = 60, .crash_limit = 3};
static char s_build[17], s_version[33];
static const esp_partition_t *s_running;
static volatile bool s_pending, s_rolling, s_busy;
static volatile int32_t s_left;
static esp_timer_handle_t s_pending_timer, s_stable_timer, s_restart_timer;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

// ---------------- 小工具 ----------------

static void hexn(const uint8_t *b, int n, char *out)
{
    static const char d[] = "0123456789abcdef";
    for (int i = 0; i < n; i++) {
        out[2 * i] = d[b[i] >> 4];
        out[2 * i + 1] = d[b[i] & 15];
    }
    out[2 * n] = 0;
}

static void hex16(const uint8_t *sha, char out[17]) { hexn(sha, 8, out); }

// ---------------- 签名密钥 ----------------
// 不烧 eFuse：经 Wi-Fi 更新时验签认的是正在运行的固件末尾签名块里的公钥（IDF「Take trusted digest key(s)
// from running app」）。这里按 IDF 同样的位置与算法取公钥的 SHA-256，用来在 info 里报出、在验签失败时
// 分辨「另一把密钥签的」（wrong_key）。主机 release.py 的 key_digest 是同一个值。

static uint8_t s_key[32];
static bool s_key_ok;

static bool image_key_digest(const esp_partition_t *p, uint8_t out[32])
{
    if (!p) return false;
    esp_partition_pos_t pos = {.offset = p->address, .size = p->size};
    esp_image_metadata_t md;
    if (esp_image_get_metadata(&pos, &md) != ESP_OK) return false;
    const size_t off = (md.image_len + 4095) & ~(size_t)4095;  // 签名块从镜像之后的下一个扇区开始
    if (off + sizeof(ets_secure_boot_sig_block_t) > p->size) return false;
    ets_secure_boot_sig_block_t *blk = malloc(sizeof(*blk));
    if (!blk) return false;
    bool ok = esp_partition_read(p, off, blk, sizeof(*blk)) == ESP_OK &&
              blk->magic_byte == ETS_SECURE_BOOT_V2_SIGNATURE_MAGIC &&
              blk->block_crc == esp_rom_crc32_le(0, (const uint8_t *)blk, offsetof(ets_secure_boot_sig_block_t, block_crc)) &&
              mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const unsigned char *)&blk->key,
                         sizeof(blk->key), out) == 0;
    free(blk);
    return ok;
}

static void ids_init(void)
{
    if (s_build[0]) return;
    esp_app_get_elf_sha256(s_build, sizeof(s_build));
    const esp_app_desc_t *d = esp_app_get_description();
    strncpy(s_version, d->version, sizeof(s_version) - 1);
    s_running = esp_ota_get_running_partition();
}

const char *ota_build_id(void) { ids_init(); return s_build; }
const char *ota_version(void) { ids_init(); return s_version; }
bool ota_is_pending(void) { return s_pending; }

static void crash_set(uint32_t n)
{
    s_crash.magic = CRASH_MAGIC;
    s_crash.count = n;
    s_crash.check = CRASH_MAGIC ^ n ^ CRASH_SALT;
}

static void kv_set(const char *key, const char *val)
{
    nvs_handle_t h;
    if (nvs_open("ota", NVS_READWRITE, &h) != ESP_OK) return;
    char cur[40];
    size_t n = sizeof(cur);
    if (val) {
        if (!(nvs_get_str(h, key, cur, &n) == ESP_OK && strcmp(cur, val) == 0)) nvs_set_str(h, key, val);
    } else {
        nvs_erase_key(h, key);
    }
    nvs_commit(h);
    nvs_close(h);
}

static bool kv_get(const char *key, char *out, size_t len)
{
    nvs_handle_t h;
    out[0] = 0;
    if (nvs_open("ota", NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = len;
    bool ok = nvs_get_str(h, key, out, &n) == ESP_OK && out[0];
    nvs_close(h);
    return ok;
}

static void last_set(const char *result, const char *build, const char *detail)
{
    kv_set("last_res", result);
    kv_set("last_bld", build ? build : "");
    kv_set("last_det", detail ? detail : "");
}

static const esp_partition_t *part_factory(void)
{
    return esp_partition_find_first(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_APP_FACTORY, NULL);
}

static const esp_partition_t *part_slot(int i)
{
    return esp_partition_find_first(ESP_PARTITION_TYPE_APP,
                                    i == 0 ? ESP_PARTITION_SUBTYPE_APP_OTA_0 : ESP_PARTITION_SUBTYPE_APP_OTA_1, NULL);
}

static const char *ok_key(const esp_partition_t *p)
{
    return p && p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1 ? "ok_b" : "ok_a";
}

static bool is_kernel_slot(const esp_partition_t *p)
{
    return p && p->type == ESP_PARTITION_TYPE_APP &&
           (p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0 || p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1);
}

static bool image_is(const esp_partition_t *p, const char *project, esp_app_desc_t *out)
{
    esp_app_desc_t d;
    if (!p || esp_ota_get_partition_description(p, &d) != ESP_OK) return false;
    if (project && strcmp(d.project_name, project) != 0) return false;
    if (out) *out = d;
    return true;
}

static const char *state_str(const esp_partition_t *p)
{
    if (!p) return "empty";
    if (p->subtype == ESP_PARTITION_SUBTYPE_APP_FACTORY) return image_is(p, NULL, NULL) ? "valid" : "empty";
    if (!image_is(p, NULL, NULL)) return "empty";
    esp_ota_img_states_t st;
    if (esp_ota_get_state_partition(p, &st) != ESP_OK) return "undefined";
    switch (st) {
    case ESP_OTA_IMG_NEW:            return "new";
    case ESP_OTA_IMG_PENDING_VERIFY: return "pending";
    case ESP_OTA_IMG_VALID:          return "valid";
    case ESP_OTA_IMG_INVALID:        return "invalid";
    case ESP_OTA_IMG_ABORTED:        return "aborted";
    default:                         return "undefined";
    }
}

static bool slot_bootable(const esp_partition_t *p)
{
    if (!image_is(p, PROJECT_KERNEL, NULL)) return false;
    const char *s = state_str(p);
    return strcmp(s, "invalid") != 0 && strcmp(s, "aborted") != 0;
}

static void restart_cb(void *arg) { esp_restart(); }

static void restart_later(uint32_t ms)
{
    if (!s_restart_timer) {
        esp_timer_create_args_t a = {.callback = restart_cb, .name = "ota_rst"};
        if (esp_timer_create(&a, &s_restart_timer) != ESP_OK) esp_restart();
    }
    esp_timer_stop(s_restart_timer);
    esp_timer_start_once(s_restart_timer, (uint64_t)ms * 1000);
}

// REBOOTING 状态带上原因：detail 写「原因 目标」，如「ota ota_1」「switch factory」
static void reboot_event(const char *cause, const char *target)
{
    char d[STATUS_DETAIL_MAX];
    snprintf(d, sizeof(d), "%.12s%s%.16s", cause ? cause : "", cause && target ? " " : "", target ? target : "");
    status_event(STATUS_REBOOTING, -1, d);
}

static void remember_good(void)
{
    if (!is_kernel_slot(s_running)) return;
    kv_set("good", s_running->label);
    kv_set(ok_key(s_running), s_build);
}

// ---------------- 引导目标 ----------------

static const esp_partition_t *resolve_target(const char *t)
{
    if (!t) return NULL;
    if (strcmp(t, "rescue") == 0) {
        const esp_partition_t *f = part_factory();
        return image_is(f, PROJECT_RESCUE, NULL) ? f : NULL;
    }
    if (strcmp(t, "kernel_a") == 0) return slot_bootable(part_slot(0)) ? part_slot(0) : NULL;
    if (strcmp(t, "kernel_b") == 0) return slot_bootable(part_slot(1)) ? part_slot(1) : NULL;
    if (strcmp(t, "kernel") == 0) {
        char good[17];
        if (kv_get("good", good, sizeof(good))) {
            const esp_partition_t *g = esp_partition_find_first(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_ANY, good);
            if (is_kernel_slot(g) && slot_bootable(g)) return g;
        }
        for (int i = 0; i < 2; i++) if (slot_bootable(part_slot(i))) return part_slot(i);
    }
    return NULL;
}

static esp_err_t set_boot(const esp_partition_t *p)
{
    if (p == s_running && p->subtype != ESP_PARTITION_SUBTYPE_APP_FACTORY) return ESP_OK;
    esp_err_t err = esp_ota_set_boot_partition(p);
    if (err != ESP_OK) ESP_LOGE(TAG, "set boot %s: %s", p->label, esp_err_to_name(err));
    return err;
}

// 切引导分区要先验签目标镜像（RSA-3072，要几 KB 栈）。按键任务（3 KB）、esp_timer（3.5 KB）里直接做会栈溢出，
// 所以一律交给专用任务做（任务栈在内部内存），调用方阻塞等结果。建不出任务就报 ESP_ERR_NO_MEM，不回落到调用方的栈。
// restart 为 true 时成功即重启、不返回；为 false 时只设好下次引导，由调用方（HTTP 先回复）自己安排重启。
#define BOOT_STACK 8192

typedef struct {
    const esp_partition_t *p;  // 目标分区；rollback 为 true 时不用
    bool rollback;             // 确认超时：回另一个内核槽，没有就回恢复固件
    bool restart;
    esp_err_t err;
    SemaphoreHandle_t done;
} boot_job_t;

static volatile bool s_booting;

static void boot_job_run(boot_job_t *j)
{
    if (j->rollback) {
        esp_ota_mark_app_invalid_rollback_and_reboot();
        // 没有可回滚的内核：回恢复固件
        const esp_partition_t *f = part_factory();
        if (f) set_boot(f);
        esp_restart();
    }
    j->err = set_boot(j->p);
    if (j->err != ESP_OK || !j->restart) return;
    // ota_boot_into：调用方（串口 console、连续崩溃 crash_loop）记过原因就用它的，没记过算 switch
    if (!net_restart_cause_pending()) net_set_restart_cause("switch");
    ESP_LOGW(TAG, "boot into %s", j->p->label);
    reboot_event(net_restart_cause_pending(), j->p->label);
    vTaskDelay(pdMS_TO_TICKS(300));
    esp_restart();
}

static void boot_task(void *arg)
{
    boot_job_t *j = arg;
    boot_job_run(j);
    xSemaphoreGive(j->done);
    vTaskDelete(NULL);
}

static esp_err_t boot_job(const esp_partition_t *p, bool rollback, bool restart)
{
    portENTER_CRITICAL(&s_mux);
    const bool busy = s_booting;
    s_booting = true;
    portEXIT_CRITICAL(&s_mux);
    if (busy) return ESP_ERR_INVALID_STATE;
    StaticSemaphore_t sem;
    boot_job_t j = {.p = p, .rollback = rollback, .restart = restart, .err = ESP_FAIL,
                    .done = xSemaphoreCreateBinaryStatic(&sem)};
    if (xTaskCreatePinnedToCore(boot_task, "boot_into", BOOT_STACK, &j, 10, NULL, tskNO_AFFINITY) == pdPASS) {
        xSemaphoreTake(j.done, portMAX_DELAY);
    } else {
        ESP_LOGE(TAG, "boot task: no memory");
        j.err = ESP_ERR_NO_MEM;
    }
    s_booting = false;
    return j.err;
}

// 主动切引导（指定目标、放弃待确认的内核）：先占住 s_rolling，确认倒计时与 ota_confirm 就不再介入
// （与超时回滚同一把锁，谁先占谁做）；没切成就放开，倒计时照旧。restart 为 false 时成功返回后待确认已放弃。
static esp_err_t switch_boot(const esp_partition_t *p, bool restart)
{
    portENTER_CRITICAL(&s_mux);
    const bool busy = s_rolling;
    s_rolling = true;
    portEXIT_CRITICAL(&s_mux);
    if (busy) return ESP_ERR_INVALID_STATE;  // 正在回滚或切换，马上重启
    esp_err_t err = boot_job(p, false, restart);
    if (err != ESP_OK) {
        s_rolling = false;
        return err;
    }
    s_pending = false;
    if (s_pending_timer) esp_timer_stop(s_pending_timer);
    return ESP_OK;
}

esp_err_t ota_boot_into(const char *target)
{
    ids_init();
    const esp_partition_t *p = resolve_target(target);
    if (!p) return ESP_ERR_NOT_FOUND;
    return switch_boot(p, true);
}

// ---------------- 开机检查 ----------------

static const char *crash_reason(esp_reset_reason_t r)
{
    switch (r) {
    case ESP_RST_PANIC:    return "panic";
    case ESP_RST_INT_WDT:  return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT:      return "wdt";
    default:               return NULL;
    }
}

static void check_last_ota(void)
{
    char exp[17];
    if (!kv_get("exp", exp, sizeof(exp))) return;
    char slot[17] = "";
    kv_get("exp_slot", slot, sizeof(slot));
    // 新版本在跑（待确认或已确认）
    if (strcmp(exp, s_build) == 0 && (!slot[0] || strcmp(slot, s_running->label) == 0)) return;
    char why[24];
    if (!kv_get("rb_why", why, sizeof(why))) strcpy(why, "boot_failed");
    ESP_LOGW(TAG, "expected build %s, running %s: rolled back (%s)", exp, s_build, why);
    last_set("rolled_back", exp, why);
    kv_set("exp", NULL);
    kv_set("exp_slot", NULL);
    kv_set("rb_why", NULL);
    status_event(STATUS_ROLLED_BACK, -1, exp);
}

void ota_boot_guard(const ota_config_t *cfg)
{
    if (cfg) {
        s_cfg.is_rescue = cfg->is_rescue;
        if (cfg->confirm_timeout_s) s_cfg.confirm_timeout_s = cfg->confirm_timeout_s;
        if (cfg->crash_limit) s_cfg.crash_limit = cfg->crash_limit;
    }
    ids_init();
    esp_reset_reason_t rr = esp_reset_reason();
    bool valid = s_crash.magic == CRASH_MAGIC && s_crash.check == (CRASH_MAGIC ^ s_crash.count ^ CRASH_SALT);
    if (rr == ESP_RST_POWERON || !valid) crash_set(0);
    const char *why = crash_reason(rr);
    if (why) {
        if (!s_cfg.is_rescue) crash_set(s_crash.count + 1);
        ESP_LOGW(TAG, "last reset: %s (consecutive %lu)", why, (unsigned long)s_crash.count);
        status_event(STATUS_CRASH_RECOVERED, (int32_t)s_crash.count, why);
    }
    check_last_ota();
    if (!s_cfg.is_rescue && s_crash.count >= s_cfg.crash_limit) {
        ESP_LOGE(TAG, "%lu consecutive crashes, switching to rescue", (unsigned long)s_crash.count);
        crash_set(0);
        net_set_restart_cause("crash_loop");
        if (ota_boot_into("rescue") != ESP_OK) ESP_LOGE(TAG, "no rescue firmware");
    }
}

// ---------------- 确认与倒计时 ----------------

static void do_confirm(const char *how)
{
    s_pending = false;
    if (s_pending_timer) esp_timer_stop(s_pending_timer);
    status_clear(STATUS_OTA_PENDING);
    last_set("confirmed", s_build, how);
    kv_set("exp", NULL);
    kv_set("exp_slot", NULL);
    remember_good();
    status_event(STATUS_OTA_CONFIRMED, -1, s_build);
    ESP_LOGI(TAG, "build %s confirmed (%s)", s_build, how);
}

esp_err_t ota_confirm(void)
{
    portENTER_CRITICAL(&s_mux);
    bool can = s_pending && !s_rolling;
    portEXIT_CRITICAL(&s_mux);
    if (!can) return ESP_ERR_INVALID_STATE;
    esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
    if (err != ESP_OK) return err;
    do_confirm("host");
    return ESP_OK;
}

static void pending_tick(void *arg)
{
    portENTER_CRITICAL(&s_mux);
    bool go = false;
    if (s_pending && !s_rolling) {
        s_left--;
        if (s_left <= 0) { s_rolling = true; go = true; }
    }
    int32_t left = s_left;
    portEXIT_CRITICAL(&s_mux);
    if (!go) {
        if (s_pending) status_set(STATUS_OTA_PENDING, left, NULL);
        return;
    }
    esp_timer_stop(s_pending_timer);
    ESP_LOGW(TAG, "not confirmed in %lus, rolling back", (unsigned long)s_cfg.confirm_timeout_s);
    kv_set("rb_why", "confirm_timeout");
    net_set_restart_cause("unconfirmed");   // 没在时限内确认，自动回滚
    reboot_event("unconfirmed", "rollback");
    boot_job(NULL, true, true);  // 成功不返回
    // 建不出回滚任务（内存不够）：放开锁，1 秒后下一跳再试
    ESP_LOGE(TAG, "rollback failed to start, retrying");
    s_rolling = false;
    esp_timer_start_periodic(s_pending_timer, 1000000);
}

static void stable_cb(void *arg)
{
    crash_set(0);
    ESP_LOGI(TAG, "stable, crash counter cleared");
}

// ---------------- HTTP ----------------

static esp_err_t fail(httpd_req_t *req, int status, const char *code, const char *msg)
{
    status_clear(STATUS_OTA_RECEIVING);
    status_event(STATUS_OTA_FAILED, -1, code);
    ESP_LOGW(TAG, "ota failed: %s %s", code, msg ? msg : "");
    s_busy = false;
    return net_reply_error(req, status, code, msg);
}

static const esp_partition_t *pick_kernel_target(void)
{
    if (is_kernel_slot(s_running)) return esp_ota_get_next_update_partition(NULL);
    char good[17];
    if (kv_get("good", good, sizeof(good))) {
        const esp_partition_t *g = esp_partition_find_first(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_ANY, good);
        if (is_kernel_slot(g) && image_is(g, PROJECT_KERNEL, NULL)) {
            return g->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0 ? part_slot(1) : part_slot(0);
        }
    }
    return part_slot(0);
}

static esp_err_t h_ota(httpd_req_t *req)
{
    char q[96] = {0}, slot[12] = "kernel", rb[4] = "";
    if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK) {
        httpd_query_key_value(q, "slot", slot, sizeof(slot));
        httpd_query_key_value(q, "reboot", rb, sizeof(rb));
    }
    bool to_rescue = strcmp(slot, "rescue") == 0;
    // reboot 默认：kernel 1（写完重启进新内核），rescue 0（只写不重启）
    bool reboot = rb[0] ? strcmp(rb, "0") != 0 : !to_rescue;
    if (!to_rescue && strcmp(slot, "kernel") != 0) return net_reply_error(req, 400, "bad_slot", "slot 只能是 kernel 或 rescue");
    if (to_rescue && s_cfg.is_rescue) return net_reply_error(req, 400, "bad_slot", "恢复固件不能改写自己");
    if (s_pending) return net_reply_error(req, 409, "pending", "当前内核待确认，先确认或回滚");
    if (s_busy) return net_reply_error(req, 409, "busy", "正在写入");
    s_busy = true;

    const esp_partition_t *final = to_rescue ? part_factory() : pick_kernel_target();
    // 写恢复固件时先写进另一个内核槽，验签通过再拷进 factory，免得写坏恢复固件
    const esp_partition_t *staging = to_rescue ? esp_ota_get_next_update_partition(NULL) : final;
    if (!final || !staging || staging == s_running) return fail(req, 500, "no_slot", "找不到目标分区");
    const char *project = to_rescue ? PROJECT_RESCUE : PROJECT_KERNEL;

    net_body_t *b;
    if (net_body_begin(req, final->size, &b) != ESP_OK) {  // 已回复
        s_busy = false;
        return ESP_OK;
    }
    size_t total = net_body_length(b);
    if (total < sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t) + sizeof(esp_app_desc_t)) {
        net_body_end(b);
        return fail(req, 400, "bad_image", "镜像太小");
    }
    uint8_t *buf = malloc(CHUNK);
    if (!buf) {
        net_body_end(b);
        return fail(req, 500, "no_memory", "");
    }

    // 头一块：核镜像头与 project_name
    const size_t need = sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t) + sizeof(esp_app_desc_t);
    size_t have = 0;
    while (have < need) {
        int n = net_body_read(b, buf + have, CHUNK - have);
        if (n <= 0) break;
        have += n;
    }
    const esp_image_header_t *ih = (const esp_image_header_t *)buf;
    const esp_app_desc_t *desc = (const esp_app_desc_t *)(buf + sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t));
    if (have < need || ih->magic != ESP_IMAGE_HEADER_MAGIC || desc->magic_word != ESP_APP_DESC_MAGIC_WORD) {
        free(buf);
        net_body_end(b);
        return fail(req, 400, "bad_image", "不是应用镜像");
    }
    if (strncmp(desc->project_name, project, sizeof(desc->project_name)) != 0) {
        char msg[64];
        snprintf(msg, sizeof(msg), "要 %s，收到 %.32s", project, desc->project_name);
        free(buf);
        net_body_end(b);
        return fail(req, 400, "wrong_project", msg);
    }
    char new_build[17], new_ver[33];
    hex16(desc->app_elf_sha256, new_build);
    strncpy(new_ver, desc->version, sizeof(new_ver) - 1);
    new_ver[sizeof(new_ver) - 1] = 0;

    esp_ota_handle_t h;
    esp_err_t err = esp_ota_begin(staging, OTA_WITH_SEQUENTIAL_WRITES, &h);
    if (err == ESP_OK && to_rescue) err = esp_ota_set_final_partition(h, final, true);
    if (err != ESP_OK) {
        free(buf);
        net_body_end(b);
        return fail(req, 500, "ota_begin", esp_err_to_name(err));
    }
    ESP_LOGI(TAG, "receiving %s %s (%u bytes) -> %s", project, new_build, (unsigned)total, final->label);
    status_set(STATUS_OTA_RECEIVING, 0, final->label);

    size_t done = 0;
    int pct = 0;
    bool io_ok = true;
    size_t n = have;
    for (;;) {
        if (n) {
            if (esp_ota_write(h, buf, n) != ESP_OK) { io_ok = false; break; }
            done += n;
            int p = (int)(done * 100 / total);
            if (p != pct) { pct = p; status_set(STATUS_OTA_RECEIVING, pct, final->label); }
        }
        if (done >= total) break;
        int r = net_body_read(b, buf, CHUNK);
        if (r <= 0) { io_ok = false; break; }
        n = r;
    }
    free(buf);
    err = net_body_end(b);
    if (!io_ok || err != ESP_OK) {
        esp_ota_abort(h);
        if (err == ESP_ERR_INVALID_CRC) return fail(req, 400, "body_mismatch", "请求体哈希不符");
        return fail(req, 400, "bad_body", io_ok ? "请求体不完整" : "写入失败");
    }
    err = esp_ota_end(h);  // 校验 + 验签（写恢复固件时还会拷进 factory）
    if (err != ESP_OK) {
        uint8_t k[32];
        if (s_key_ok && image_key_digest(staging, k) && memcmp(k, s_key, sizeof(k)) != 0) {
            char dev[17], img[17], msg[112];
            hex16(s_key, dev);
            hex16(k, img);
            snprintf(msg, sizeof(msg), "设备认签名密钥 %.8s…，镜像是 %.8s… 签的；换钥要经 USB 重刷", dev, img);
            return fail(req, 400, "wrong_key", msg);
        }
        if (to_rescue) {  // 验签通过、拷进 factory 时失败：factory 已不完整
            esp_partition_pos_t pos = {.offset = final->address, .size = final->size};
            esp_image_metadata_t md;
            if (esp_image_verify(ESP_IMAGE_VERIFY_SILENT, &pos, &md) != ESP_OK) {
                // 记进 /v1/info 的 ota.last：之后查也看得出恢复固件是坏的（rescue 槽同时显示 invalid）
                last_set("copy_failed", new_build, "rescue");
                return fail(req, 500, "copy_failed",
                            "恢复固件已损坏：镜像验过了，拷进恢复固件分区时失败。内核照常运行；"
                            "再 stick deploy rescue 一次，还不行就经 USB 重刷（官网「只更新固件」或 stick usb-flash）");
            }
        }
        return fail(req, 400, "bad_image", esp_err_to_name(err));
    }

    if (to_rescue) {
        esp_partition_erase_range(staging, 0, staging->erase_size);  // 中转槽清空，免得被当成内核
        last_set("written", new_build, "rescue");
    } else {
        // 不经 switch_boot：入口已拒待确认，且 reboot=0 时之后还得能再切引导（switch_boot 成功后一直占着锁）
        err = boot_job(final, false, false);
        if (err == ESP_ERR_INVALID_STATE) return fail(req, 409, "busy", "正在切换引导分区");
        if (err == ESP_ERR_NO_MEM) return fail(req, 500, "no_memory", "");
        if (err != ESP_OK) return fail(req, 500, "set_boot", esp_err_to_name(err));
        kv_set(ok_key(final), NULL);
        kv_set("exp", new_build);
        kv_set("exp_slot", final->label);  // 同一构建号推两个槽时，只比构建号认不出回滚
        kv_set("rb_why", NULL);
        last_set("written", new_build, final->label);
    }
    status_clear(STATUS_OTA_RECEIVING);
    status_event(STATUS_OTA_WRITTEN, -1, final->label);
    ESP_LOGI(TAG, "written %s to %s", new_build, final->label);

    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "slot", final->label);
    cJSON_AddStringToObject(o, "version", new_ver);
    cJSON_AddStringToObject(o, "build", new_build);
    cJSON_AddBoolToObject(o, "reboot", reboot);
    err = net_reply_cjson(req, 200, o);
    s_busy = false;
    if (reboot) {
        net_set_restart_cause("ota");
        reboot_event("ota", final->label);
        restart_later(500);
    }
    return err;
}

static esp_err_t h_confirm(httpd_req_t *req)
{
    esp_err_t err = ota_confirm();
    if (err == ESP_ERR_INVALID_STATE) return net_reply_error(req, 409, "not_pending", "当前不在待确认");
    if (err != ESP_OK) return net_reply_error(req, 500, "confirm", esp_err_to_name(err));
    char buf[64];
    snprintf(buf, sizeof(buf), "{\"ok\":true,\"build\":\"%s\"}", s_build);
    return net_reply_json(req, 200, buf);
}

// cause：重启原因（/v1/boot 是 switch，/v1/ota/rollback 是 rollback）
static esp_err_t switch_and_reply(httpd_req_t *req, const esp_partition_t *p, const char *cause)
{
    esp_err_t err = switch_boot(p, false);  // 设好引导、放弃待确认；回复后再重启
    if (err == ESP_ERR_INVALID_STATE) return net_reply_error(req, 409, "busy", "正在切换引导分区，即将重启");
    if (err == ESP_ERR_NO_MEM) return net_reply_error(req, 500, "no_memory", "");
    if (err != ESP_OK) return net_reply_error(req, 500, "set_boot", "设引导分区失败");
    char buf[64];
    snprintf(buf, sizeof(buf), "{\"ok\":true,\"target\":\"%s\"}", p->label);
    err = net_reply_json(req, 200, buf);
    net_set_restart_cause(cause);
    reboot_event(cause, p->label);
    restart_later(500);
    return err;
}

static esp_err_t h_rollback(httpd_req_t *req)
{
    if (s_cfg.is_rescue || !is_kernel_slot(s_running)) return net_reply_error(req, 409, "no_fallback", "恢复固件里没有可回滚的内核");
    const esp_partition_t *other = s_running->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0 ? part_slot(1) : part_slot(0);
    if (!slot_bootable(other)) return net_reply_error(req, 409, "no_fallback", "另一个内核槽没有可用版本");
    return switch_and_reply(req, other, "rollback");
}

static esp_err_t h_boot(httpd_req_t *req)
{
    char *body;
    if (net_body_read_all(req, 256, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    const cJSON *t = cJSON_GetObjectItemCaseSensitive(j, "target");
    char target[12] = {0};
    if (cJSON_IsString(t)) strncpy(target, t->valuestring, sizeof(target) - 1);
    cJSON_Delete(j);
    if (strcmp(target, "rescue") && strcmp(target, "kernel") && strcmp(target, "kernel_a") && strcmp(target, "kernel_b")) {
        return net_reply_error(req, 400, "bad_target", "target 只能是 rescue / kernel / kernel_a / kernel_b");
    }
    const esp_partition_t *p = resolve_target(target);
    if (!p) return net_reply_error(req, 409, "no_image", "目标分区没有可用固件");
    return switch_and_reply(req, p, "switch");
}

static void add_slot(cJSON *arr, const esp_partition_t *p)
{
    if (!p) return;
    cJSON *o = cJSON_CreateObject();
    cJSON_AddStringToObject(o, "label", p->label);
    esp_app_desc_t d;
    if (image_is(p, NULL, &d)) {
        char b[17];
        hex16(d.app_elf_sha256, b);
        cJSON_AddStringToObject(o, "project", d.project_name);
        cJSON_AddStringToObject(o, "version", d.version);
        cJSON_AddStringToObject(o, "build", b);
    }
    cJSON_AddStringToObject(o, "state", state_str(p));
    cJSON_AddItemToArray(arr, o);
}

static void info_fn(cJSON *root)
{
    cJSON *o = cJSON_AddObjectToObject(root, "ota");
    cJSON_AddStringToObject(o, "running", s_running ? s_running->label : "");
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    cJSON_AddStringToObject(o, "boot", boot ? boot->label : "");
    cJSON_AddStringToObject(o, "state", s_running ? state_str(s_running) : "undefined");
    if (s_pending) cJSON_AddNumberToObject(o, "confirm_left_s", s_left);
    else cJSON_AddNullToObject(o, "confirm_left_s");
    char key[65] = "";
    if (s_key_ok) hexn(s_key, sizeof(s_key), key);
    cJSON_AddStringToObject(o, "sign_key", key);
    cJSON *slots = cJSON_AddArrayToObject(o, "slots");
    add_slot(slots, part_factory());
    add_slot(slots, part_slot(0));
    add_slot(slots, part_slot(1));
    cJSON *last = cJSON_AddObjectToObject(o, "last");
    char v[40];
    cJSON_AddStringToObject(last, "result", kv_get("last_res", v, sizeof(v)) ? v : "none");
    kv_get("last_bld", v, sizeof(v));
    cJSON_AddStringToObject(last, "build", v);
    kv_get("last_det", v, sizeof(v));
    cJSON_AddStringToObject(last, "detail", v);
}

esp_err_t ota_start(const ota_config_t *cfg)
{
    if (cfg) {
        s_cfg.is_rescue = cfg->is_rescue;
        if (cfg->confirm_timeout_s) s_cfg.confirm_timeout_s = cfg->confirm_timeout_s;
        if (cfg->crash_limit) s_cfg.crash_limit = cfg->crash_limit;
    }
    ids_init();
    s_key_ok = image_key_digest(s_running, s_key);
    if (!s_key_ok) ESP_LOGW(TAG, "读不出运行中固件的签名公钥");
    esp_err_t err = net_route(HTTP_POST, "/v1/ota", NET_AUTH_HMAC, h_ota);
    if (err != ESP_OK) return err;
    net_route(HTTP_POST, "/v1/ota/confirm", NET_AUTH_HMAC, h_confirm);
    net_route(HTTP_POST, "/v1/ota/rollback", NET_AUTH_HMAC, h_rollback);
    net_route(HTTP_POST, "/v1/boot", NET_AUTH_HMAC, h_boot);
    net_info_add(info_fn);

    if (s_cfg.is_rescue) return ESP_OK;

    esp_ota_img_states_t st;
    if (is_kernel_slot(s_running) && esp_ota_get_state_partition(s_running, &st) == ESP_OK &&
        st == ESP_OTA_IMG_PENDING_VERIFY) {
        char ok[17];
        if (kv_get(ok_key(s_running), ok, sizeof(ok)) && strcmp(ok, s_build) == 0 &&
            esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
            do_confirm("known_good");  // 这个槽里的这一版以前确认过（如从恢复固件切回）
        } else {
            s_pending = true;
            s_left = (int32_t)s_cfg.confirm_timeout_s;
            status_set(STATUS_OTA_PENDING, s_left, NULL);
            esp_timer_create_args_t a = {.callback = pending_tick, .name = "ota_pend"};
            if (esp_timer_create(&a, &s_pending_timer) == ESP_OK) esp_timer_start_periodic(s_pending_timer, 1000000);
            ESP_LOGW(TAG, "build %s pending, %lus to confirm", s_build, (unsigned long)s_cfg.confirm_timeout_s);
        }
    } else {
        remember_good();
    }
    esp_timer_create_args_t a = {.callback = stable_cb, .name = "ota_stab"};
    if (esp_timer_create(&a, &s_stable_timer) == ESP_OK) esp_timer_start_once(s_stable_timer, STABLE_MS * 1000ULL);
    return ESP_OK;
}
