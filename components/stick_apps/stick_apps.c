// 存储区挂载、LVGL 盘符、完整字库、校时（时区见 apps_time.c）、应用清单、自启动、/v1/info 的 apps 段（docs/interfaces.md 第 9 节）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <time.h>
#include <sys/stat.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_heap_caps.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_littlefs.h"
#include "nvs.h"
#include "lvgl.h"
#include "sdkconfig.h"
#include "stick_board.h"
#include "stick_display.h"
#include "stick_lua.h"
#include "stick_net.h"
#include "stick_status.h"
#include "stick_ui.h"
#include "stick_apps.h"
#include "apps_priv.h"

static const char *TAG = "apps";

#define NVS_NS            "apps"
#define NVS_AUTO          "auto"
#define NVS_FAILS         "fails"   // 自启动连续失败次数（启动前先加一，平稳 10 秒清零）
#define AUTO_DELAY_MS     3000
#define AUTO_WATCH_MS     10000
#define AUTO_FAIL_LIMIT   3
#define MANIFEST_MAX      4096
#define FS_LETTER         'S'

static bool s_mounted;
static volatile bool s_time_synced;
// 完整字库按字号阶梯各建一个 tiny_ttf 字体；缓存字形数：小字号常用字多，大字号单个字形大
#define FONT_COUNT 4
static const int FONT_SIZES[FONT_COUNT] = {UI_FONT_SMALL, UI_FONT_BODY, UI_FONT_TITLE, UI_FONT_HUGE};
static const int FONT_CACHE[FONT_COUNT] = {256, 256, 128, 64};
static lv_font_t *s_fonts[FONT_COUNT];

bool apps_mounted(void) { return s_mounted; }
bool apps_time_synced(void) { return s_time_synced; }

int apps_fonts_loaded(int *sizes, int max)
{
    int n = 0;
    for (int i = 0; i < FONT_COUNT && n < max; i++) {
        if (s_fonts[i]) sizes[n++] = FONT_SIZES[i];
    }
    return n;
}

// ---------------- 应用编号与清单 ----------------

bool apps_id_valid(const char *id, bool allow_tmp)
{
    if (!id) return false;
    size_t n = strlen(id);
    if (n < 1 || n > 24) return false;
    if (id[0] == '_' && !allow_tmp) return false;
    for (size_t i = 0; i < n; i++) {
        char c = id[i];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-')) return false;
    }
    return true;
}

// 入口文件名：[A-Za-z0-9_.-]{1,32}，不以 . 开头，以 .lua 结尾
static bool main_name_valid(const char *s)
{
    size_t n = strlen(s);
    if (n < 5 || n > 32 || s[0] == '.') return false;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.')) return false;
    }
    return strcmp(s + n - 4, ".lua") == 0;
}

// 校验并补默认值：name 省略 = id，version 省略 = ""，main 省略 = main.lua，perms 省略 = []
static bool manifest_check(cJSON *j, const char *id)
{
    if (!cJSON_IsObject(j)) return false;
    const cJSON *jid = cJSON_GetObjectItemCaseSensitive(j, "id");
    if (!cJSON_IsString(jid) || strcmp(jid->valuestring, id) != 0) return false;

    const cJSON *name = cJSON_GetObjectItemCaseSensitive(j, "name");
    if (!name) cJSON_AddStringToObject(j, "name", id);
    else if (!cJSON_IsString(name) || strlen(name->valuestring) > 64) return false;

    const cJSON *ver = cJSON_GetObjectItemCaseSensitive(j, "version");
    if (!ver) cJSON_AddStringToObject(j, "version", "");
    else if (!cJSON_IsString(ver) || strlen(ver->valuestring) > 32) return false;

    const cJSON *main = cJSON_GetObjectItemCaseSensitive(j, "main");
    if (!main) cJSON_AddStringToObject(j, "main", "main.lua");
    else if (!cJSON_IsString(main) || !main_name_valid(main->valuestring)) return false;

    const cJSON *perms = cJSON_GetObjectItemCaseSensitive(j, "perms");
    if (!perms) {
        cJSON_AddArrayToObject(j, "perms");
    } else {
        if (!cJSON_IsArray(perms)) return false;
        const cJSON *p;
        cJSON_ArrayForEach(p, perms) {
            if (!cJSON_IsString(p) || strcmp(p->valuestring, "hid") != 0) return false;  // 目前只有 hid
        }
    }
    return true;
}

