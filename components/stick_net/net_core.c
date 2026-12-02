// HTTP 服务、路由、请求体、回复、/v1/info 拼装与 net_start
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_attr.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "esp_system.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_idf_version.h"
#include "mbedtls/md.h"
#include "lwip/sockets.h"
#include "stick_status.h"
#include "net_priv.h"

static const char *TAG = "net";

// 路由表放 PSRAM（每条 76 字节，72 条约 5.5 KB）；httpd 自己的处理器表（每条一个指针）仍在内部内存
#define MAX_ROUTES 72   // 12-01 内核用了 60 条
#define MAX_INFO   8

httpd_handle_t g_net_httpd;
const char *g_net_mode = "kernel";
const char *(*g_net_lang_get)(bool *chosen);
esp_err_t (*g_net_lang_set)(const char *code);

static net_route_t *s_routes;
static net_handler_t s_static;
static int s_route_count;
static net_info_fn s_info_fns[MAX_INFO];
static int s_info_count;
static char s_id[16];
static esp_timer_handle_t s_restart_timer;

const char *net_device_id(void)
{
    if (!s_id[0]) {
        uint8_t mac[6] = {0};
        esp_read_mac(mac, ESP_MAC_WIFI_STA);
        snprintf(s_id, sizeof(s_id), "stick-%02x%02x%02x", mac[3], mac[4], mac[5]);
    }
    return s_id;
}

// ---------------- 回复 ----------------

static const char *status_line(int status)
{
    switch (status) {
    case 200: return "200 OK";
    case 400: return "400 Bad Request";
    case 401: return "401 Unauthorized";
    case 403: return "403 Forbidden";
    case 404: return "404 Not Found";
    case 405: return "405 Method Not Allowed";
    case 409: return "409 Conflict";
    case 413: return "413 Payload Too Large";
    case 416: return "416 Range Not Satisfiable";
    case 503: return "503 Service Unavailable";
    case 507: return "507 Insufficient Storage";
    default:  return "500 Internal Server Error";
    }
}

esp_err_t net_reply_json(httpd_req_t *req, int status, const char *json)
{
    httpd_resp_set_status(req, status_line(status));
    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    // HEAD 的回复不能带体：带了会留在连接里，下一个回复读出来就乱了（uv 装安装包时先 HEAD 再 GET，实测报 invalid HTTP version）
    if (req->method == HTTP_HEAD) return httpd_resp_send(req, NULL, 0);
    return httpd_resp_send(req, json, HTTPD_RESP_USE_STRLEN);
}

esp_err_t net_reply_cjson(httpd_req_t *req, int status, cJSON *obj)
{
    char *s = cJSON_PrintUnformatted(obj);
    cJSON_Delete(obj);
    if (!s) return net_reply_error(req, 500, "no_memory", "JSON 生成失败");
    esp_err_t err = net_reply_json(req, status, s);
    cJSON_free(s);
    return err;
}

esp_err_t net_reply_ok(httpd_req_t *req)
{
    return net_reply_json(req, 200, "{\"ok\":true}");
}

esp_err_t net_reply_error(httpd_req_t *req, int status, const char *code, const char *message)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", false);
    cJSON_AddStringToObject(o, "error", code ? code : "error");
    cJSON_AddStringToObject(o, "message", message ? message : "");
    char *s = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    esp_err_t err;
    if (s) {
        err = net_reply_json(req, status, s);
        cJSON_free(s);
    } else {
        err = net_reply_json(req, status, "{\"ok\":false,\"error\":\"no_memory\"}");
    }
    return err;
}

// ---------------- 路由 ----------------

const net_route_t *net_route_of(httpd_req_t *req)
{
    return (const net_route_t *)req->user_ctx;
}

static esp_err_t dispatch(httpd_req_t *req)
{
    const net_route_t *r = net_route_of(req);
    if (r->auth == NET_AUTH_HMAC && net_auth_check(req) != ESP_OK) return ESP_OK;  // 已回复
    return r->handler(req);
}

