// 按 BOOT 配对（docs/interfaces.md 第 3 节）：浏览器、新电脑上的 Agent 经 Wi-Fi 申请，
// 人在设备上单击 BOOT 允许、双击拒绝（按键在 stick_core 的系统过滤里接到 net_pair_answer）。
// 同一时间只有一个请求；允许后第一次查询给出配对密钥，之后这个 id 作废。
// 只在内核：恢复固件不调 net_pair_start，路由与处理函数链接时整个丢掉（恢复固件分区按 64 KB 对齐，几乎没余量）。
#include <ctype.h>
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "stick_status.h"
#include "net_priv.h"

static const char *TAG = "net_pair";

#define PAIR_WAIT_MS  30000   // 等人按键
#define PAIR_KEEP_MS  30000   // 有结论（允许 / 拒绝 / 过期）后结果再留多久，之后 id 作废
#define PAIR_NAME_MAX 32      // 字节
#define PAIR_COOL_EXPIRE_MS 15000    // 过期后多久才收下一个请求
#define PAIR_COOL_DENY_MS   60000    // 拒绝后多久才收下一个请求；连着拒绝每次加倍，最多 8 倍

typedef enum { PS_NONE, PS_WAITING, PS_APPROVED, PS_DENIED, PS_EXPIRED } pair_state_t;
static const char *const STATE_NAMES[] = {"none", "waiting", "approved", "denied", "expired"};

static struct {
    uint8_t state;
    char    id[17];
    char    name[PAIR_NAME_MAX + 1];   // 请求方名字：配对页与「已配对」提示条用
    int64_t until_ms;   // WAITING：过期时刻；其它：结果作废时刻
    int64_t cool_until_ms;   // 冷却：这之前不收新请求（防止有人不停申请，让配对页一直挂着等人顺手一按）
    uint8_t denies;          // 连着拒绝几次（允许后清零）
} s_pair;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static esp_timer_handle_t s_timer;

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }

// 锁内：按时间推进。返回 true = 刚从 WAITING 变成过期（调用方在锁外清屏）
static bool tick_locked(int64_t now, bool force_expire)
{
    if (s_pair.state == PS_WAITING && (force_expire || now >= s_pair.until_ms)) {
        s_pair.state = PS_EXPIRED;
        s_pair.until_ms = now + PAIR_KEEP_MS;
        s_pair.cool_until_ms = now + PAIR_COOL_EXPIRE_MS;
        return true;
    }
    if (s_pair.state != PS_NONE && s_pair.state != PS_WAITING && now >= s_pair.until_ms) {
        s_pair.state = PS_NONE;
        s_pair.id[0] = 0;
    }
    return false;
}

static void expired(void)
{
    status_clear(STATUS_PAIRING);
    ESP_LOGI(TAG, "配对请求过期");
}

static void timer_cb(void *arg)
{
    (void)arg;
    portENTER_CRITICAL(&s_mux);
    const bool exp = tick_locked(now_ms(), true);   // 只为当前在等的请求开着
    portEXIT_CRITICAL(&s_mux);
    if (exp) expired();
}

bool net_pair_answer(bool allow)
{
    portENTER_CRITICAL(&s_mux);
    const int64_t now = now_ms();
    const bool exp = tick_locked(now, false);
    const bool took = s_pair.state == PS_WAITING;
    if (took) {
        s_pair.state = allow ? PS_APPROVED : PS_DENIED;
        s_pair.until_ms = now + PAIR_KEEP_MS;
        if (allow) {
            s_pair.denies = 0;
        } else {
            s_pair.cool_until_ms = now + ((int64_t)PAIR_COOL_DENY_MS << s_pair.denies);
            if (s_pair.denies < 3) s_pair.denies++;
        }
    }
    char name[PAIR_NAME_MAX + 1];
    memcpy(name, s_pair.name, sizeof(name));
    portEXIT_CRITICAL(&s_mux);
    if (exp) expired();
    if (!took) return false;
    esp_timer_stop(s_timer);
    status_clear(STATUS_PAIRING);
    if (allow) status_event(STATUS_PAIRED, -1, name);   // 主页弹「已配对 · 名字」
    ESP_LOGI(TAG, "配对请求%s（BOOT）", allow ? "已允许" : "已拒绝");
    return true;
}