esp_err_t apps_manifest(const char *id, cJSON **out)
{
    if (out) *out = NULL;
    if (!apps_id_valid(id, true)) return ESP_ERR_INVALID_ARG;
    char path[APPS_FULL_MAX];
    snprintf(path, sizeof(path), BOARD_FS_ROOT "/apps/%s", id);
    if (!apps_is_dir(path)) return ESP_ERR_NOT_FOUND;
    strlcat(path, "/manifest.json", sizeof(path));
    FILE *f = fopen(path, "rb");
    if (!f) return ESP_ERR_INVALID_ARG;  // 目录在、清单没有：算清单坏
    char *buf = malloc(MANIFEST_MAX + 1);
    if (!buf) {
        fclose(f);
        return ESP_ERR_NO_MEM;
    }
    size_t n = fread(buf, 1, MANIFEST_MAX + 1, f);
    fclose(f);
    if (n > MANIFEST_MAX) {
        free(buf);
        return ESP_ERR_INVALID_ARG;
    }
    buf[n] = 0;
    cJSON *j = cJSON_Parse(buf);
    free(buf);
    if (!manifest_check(j, id)) {
        cJSON_Delete(j);
        return ESP_ERR_INVALID_ARG;
    }
    if (out) *out = j;
    else cJSON_Delete(j);
    return ESP_OK;
}

// ---------------- 自启动 ----------------

bool apps_auto_get(char *out, size_t len)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return false;
    size_t n = len;
    esp_err_t err = nvs_get_str(h, NVS_AUTO, out, &n);
    nvs_close(h);
    return err == ESP_OK && out[0];
}

static uint8_t fails_get(void)
{
    nvs_handle_t h;
    uint8_t v = 0;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return 0;
    nvs_get_u8(h, NVS_FAILS, &v);
    nvs_close(h);
    return v;
}

static void fails_set(uint8_t v)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK) return;
    nvs_set_u8(h, NVS_FAILS, v);
    nvs_commit(h);
    nvs_close(h);
}

esp_err_t apps_auto_set(const char *id)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    if (id) err = nvs_set_str(h, NVS_AUTO, id);
    else {
        err = nvs_erase_key(h, NVS_AUTO);
        if (err == ESP_ERR_NVS_NOT_FOUND) err = ESP_OK;
    }
    if (err == ESP_OK) err = nvs_set_u8(h, NVS_FAILS, 0);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

// 从 lua_app_state_json 取 running 与 state
static void lua_state(char *running, size_t rl, char *state, size_t sl)
{
    running[0] = state[0] = 0;
    cJSON *o = cJSON_CreateObject();
    if (!o) return;
    lua_app_state_json(o);
    const cJSON *r = cJSON_GetObjectItemCaseSensitive(o, "running");
    const cJSON *s = cJSON_GetObjectItemCaseSensitive(o, "state");
    if (cJSON_IsString(r)) strlcpy(running, r->valuestring, rl);
    if (cJSON_IsString(s)) strlcpy(state, s->valuestring, sl);
    cJSON_Delete(o);
}

static void auto_cancel(const char *id, uint8_t fails)
{
    ESP_LOGE(TAG, "自启动应用 %s 连续 %u 次启动后出错，已取消自启动", id, fails);
    apps_auto_set(NULL);
    status_event(STATUS_APP_ERROR, -1, id);
}

// 开机 3 秒后启动自启动应用。失败计数在启动前先加一（启动过程中崩溃重启也算一次），
// 启动后 10 秒内 state 一直不是 error 才清零；累计到 3 次就取消自启动。
static void auto_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(AUTO_DELAY_MS));
    char id[32];
    if (!apps_auto_get(id, sizeof(id))) goto done;
    if (!apps_id_valid(id, false)) {
        ESP_LOGW(TAG, "自启动记录无效（%s），已清除", id);
        apps_auto_set(NULL);
        goto done;
    }
    uint8_t fails = fails_get();
    if (fails >= AUTO_FAIL_LIMIT) {
        auto_cancel(id, fails);
        goto done;
    }
    if (lua_app_running()) {  // 主机已在开机 3 秒内启动了别的应用
        ESP_LOGI(TAG, "已有应用在运行，跳过自启动 %s", id);
        goto done;
    }
    fails_set(++fails);
    ESP_LOGI(TAG, "自启动 %s（之前连续失败 %u 次）", id, fails - 1);
    esp_err_t err = lua_app_start(id);
    bool failed = false;
    if (err == ESP_ERR_NOT_FOUND) {
        ESP_LOGW(TAG, "自启动应用 %s 不存在，已清除自启动", id);
        apps_auto_set(NULL);
        goto done;
    } else if (err != ESP_OK) {
        failed = true;
    } else {
        char running[32], state[16];
        for (int t = 0; t < AUTO_WATCH_MS; t += 250) {
            vTaskDelay(pdMS_TO_TICKS(250));
            lua_state(running, sizeof(running), state, sizeof(state));
            if (strcmp(running, id) != 0) break;       // 被停掉或换成别的应用：不算失败
            if (strcmp(state, "error") == 0) {
                failed = true;
                break;
            }
        }
    }
    if (!failed) {
        fails_set(0);
    } else if (fails >= AUTO_FAIL_LIMIT) {
        auto_cancel(id, fails);
    } else {
        ESP_LOGW(TAG, "自启动应用 %s 启动后出错（连续第 %u 次）", id, fails);
    }