esp_err_t net_route(httpd_method_t method, const char *uri, net_auth_t auth, net_handler_t handler)
{
    if (!g_net_httpd) return ESP_ERR_INVALID_STATE;
    if (!uri || !handler || strlen(uri) >= sizeof(s_routes[0].uri)) return ESP_ERR_INVALID_ARG;
    if (!s_routes || s_route_count >= MAX_ROUTES) return ESP_ERR_NO_MEM;
    net_route_t *r = &s_routes[s_route_count];
    r->method = method;
    r->auth = auth;
    r->handler = handler;
    strcpy(r->uri, uri);
    httpd_uri_t u = {.uri = r->uri, .method = method, .handler = dispatch, .user_ctx = r};
    esp_err_t err = httpd_register_uri_handler(g_net_httpd, &u);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "route %s: %s", uri, esp_err_to_name(err));
        return err;
    }
    s_route_count++;
    return ESP_OK;
}

void net_static_set(net_handler_t handler)
{
    s_static = handler;
    // 每个静态文件都走 404 处理器，httpd 会为每个请求记一行「URI not found」：压到 ERROR。
    // 代价是 405 的那行警告也看不到了（回复里照样有错误码）。
    if (handler) esp_log_level_set("httpd_uri", ESP_LOG_ERROR);
}

net_handler_t net_static_handler(void) { return s_static; }

// 接口路径：/v1、/v1/…、/v1?…、/prov/…
static bool api_path(const char *uri)
{
    if (strncmp(uri, "/prov/", 6) == 0) return true;
    return strncmp(uri, "/v1", 3) == 0 && (uri[3] == 0 || uri[3] == '/' || uri[3] == '?');
}

static esp_err_t not_found(httpd_req_t *req, httpd_err_code_t code)
{
    if (s_static && (req->method == HTTP_GET || req->method == HTTP_HEAD) && !api_path(req->uri) &&
        !net_wifi_provisioning()) return s_static(req);
    if (!api_path(req->uri) && net_portal_redirect(req, false)) return ESP_OK;   // 配网期间手机的联网探测：跳配网页
    net_reply_error(req, 404, "not_found", req->uri);
    return ESP_OK;
}

// ---------------- 请求体 ----------------

struct net_body {
    httpd_req_t *req;
    size_t total, left;
    bool check;
    uint8_t expect[32];
    mbedtls_md_context_t md;
};

esp_err_t net_body_begin(httpd_req_t *req, size_t max, net_body_t **out)
{
    *out = NULL;
    if (req->content_len > max) {
        net_reply_error(req, 413, "too_large", "请求体太大");
        return ESP_ERR_INVALID_SIZE;
    }
    net_body_t *b = calloc(1, sizeof(*b));
    if (!b) {
        net_reply_error(req, 500, "no_memory", "");
        return ESP_ERR_NO_MEM;
    }
    b->req = req;
    b->total = b->left = req->content_len;
    const net_route_t *r = net_route_of(req);
    b->check = r && r->auth == NET_AUTH_HMAC;
    if (b->check) {
        char hex[65] = {0};
        if (httpd_req_get_hdr_value_str(req, "X-Stick-Sha256", hex, sizeof(hex)) != ESP_OK ||
            !net_unhex(hex, b->expect, 32)) {
            free(b);
            net_reply_error(req, 401, "auth_required", "缺少 X-Stick-Sha256");
            return ESP_ERR_INVALID_ARG;
        }
        mbedtls_md_init(&b->md);
        if (mbedtls_md_setup(&b->md, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 0) != 0 ||
            mbedtls_md_starts(&b->md) != 0) {
            mbedtls_md_free(&b->md);
            free(b);
            net_reply_error(req, 500, "crypto", "");
            return ESP_FAIL;
        }
    }
    *out = b;
    return ESP_OK;
}

size_t net_body_length(const net_body_t *b)
{
    return b ? b->total : 0;
}

int net_body_read(net_body_t *b, void *buf, size_t len)
{
    if (!b) return -1;
    if (b->left == 0) return 0;
    if (len > b->left) len = b->left;
    int tries = 0;
    for (;;) {
        int n = httpd_req_recv(b->req, buf, len);
        if (n == HTTPD_SOCK_ERR_TIMEOUT && ++tries < 5) continue;
        if (n <= 0) return -1;
        b->left -= n;
        if (b->check) mbedtls_md_update(&b->md, buf, n);
        return n;
    }
}

