// 配对密钥、一次性 nonce、HMAC 核验（docs/interfaces.md 第 3 节）
#include <string.h>
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "nvs.h"
#include "mbedtls/md.h"
#include "http_parser.h"
#include "stick_status.h"
#include "net_priv.h"

static const char *TAG = "net_auth";

#define NONCE_MAX    16
#define NONCE_TTL_MS 60000

typedef struct {
    bool     used;
    uint8_t  v[16];
    int64_t  expire_ms;
} nonce_t;

static nonce_t s_nonces[NONCE_MAX];
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static uint8_t s_key[32];
static bool s_has_key;

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }

void net_hex(const uint8_t *in, size_t n, char *out)
{
    static const char d[] = "0123456789abcdef";
    for (size_t i = 0; i < n; i++) {
        out[2 * i] = d[in[i] >> 4];
        out[2 * i + 1] = d[in[i] & 15];
    }
    out[2 * n] = 0;
}

static int hexval(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool net_unhex(const char *in, uint8_t *out, size_t n)
{
    if (!in || strlen(in) != 2 * n) return false;
    for (size_t i = 0; i < n; i++) {
        int h = hexval(in[2 * i]), l = hexval(in[2 * i + 1]);
        if (h < 0 || l < 0) return false;
        out[i] = (uint8_t)(h << 4 | l);
    }
    return true;
}

esp_err_t net_auth_init(void)
{
    nvs_handle_t h;
    if (nvs_open("auth", NVS_READONLY, &h) != ESP_OK) return ESP_OK;  // 没配对过
    size_t len = sizeof(s_key);
    if (nvs_get_blob(h, "key", s_key, &len) == ESP_OK && len == sizeof(s_key)) s_has_key = true;
    nvs_close(h);
    return ESP_OK;
}

esp_err_t net_set_key(const uint8_t key[32])
{
    nvs_handle_t h;
    esp_err_t err = nvs_open("auth", NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    err = nvs_set_blob(h, "key", key, 32);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    if (err != ESP_OK) return err;
    portENTER_CRITICAL(&s_mux);
    memcpy(s_key, key, 32);
    s_has_key = true;
    memset(s_nonces, 0, sizeof(s_nonces));  // 换钥后旧 nonce 作废
    portEXIT_CRITICAL(&s_mux);
    ESP_LOGI(TAG, "key set");
    return ESP_OK;
}

bool net_has_key(void)
{
    return s_has_key;
}

esp_err_t net_key_ensure(uint8_t out[32])
{
    if (!s_has_key) {
        uint8_t k[32];
        esp_fill_random(k, sizeof(k));
        esp_err_t err = net_set_key(k);
        memset(k, 0, sizeof(k));
        if (err != ESP_OK) return err;
        ESP_LOGI(TAG, "配对：生成新密钥");
    }
    portENTER_CRITICAL(&s_mux);
    memcpy(out, s_key, 32);
    portEXIT_CRITICAL(&s_mux);
    return ESP_OK;
}

esp_err_t net_nonce_new(char out[33])
{
    uint8_t v[16];
    esp_fill_random(v, sizeof(v));
    int64_t now = now_ms();
    portENTER_CRITICAL(&s_mux);
    int slot = 0;
    int64_t oldest = INT64_MAX;
    for (int i = 0; i < NONCE_MAX; i++) {
        if (!s_nonces[i].used || s_nonces[i].expire_ms <= now) { slot = i; break; }
        if (s_nonces[i].expire_ms < oldest) { oldest = s_nonces[i].expire_ms; slot = i; }
    }
    s_nonces[slot].used = true;
    memcpy(s_nonces[slot].v, v, 16);
    s_nonces[slot].expire_ms = now + NONCE_TTL_MS;
    portEXIT_CRITICAL(&s_mux);
    net_hex(v, 16, out);
    return ESP_OK;
}

// 用掉一个 nonce：存在且没过期返回 true（无论成功与否都作废）
static bool nonce_take(const uint8_t v[16])
{
    bool ok = false;
    int64_t now = now_ms();
    portENTER_CRITICAL(&s_mux);
    for (int i = 0; i < NONCE_MAX; i++) {
        if (s_nonces[i].used && memcmp(s_nonces[i].v, v, 16) == 0) {
            ok = s_nonces[i].expire_ms > now;
            s_nonces[i].used = false;
            break;
        }
    }
    portEXIT_CRITICAL(&s_mux);
    return ok;
}

static esp_err_t reject(httpd_req_t *req, int status, const char *code, const char *msg)
{
    status_event(STATUS_AUTH_REJECTED, -1, code);
    net_reply_error(req, status, code, msg);
    return ESP_FAIL;
}

esp_err_t net_auth_check(httpd_req_t *req)
{
    if (!s_has_key) return reject(req, 403, "unpaired", "设备还没配对");

    // 回复（成功或 401）顺带下发下一个 nonce，主机直接用于下一个请求，省掉 GET /v1/nonce 一趟。
    // httpd 单任务逐个处理请求，静态缓冲安全；头指针在本次回复发出前一直有效。
    static char s_next[33];
    if (net_nonce_new(s_next) == ESP_OK) httpd_resp_set_hdr(req, "X-Stick-Nonce", s_next);

    char auth[128] = {0};
    char body_hex[65] = {0};
    if (httpd_req_get_hdr_value_str(req, "Authorization", auth, sizeof(auth)) != ESP_OK ||
        httpd_req_get_hdr_value_str(req, "X-Stick-Sha256", body_hex, sizeof(body_hex)) != ESP_OK) {
        return reject(req, 401, "auth_required", "需要鉴权");
    }
    // "Stick <nonce32>:<mac64>"
    uint8_t nonce[16], mac[32], body_sha[32];
    if (strncmp(auth, "Stick ", 6) != 0 || strlen(auth) != 6 + 32 + 1 + 64 || auth[6 + 32] != ':') {
        return reject(req, 401, "auth_required", "鉴权头格式不对");
    }
    char nonce_hex[33], mac_hex[65];
    memcpy(nonce_hex, auth + 6, 32);
    nonce_hex[32] = 0;
    memcpy(mac_hex, auth + 6 + 33, 64);
    mac_hex[64] = 0;
    if (!net_unhex(nonce_hex, nonce, 16) || !net_unhex(mac_hex, mac, 32) || !net_unhex(body_hex, body_sha, 32)) {
        return reject(req, 401, "auth_required", "鉴权头格式不对");
    }
    if (!nonce_take(nonce)) return reject(req, 401, "bad_nonce", "nonce 无效或已过期");

    // 规范串里用小写十六进制
    char nonce_lc[33], body_lc[65];
    net_hex(nonce, 16, nonce_lc);
    net_hex(body_sha, 32, body_lc);
    const char *method = http_method_str((enum http_method)req->method);

    // HMAC-SHA256 手算（IDF 6 的 mbedtls 4 没导出 md_hmac_*）：H((K^opad) || H((K^ipad) || m))
    uint8_t want[32], pad[64];
    mbedtls_md_context_t md;
    mbedtls_md_init(&md);
    int rc = mbedtls_md_setup(&md, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 0);
    memset(pad, 0x36, sizeof(pad));
    for (int i = 0; i < 32; i++) pad[i] ^= s_key[i];
    if (rc == 0) rc = mbedtls_md_starts(&md);
    if (rc == 0) rc = mbedtls_md_update(&md, pad, sizeof(pad));
#define UPD(s) do { if (rc == 0) rc = mbedtls_md_update(&md, (const unsigned char *)(s), strlen(s)); } while (0)
    UPD("stick-v1\n");
    UPD(method);
    UPD("\n");
    UPD(req->uri);
    UPD("\n");
    UPD(nonce_lc);
    UPD("\n");
    UPD(body_lc);
#undef UPD
    uint8_t inner[32];
    if (rc == 0) rc = mbedtls_md_finish(&md, inner);
    memset(pad, 0x5c, sizeof(pad));
    for (int i = 0; i < 32; i++) pad[i] ^= s_key[i];
    if (rc == 0) rc = mbedtls_md_starts(&md);
    if (rc == 0) rc = mbedtls_md_update(&md, pad, sizeof(pad));
    if (rc == 0) rc = mbedtls_md_update(&md, inner, sizeof(inner));
    if (rc == 0) rc = mbedtls_md_finish(&md, want);
    mbedtls_md_free(&md);
    memset(pad, 0, sizeof(pad));
    if (rc != 0) {
        net_reply_error(req, 500, "crypto", "");
        return ESP_FAIL;
    }
    uint8_t diff = 0;
    for (int i = 0; i < 32; i++) diff |= want[i] ^ mac[i];
    if (diff) return reject(req, 401, "bad_mac", "签名不符");
    return ESP_OK;
}