done:
    vTaskDelete(NULL);
}

// ---------------- LVGL 盘符 S:（S:/x → /fs/x） ----------------

static void *fs_open(lv_fs_drv_t *drv, const char *path, lv_fs_mode_t mode)
{
    char full[APPS_FULL_MAX + 32];
    while (*path == '/') path++;
    snprintf(full, sizeof(full), BOARD_FS_ROOT "/%s", path);
    const char *m = (mode == LV_FS_MODE_WR) ? "wb" : (mode == (LV_FS_MODE_WR | LV_FS_MODE_RD)) ? "rb+" : "rb";
    FILE *f = fopen(full, m);
    if (f) setvbuf(f, NULL, _IOFBF, 1024);
    return f;
}

static lv_fs_res_t fs_close(lv_fs_drv_t *drv, void *fp)
{
    fclose((FILE *)fp);
    return LV_FS_RES_OK;
}

static lv_fs_res_t fs_read(lv_fs_drv_t *drv, void *fp, void *buf, uint32_t btr, uint32_t *br)
{
    *br = fread(buf, 1, btr, (FILE *)fp);
    return (*br == btr || !ferror((FILE *)fp)) ? LV_FS_RES_OK : LV_FS_RES_FS_ERR;
}

static lv_fs_res_t fs_write(lv_fs_drv_t *drv, void *fp, const void *buf, uint32_t btw, uint32_t *bw)
{
    *bw = fwrite(buf, 1, btw, (FILE *)fp);
    return *bw == btw ? LV_FS_RES_OK : LV_FS_RES_FS_ERR;
}

static lv_fs_res_t fs_seek(lv_fs_drv_t *drv, void *fp, uint32_t pos, lv_fs_whence_t whence)
{
    int w = whence == LV_FS_SEEK_CUR ? SEEK_CUR : whence == LV_FS_SEEK_END ? SEEK_END : SEEK_SET;
    return fseek((FILE *)fp, (long)pos, w) == 0 ? LV_FS_RES_OK : LV_FS_RES_FS_ERR;
}

static lv_fs_res_t fs_tell(lv_fs_drv_t *drv, void *fp, uint32_t *pos)
{
    long p = ftell((FILE *)fp);
    if (p < 0) return LV_FS_RES_FS_ERR;
    *pos = (uint32_t)p;
    return LV_FS_RES_OK;
}

static lv_fs_drv_t s_drv;

static void fs_driver_register(void)
{
    lv_fs_drv_init(&s_drv);
    s_drv.letter = FS_LETTER;
    s_drv.open_cb = fs_open;
    s_drv.close_cb = fs_close;
    s_drv.read_cb = fs_read;
    s_drv.write_cb = fs_write;
    s_drv.seek_cb = fs_seek;
    s_drv.tell_cb = fs_tell;
    lv_fs_drv_register(&s_drv);
}

// ---------------- 完整字库 ----------------

#if !LV_USE_TINY_TTF
#error "完整字库要用 tiny_ttf：sdkconfig 设 CONFIG_LV_USE_TINY_TTF=y"
#endif

#define FONT_FILE BOARD_FS_ROOT "/fonts/cjk.ttf"