esp_err_t net_body_end(net_body_t *b)
{
    if (!b) return ESP_ERR_INVALID_ARG;
    esp_err_t err = ESP_OK;
    if (b->left) err = ESP_ERR_INVALID_SIZE;
    if (b->check) {
        uint8_t got[32];
        mbedtls_md_finish(&b->md, got);
        mbedtls_md_free(&b->md);
        uint8_t diff = 0;
        for (int i = 0; i < 32; i++) diff |= got[i] ^ b->expect[i];
        if (diff && err == ESP_OK) err = ESP_ERR_INVALID_CRC;
    }
    free(b);
    return err;
}

esp_err_t net_body_read_all(httpd_req_t *req, size_t max, char **out, size_t *len)
{
    *out = NULL;
    if (len) *len = 0;
    net_body_t *b;
    esp_err_t err = net_body_begin(req, max, &b);
    if (err != ESP_OK) return err;
    size_t total = b->total;
    char *buf = malloc(total + 1);
    if (!buf) {
        net_body_end(b);
        net_reply_error(req, 500, "no_memory", "");
        return ESP_ERR_NO_MEM;
    }
    size_t got = 0;
    while (got < total) {
        int n = net_body_read(b, buf + got, total - got);
        if (n <= 0) break;
        got += n;
    }
    err = net_body_end(b);
    if (err != ESP_OK) {
        free(buf);
        if (err == ESP_ERR_INVALID_CRC) net_reply_error(req, 400, "body_mismatch", "请求体哈希不符");
        else net_reply_error(req, 400, "bad_body", "请求体不完整");
        return err;
    }
    buf[total] = 0;
    *out = buf;
    if (len) *len = total;
    return ESP_OK;
}

// ---------------- /v1/info ----------------

esp_err_t net_info_add(net_info_fn fn)
{
    if (!fn) return ESP_ERR_INVALID_ARG;
    if (s_info_count >= MAX_INFO) return ESP_ERR_NO_MEM;
    s_info_fns[s_info_count++] = fn;
    return ESP_OK;
}

const char *net_reset_reason(void)
{
    switch (esp_reset_reason()) {
    case ESP_RST_POWERON:   return "poweron";
    case ESP_RST_SW:        return "sw";
    case ESP_RST_PANIC:     return "panic";
    case ESP_RST_INT_WDT:   return "int_wdt";
    case ESP_RST_TASK_WDT:  return "task_wdt";
    case ESP_RST_WDT:       return "wdt";
    case ESP_RST_BROWNOUT:  return "brownout";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    default:                return "other";
    }
}

// ---------------- 重启原因 ----------------
// RTC 不掉电内存里一条记录：软件重启、崩溃、看门狗复位后还在；断电后是随机值，靠魔数与校验认出来。
// 开机时（全局构造，早于 app_main）读出来存进 s_prev，并把 RTC 里那条作废：这次开机没人记新原因就不会带到下一次。

#define CAUSE_MAGIC 0x52535443u   // "RSTC"

typedef struct {
    uint32_t magic;
    char cause[16];               // 以 0 结尾，最长 NET_RESTART_CAUSE_MAX
    uint32_t check;
} cause_rec_t;

static RTC_NOINIT_ATTR cause_rec_t s_rtc_cause;
static portMUX_TYPE s_cause_mux = portMUX_INITIALIZER_UNLOCKED;
static char s_prev[16];           // 上一次开机记下的（读出时已核过）
static char s_pending[16];        // 这次开机记下的；空 = 没记过
static int64_t s_pending_us;      // 记下的时刻（开机后微秒）
static bool s_cause_loaded;
#define CAUSE_FRESH_US (5 * 1000 * 1000LL)   // 记下后这么久内算「正要重启」；过了说明那次没重启成

static uint32_t cause_sum(const cause_rec_t *r)
{
    uint32_t h = 2166136261u ^ r->magic;   // FNV-1a
    for (size_t i = 0; i < sizeof(r->cause); i++) h = (h ^ (uint8_t)r->cause[i]) * 16777619u;
    return h;
}

static bool cause_ok(const char *c)
{
    if (!c) return false;
    size_t n = 0;
    for (; c[n]; n++) {
        if (n >= NET_RESTART_CAUSE_MAX) return false;
        if (!((c[n] >= 'a' && c[n] <= 'z') || c[n] == '_')) return false;
    }
    return n > 0;
}