// 名字：1–32 字节、合法 UTF-8、不含控制字符（屏幕上单行显示，也进日志与 /v1/status）
static bool name_ok(const char *s)
{
    const size_t n = strlen(s);
    if (n < 1 || n > PAIR_NAME_MAX) return false;
    for (size_t i = 0; i < n;) {
        const unsigned char c = (unsigned char)s[i];
        if (c < 0x20 || c == 0x7f) return false;
        int k = c < 0x80 ? 0 : (c & 0xE0) == 0xC0 && c >= 0xC2 ? 1 : (c & 0xF0) == 0xE0 ? 2 : (c & 0xF8) == 0xF0 && c <= 0xF4 ? 3 : -1;
        if (k < 0 || i + k >= n + (k ? 0 : 1)) return false;
        uint32_t cp = k ? c & (0x3F >> k) : c;
        for (int j = 1; j <= k; j++) {
            const unsigned char d = (unsigned char)s[i + j];
            if ((d & 0xC0) != 0x80) return false;
            cp = cp << 6 | (d & 0x3F);
        }
        if ((k == 2 && (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF))) || (k == 3 && (cp < 0x10000 || cp > 0x10FFFF))) return false;
        i += k + 1;
    }
    return true;
}

// Host 头只认 IP 字面量、设备编号、编号.local（及家用路由常见的 .lan / .home / .localdomain / .home.arpa）。
// 挡住 DNS 重绑定：恶意网页把自己的域名解析到设备地址，浏览器带的 Host 是那个域名。没带 Host 的照收（浏览器总会带）
static bool host_ok(httpd_req_t *req)
{
    char host[80];
    const size_t hl = httpd_req_get_hdr_value_len(req, "Host");
    if (hl == 0) return true;
    if (hl >= sizeof(host) || httpd_req_get_hdr_value_str(req, "Host", host, sizeof(host)) != ESP_OK) return false;
    if (host[0] == '[') return true;                       // IPv6 字面量
    char *c = strchr(host, ':');
    if (c) *c = 0;
    bool ip = host[0] != 0;
    for (const char *p = host; *p; p++) {
        if (!isdigit((unsigned char)*p) && *p != '.') ip = false;
    }
    if (ip) return true;
    const char *id = net_device_id();
    const size_t n = strlen(id);
    if (strncasecmp(host, id, n) != 0) return false;
    const char *rest = host + n;
    if (*rest == 0) return true;
    static const char *const OK[] = {".local", ".lan", ".home", ".localdomain", ".home.arpa", ".local.", ".lan."};
    for (size_t i = 0; i < sizeof(OK) / sizeof(OK[0]); i++) {
        if (strcasecmp(rest, OK[i]) == 0) return true;
    }
    return false;
}

static esp_err_t bad_host(httpd_req_t *req)
{
    ESP_LOGW(TAG, "配对请求的 Host 不认：拒收（防 DNS 重绑定）");
    return net_reply_error(req, 403, "bad_host", "用设备的 IP 地址或 <设备编号>.local 访问");
}