// 整个文件读进 PSRAM：tiny_ttf 渲染时随机读轮廓，经 littlefs 逐块读太慢
static void *read_whole(const char *path, size_t *len)
{
    FILE *fp = fopen(path, "rb");
    if (!fp) return NULL;
    fseek(fp, 0, SEEK_END);
    long n = ftell(fp);
    fseek(fp, 0, SEEK_SET);
    void *buf = n > 0 ? heap_caps_malloc((size_t)n, MALLOC_CAP_SPIRAM) : NULL;
    if (buf && fread(buf, 1, (size_t)n, fp) != (size_t)n) {
        free(buf);
        buf = NULL;
    }
    fclose(fp);
    *len = buf ? (size_t)n : 0;
    return buf;
}

// 一份 TTF 建四档字体。文件数据一直留在 PSRAM：tiny_ttf 只引用不拷贝，字体在用就不能释放
static void fonts_load(void)
{
    if (!apps_exists(FONT_FILE)) {
        ESP_LOGI(TAG, "没有完整字库 %s，只用内置子集（用 stick fonts push 推）", FONT_FILE);
        return;
    }
    const int64_t t0 = esp_timer_get_time();
    size_t len = 0;
    void *ttf = read_whole(FONT_FILE, &len);
    if (!ttf) {
        ESP_LOGW(TAG, "字库 %s 读取失败（PSRAM 不够或读文件出错）", FONT_FILE);
        return;
    }
    const size_t ps0 = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
    int ok = 0;
    display_lock(0);  // tiny_ttf 建字体用 lv_malloc 与 LVGL 缓存，LVGL 不是线程安全的
    for (int i = 0; i < FONT_COUNT; i++) {
        lv_font_t *f = lv_tiny_ttf_create_data_ex(ttf, len, FONT_SIZES[i], LV_FONT_KERNING_NONE, FONT_CACHE[i]);
        if (!f) continue;
        ui_font_register(FONT_SIZES[i], f);
        s_fonts[i] = f;
        ok++;
    }
    display_unlock();
    if (!ok) {
        ESP_LOGW(TAG, "字库 %s 解析失败（文件损坏？），只用内置子集", FONT_FILE);
        free(ttf);
        return;
    }
    ESP_LOGI(TAG, "字库已载入 %d 档：文件 %u 字节，%lld ms，字体结构 PSRAM %u 字节", ok, (unsigned)len,
             (long long)((esp_timer_get_time() - t0) / 1000),
             (unsigned)(ps0 - heap_caps_get_free_size(MALLOC_CAP_SPIRAM)));
}

// 后台载入，不拖慢开机：载入前缺的字显示方框，载入后已有标签自动重排
static void fonts_task(void *arg)
{
    fonts_load();
    vTaskDelete(NULL);
}

// ---------------- 校时 ----------------

static void time_synced_cb(struct timeval *tv)
{
    if (!s_time_synced) ESP_LOGI(TAG, "已校时");
    s_time_synced = true;
}

static void sntp_begin(void)
{
    apps_tz_load();
    if (esp_netif_init() != ESP_OK) {  // 已初始化时直接返回 ESP_OK
        ESP_LOGW(TAG, "esp_netif_init 失败，不校时");
        return;
    }
#if CONFIG_LWIP_SNTP_MAX_SERVERS >= 2
    esp_sntp_config_t cfg = ESP_NETIF_SNTP_DEFAULT_CONFIG_MULTIPLE(2, ESP_SNTP_SERVER_LIST("ntp.aliyun.com", "pool.ntp.org"));
#else
    esp_sntp_config_t cfg = ESP_NETIF_SNTP_DEFAULT_CONFIG("ntp.aliyun.com");
#endif
    cfg.wait_for_sync = false;
    cfg.sync_cb = time_synced_cb;
    esp_err_t err = esp_netif_sntp_init(&cfg);
    if (err != ESP_OK) ESP_LOGW(TAG, "SNTP 启动失败：%s", esp_err_to_name(err));
}

// ---------------- 挂载 ----------------

static esp_err_t mount(void)
{
    esp_vfs_littlefs_conf_t conf = {
        .base_path = BOARD_FS_ROOT,
        .partition_label = BOARD_FS_PARTITION,
        .format_if_mount_failed = false,
    };
    esp_err_t err = esp_vfs_littlefs_register(&conf);
    if (err == ESP_FAIL) {
        // 第一次用或文件系统损坏：格式化后重挂（挂载失败时组件已自行清理，可直接重来）
        ESP_LOGW(TAG, "存储区挂不上，格式化");
        conf.format_if_mount_failed = true;
        err = esp_vfs_littlefs_register(&conf);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "存储区挂载失败：%s", esp_err_to_name(err));
        return err;
    }
    size_t total = 0, used = 0;
    esp_littlefs_info(BOARD_FS_PARTITION, &total, &used);
    ESP_LOGI(TAG, "存储区已挂载 %s：已用 %u / %u 字节", BOARD_FS_ROOT, (unsigned)used, (unsigned)total);
    return ESP_OK;
}