static void cause_load_locked(void)
{
    if (s_cause_loaded) return;
    s_cause_loaded = true;
    cause_rec_t r = s_rtc_cause;
    const bool sum_ok = r.magic == CAUSE_MAGIC && r.check == cause_sum(&r);
    r.cause[sizeof(r.cause) - 1] = 0;
    if (sum_ok && cause_ok(r.cause)) memcpy(s_prev, r.cause, sizeof(s_prev));
    s_rtc_cause.magic = 0;
    s_rtc_cause.check = 0;
}

static void cause_load(void)
{
    portENTER_CRITICAL(&s_cause_mux);
    cause_load_locked();
    portEXIT_CRITICAL(&s_cause_mux);
}

// 开机就读（全局构造，单核、调度器还没起，不用上锁）：哪怕这次开机在 net_start 之前就崩了，
// 上一次的记录也不会留到下一次
__attribute__((constructor)) static void cause_boot(void) { cause_load_locked(); }

// 记下后 5 秒还活着 = 那次没重启成（切分区失败等）：作废，免得之后真崩溃时被认成这个原因
static esp_timer_handle_t s_cause_timer;

static void cause_expire(void *arg)
{
    portENTER_CRITICAL(&s_cause_mux);
    memset(&s_rtc_cause, 0, sizeof(s_rtc_cause));
    s_pending[0] = 0;
    portEXIT_CRITICAL(&s_cause_mux);
    ESP_LOGW(TAG, "记下重启原因后 5 秒没有重启，作废");
}

void net_set_restart_cause(const char *cause)
{
    cause_load();
    if (!cause_ok(cause)) {
        ESP_LOGW(TAG, "重启原因不合规，忽略：%.16s", cause ? cause : "(null)");
        return;
    }
    portENTER_CRITICAL(&s_cause_mux);
    memset(&s_rtc_cause, 0, sizeof(s_rtc_cause));
    strcpy(s_rtc_cause.cause, cause);              // cause_ok 已保证 ≤ 12 字符
    s_rtc_cause.magic = CAUSE_MAGIC;
    s_rtc_cause.check = cause_sum(&s_rtc_cause);
    memcpy(s_pending, s_rtc_cause.cause, sizeof(s_pending));
    s_pending_us = esp_timer_get_time();
    portEXIT_CRITICAL(&s_cause_mux);
    if (!s_cause_timer) {
        esp_timer_create_args_t a = {.callback = cause_expire, .name = "rst_cause"};
        if (esp_timer_create(&a, &s_cause_timer) != ESP_OK) s_cause_timer = NULL;
    }
    if (s_cause_timer) {
        esp_timer_stop(s_cause_timer);
        esp_timer_start_once(s_cause_timer, CAUSE_FRESH_US);
    }
    ESP_LOGW(TAG, "将重启，原因 %s", cause);
}

const char *net_restart_cause_pending(void)
{
    if (!s_pending[0] || esp_timer_get_time() - s_pending_us > CAUSE_FRESH_US) return NULL;
    return s_pending;
}

const char *net_restart_cause(void)
{
    cause_load();
    if (!s_prev[0]) return NULL;
    switch (esp_reset_reason()) {      // 断电、欠压等复位后的记录不可信（RTC 内存可能是残留）
    case ESP_RST_SW:
    case ESP_RST_PANIC:
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:
        return s_prev;
    default:
        return NULL;
    }
}

const char *net_boot_reason_full(char *buf, size_t len)
{
    if (!buf || !len) return "";
    const char *c = net_restart_cause();
    strlcpy(buf, net_reset_reason(), len);
    if (c) {
        strlcat(buf, "_", len);
        strlcat(buf, c, len);
    }
    return buf;
}