// POST /v1/pair {"name":".."} → {"ok":true,"id":"<16 位十六进制>","code":"4821","expires_s":30}
static esp_err_t h_pair_post(httpd_req_t *req)
{
    if (!host_ok(req)) return bad_host(req);
    char *body;
    if (net_body_read_all(req, 256, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    const cJSON *jn = cJSON_GetObjectItemCaseSensitive(j, "name");
    char name[PAIR_NAME_MAX + 1] = "";
    const bool ok = cJSON_IsString(jn) && name_ok(jn->valuestring);
    if (ok) strlcpy(name, jn->valuestring, sizeof(name));
    cJSON_Delete(j);
    if (!ok) return net_reply_error(req, 400, "bad_args", "name 要写 1–32 字节、不含控制字符");

    uint8_t raw[8];
    esp_fill_random(raw, sizeof(raw));
    char id[17], code[8];
    net_hex(raw, sizeof(raw), id);
    snprintf(code, sizeof(code), "%04u", (unsigned)(esp_random() % 10000));

    portENTER_CRITICAL(&s_mux);
    const int64_t now = now_ms();
    const bool exp = tick_locked(now, false);
    const bool busy = s_pair.state == PS_WAITING;
    const int64_t cool = busy ? 0 : s_pair.cool_until_ms - now;
    if (!busy && cool <= 0) {
        s_pair.state = PS_WAITING;
        memcpy(s_pair.id, id, sizeof(s_pair.id));
        memcpy(s_pair.name, name, sizeof(s_pair.name));
        s_pair.until_ms = now + PAIR_WAIT_MS;
    }
    portEXIT_CRITICAL(&s_mux);
    if (exp) expired();
    if (busy) return net_reply_error(req, 409, "busy", "已有一个配对请求在等确认");
    if (cool > 0) {
        char msg[80];
        snprintf(msg, sizeof(msg), "上一个配对请求刚被拒绝或过期，%d 秒后再试", (int)((cool + 999) / 1000));
        return net_reply_error(req, 429, "cooldown", msg);
    }

    esp_timer_stop(s_timer);
    esp_timer_start_once(s_timer, (uint64_t)PAIR_WAIT_MS * 1000);
    // 屏幕：内核挂了专门的配对页（stick_ui/ui_pair.c），detail = 「4 位数字\t名字」
    char detail[STATUS_DETAIL_MAX];
    snprintf(detail, sizeof(detail), "%s\t%s", code, name);
    status_set(STATUS_PAIRING, PAIR_WAIT_MS / 1000, detail);
    ESP_LOGI(TAG, "配对请求：%s", name);

    char out[96];
    snprintf(out, sizeof(out), "{\"ok\":true,\"id\":\"%s\",\"code\":\"%s\",\"expires_s\":%d}", id, code, PAIR_WAIT_MS / 1000);
    return net_reply_json(req, 200, out);
}

// 恒定时间比较 16 位 id
static bool id_eq(const char *a, const char *b)
{
    uint8_t d = 0;
    for (int i = 0; i < 16; i++) d |= (uint8_t)(a[i] ^ b[i]);
    return d == 0 && a[16] == 0 && b[16] == 0;
}

// GET /v1/pair?id=.. → {"ok":true,"state":"waiting|approved|denied|expired"}；
// waiting 带 left_s；approved 带 key（只给一次，之后 id 作废）
static esp_err_t h_pair_get(httpd_req_t *req)
{
    if (!host_ok(req)) return bad_host(req);
    char q[64], id[20] = "";
    if (httpd_req_get_url_query_str(req, q, sizeof(q)) != ESP_OK ||
        httpd_query_key_value(q, "id", id, sizeof(id)) != ESP_OK || strlen(id) != 16)
        return net_reply_error(req, 400, "bad_args", "要带 id（POST /v1/pair 给的 16 位十六进制）");

    portENTER_CRITICAL(&s_mux);
    const int64_t now = now_ms();
    const bool exp = tick_locked(now, false);
    const bool match = s_pair.state != PS_NONE && id_eq(s_pair.id, id);
    const uint8_t st = match ? s_pair.state : PS_NONE;
    const int64_t left = match && st == PS_WAITING ? s_pair.until_ms - now : 0;
    portEXIT_CRITICAL(&s_mux);
    if (exp) expired();
    if (!match) return net_reply_error(req, 404, "not_found", "没有这个配对请求（已作废或过期太久）");

    char out[160];
    if (st == PS_APPROVED) {
        uint8_t key[32];
        char hex[65];
        const esp_err_t err = net_key_ensure(key);   // 没有密钥就生成（写 NVS，httpd 任务里）
        if (err != ESP_OK) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
        net_hex(key, sizeof(key), hex);
        memset(key, 0, sizeof(key));
        portENTER_CRITICAL(&s_mux);   // 只给一次
        if (s_pair.state == PS_APPROVED && id_eq(s_pair.id, id)) {
            s_pair.state = PS_NONE;
            s_pair.id[0] = 0;
        }
        portEXIT_CRITICAL(&s_mux);
        snprintf(out, sizeof(out), "{\"ok\":true,\"state\":\"approved\",\"key\":\"%s\"}", hex);
        memset(hex, 0, sizeof(hex));
        ESP_LOGI(TAG, "配对密钥已交出");
        esp_err_t r = net_reply_json(req, 200, out);
        memset(out, 0, sizeof(out));
        return r;
    }
    if (st == PS_WAITING)
        snprintf(out, sizeof(out), "{\"ok\":true,\"state\":\"waiting\",\"left_s\":%d}", (int)((left + 999) / 1000));
    else
        snprintf(out, sizeof(out), "{\"ok\":true,\"state\":\"%s\"}", STATE_NAMES[st]);
    return net_reply_json(req, 200, out);
}

esp_err_t net_pair_start(void)
{
    const esp_timer_create_args_t a = {.callback = timer_cb, .name = "pair"};
    if (esp_timer_create(&a, &s_timer) != ESP_OK) {
        ESP_LOGE(TAG, "定时器建不了，配对不可用");
        return ESP_ERR_NO_MEM;
    }
    esp_err_t err = net_route(HTTP_POST, "/v1/pair", NET_AUTH_OPEN, h_pair_post);
    if (err == ESP_OK) err = net_route(HTTP_GET, "/v1/pair", NET_AUTH_OPEN, h_pair_get);
    return err;
}