// 存储区用量缓存：esp_littlefs_info 要遍历整个文件系统（2 MB 字库在里面时约 30 ms），/v1/info 每次都要。
// 经 HTTP 写、删时作废（apps_fs_dirty）；Lua 应用的 kv / fs 写入不经这里，靠 USAGE_TTL_US 兜底。
// 只在 httpd 任务里调用，不加锁。
#define USAGE_TTL_US (10 * 1000 * 1000)
static size_t s_usage_total, s_usage_used;
static int64_t s_usage_at;
static bool s_usage_valid;

void apps_fs_dirty(void)
{
    s_usage_valid = false;
    apps_www_dirty();
}

void apps_fs_usage(size_t *total, size_t *used)
{
    *total = *used = 0;
    if (!s_mounted) return;
    const int64_t now = esp_timer_get_time();
    if (!s_usage_valid || now - s_usage_at > USAGE_TTL_US) {
        size_t t = 0, u = 0;
        if (esp_littlefs_info(BOARD_FS_PARTITION, &t, &u) != ESP_OK) return;
        s_usage_total = t;
        s_usage_used = u;
        s_usage_at = now;
        s_usage_valid = true;
    }
    *total = s_usage_total;
    *used = s_usage_used;
}

esp_err_t apps_init(void)
{
    sntp_begin();
    if (!display_lock(0)) return ESP_ERR_TIMEOUT;
    fs_driver_register();
    display_unlock();

    esp_err_t err = mount();
    if (err != ESP_OK) return err;
    s_mounted = true;
    static const char *const DIRS[] = {BOARD_FS_ROOT "/apps", BOARD_FS_ROOT "/data", BOARD_FS_ROOT "/fonts"};
    for (int i = 0; i < 3; i++) {
        if (apps_mkdirs(DIRS[i]) != ESP_OK) ESP_LOGW(TAG, "建目录失败：%s", DIRS[i]);
    }
    xTaskCreatePinnedToCore(fonts_task, "fonts", 4096, NULL, 2, NULL, 0);
    return ESP_OK;
}

// ---------------- /v1/info ----------------

static void info_fn(cJSON *root)
{
    cJSON *o = cJSON_AddObjectToObject(root, "apps");
    char running[32], state[16], id[32];
    lua_state(running, sizeof(running), state, sizeof(state));
    if (running[0]) cJSON_AddStringToObject(o, "running", running);
    else cJSON_AddNullToObject(o, "running");
    cJSON_AddStringToObject(o, "state", state[0] ? state : "stopped");
    if (apps_auto_get(id, sizeof(id))) cJSON_AddStringToObject(o, "auto", id);
    else cJSON_AddNullToObject(o, "auto");
    size_t total, used;
    apps_fs_usage(&total, &used);
    cJSON_AddNumberToObject(o, "fs_used", used);
    cJSON_AddNumberToObject(o, "fs_total", total);
    int sizes[FONT_COUNT];
    int n = apps_fonts_loaded(sizes, FONT_COUNT);
    cJSON *fonts = cJSON_AddArrayToObject(o, "fonts");
    for (int i = 0; i < n; i++) cJSON_AddItemToArray(fonts, cJSON_CreateNumber(sizes[i]));
    cJSON_AddBoolToObject(o, "time_synced", s_time_synced);
    apps_www_info(root);
}

esp_err_t apps_start(void)
{
    apps_api_routes();
    apps_fs_routes();
    apps_ui_routes();
    apps_time_routes();
    apps_display_routes();
    apps_monitor_routes();
    apps_preview_routes();
    apps_www_start();
    esp_err_t err = net_info_add(info_fn);
    if (err != ESP_OK) ESP_LOGW(TAG, "net_info_add：%s", esp_err_to_name(err));
    char id[32];
    if (s_mounted && apps_auto_get(id, sizeof(id))) {
        if (xTaskCreate(auto_task, "apps_auto", 4096, NULL, 3, NULL) != pdPASS) return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}