static esp_err_t h_info(httpd_req_t *req)
{
    const esp_app_desc_t *d = esp_app_get_description();
    char build[17];
    esp_app_get_elf_sha256(build, sizeof(build));
    cJSON *root = cJSON_CreateObject();
    cJSON_AddBoolToObject(root, "ok", true);
    cJSON_AddNumberToObject(root, "api", 1);
    cJSON_AddStringToObject(root, "id", net_device_id());
    cJSON_AddStringToObject(root, "mode", g_net_mode);
    if (g_net_lang_get) cJSON_AddStringToObject(root, "lang", g_net_lang_get(NULL));
    cJSON *fw = cJSON_AddObjectToObject(root, "fw");
    cJSON_AddStringToObject(fw, "project", d->project_name);
    cJSON_AddStringToObject(fw, "version", d->version);
    cJSON_AddStringToObject(fw, "build", build);
    cJSON_AddStringToObject(fw, "idf", d->idf_ver);
    char date[40];
    snprintf(date, sizeof(date), "%s %s", d->date, d->time);
    cJSON_AddStringToObject(fw, "date", date);
    cJSON_AddNumberToObject(root, "uptime_ms", (double)(esp_timer_get_time() / 1000));
    cJSON_AddStringToObject(root, "reset_reason", net_reset_reason());
    const char *cause = net_restart_cause();
    if (cause) cJSON_AddStringToObject(root, "restart_cause", cause);
    else cJSON_AddNullToObject(root, "restart_cause");
    cJSON *heap = cJSON_AddObjectToObject(root, "heap");
    cJSON_AddNumberToObject(heap, "internal_free", heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(heap, "internal_min", heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    cJSON_AddNumberToObject(heap, "psram_free", heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    cJSON *wifi = cJSON_AddObjectToObject(root, "wifi");
    net_wifi_info(wifi);
    cJSON_AddBoolToObject(root, "paired", net_has_key());
    for (int i = 0; i < s_info_count; i++) s_info_fns[i](root);
    return net_reply_cjson(req, 200, root);
}

// ---------------- 重启 ----------------

static void restart_cb(void *arg)
{
    esp_restart();
}

void net_schedule_restart(uint32_t delay_ms)
{
    // 调用方（/v1/reboot）没记原因就记 net
    if (!net_restart_cause_pending()) net_set_restart_cause("net");
    if (!s_restart_timer) {
        esp_timer_create_args_t a = {.callback = restart_cb, .name = "net_rst"};
        if (esp_timer_create(&a, &s_restart_timer) != ESP_OK) esp_restart();
    }
    esp_timer_stop(s_restart_timer);
    esp_timer_start_once(s_restart_timer, (uint64_t)delay_ms * 1000);
}

// ---------------- 启动 ----------------

// httpd 把回复头和正文分两次 send：开着 Nagle 时正文要等主机 ACK 头那段，
// 碰上 Windows 延迟 ACK，每个请求白等约 50 ms。
static esp_err_t on_open(httpd_handle_t hd, int fd)
{
    int one = 1;
    if (setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one)) != 0)
        ESP_LOGW(TAG, "TCP_NODELAY fd %d: errno %d", fd, errno);
    return ESP_OK;
}

esp_err_t net_start(const net_config_t *cfg)
{
    if (g_net_httpd) return ESP_ERR_INVALID_STATE;
    if (cfg && cfg->mode) g_net_mode = cfg->mode;
    if (cfg) { g_net_lang_get = cfg->lang_get; g_net_lang_set = cfg->lang_set; }
    net_device_id();
    ESP_ERROR_CHECK_WITHOUT_ABORT(net_auth_init());
    s_routes = heap_caps_calloc(MAX_ROUTES, sizeof(net_route_t), MALLOC_CAP_SPIRAM);
    if (!s_routes) s_routes = calloc(MAX_ROUTES, sizeof(net_route_t));
    if (!s_routes) return ESP_ERR_NO_MEM;

    httpd_config_t hc = HTTPD_DEFAULT_CONFIG();
    hc.max_uri_handlers = MAX_ROUTES + 8;
    hc.uri_match_fn = httpd_uri_match_wildcard;
    hc.stack_size = 8192;
    hc.lru_purge_enable = true;
    hc.recv_wait_timeout = 10;
    hc.send_wait_timeout = 10;
    hc.core_id = 0;
    hc.open_fn = on_open;
    esp_err_t err = httpd_start(&g_net_httpd, &hc);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "httpd_start: %s", esp_err_to_name(err));
        return err;
    }
    httpd_register_err_handler(g_net_httpd, HTTPD_404_NOT_FOUND, not_found);

    net_route(HTTP_GET, "/v1/info", NET_AUTH_OPEN, h_info);
    net_api_routes();
    net_prov_routes();

    err = net_wifi_start(cfg && cfg->sta_timeout_s ? cfg->sta_timeout_s : 60);
    if (err != ESP_OK) return err;
    err = net_mdns_start();
    if (err != ESP_OK) ESP_LOGW(TAG, "mdns: %s", esp_err_to_name(err));
    ESP_LOGI(TAG, "started: id=%s mode=%s", net_device_id(), g_net_mode);
    return ESP_OK;
}
