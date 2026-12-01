// PUT / DELETE / GET /v1/ui/preview：整屏样张预览（docs/interfaces.md 第 4 节）。
// 主机给 320×172 RGB565 小端原始像素，盖在 layer_sys 最上面显示 seconds 秒，到时自动撤掉。只在内核里。
#include <stdio.h>
#include <stdlib.h>
#include "esp_heap_caps.h"
#include "cJSON.h"
#include "stick_net.h"
#include "stick_ui.h"
#include "apps_priv.h"

#define PREVIEW_DEF_S 30

// 回 {"ok":true,"active":bool,"left_s":n}
static esp_err_t reply_state(httpd_req_t *req)
{
    uint32_t left = 0;
    const bool on = ui_preview_active(&left);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddBoolToObject(o, "active", on);
    cJSON_AddNumberToObject(o, "left_s", left);
    return net_reply_cjson(req, 200, o);
}

static esp_err_t h_get(httpd_req_t *req)
{
    return reply_state(req);
}

static esp_err_t h_delete(httpd_req_t *req)
{
    ui_preview_hide();
    return reply_state(req);
}

// ?seconds=N（1–600，省略 30）；体 = 110080 字节原始像素，先分块读进 PSRAM（内部内存紧）
static esp_err_t h_put(httpd_req_t *req)
{
    uint32_t seconds = PREVIEW_DEF_S;
    char v[16];
    if (apps_query(req, "seconds", v, sizeof(v))) {
        char *end;
        const long n = strtol(v, &end, 10);
        if (!v[0] || *end || n < 1 || n > UI_PREVIEW_MAX_S)
            return net_reply_error(req, 400, "bad_args", "seconds 要是 1–600 的整数");
        seconds = (uint32_t)n;
    }
    if (req->content_len != UI_PREVIEW_BYTES) {
        char msg[96];
        snprintf(msg, sizeof(msg), "请求体要是 %d×%d RGB565 小端原始像素，%d 字节", UI_PREVIEW_W, UI_PREVIEW_H,
                 UI_PREVIEW_BYTES);
        return net_reply_error(req, 400, "bad_args", msg);
    }
    net_body_t *b;
    if (net_body_begin(req, UI_PREVIEW_BYTES, &b) != ESP_OK) return ESP_OK;   // 已回复
    uint8_t *px = heap_caps_malloc(UI_PREVIEW_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!px) {
        net_body_end(b);
        return net_reply_error(req, 500, "no_memory", "");
    }
    size_t got = 0;
    while (got < UI_PREVIEW_BYTES) {
        const int n = net_body_read(b, px + got, UI_PREVIEW_BYTES - got);
        if (n <= 0) break;
        got += n;
    }
    esp_err_t err = net_body_end(b);
    if (err != ESP_OK) {
        heap_caps_free(px);
        if (err == ESP_ERR_INVALID_CRC) return net_reply_error(req, 400, "body_mismatch", "请求体哈希不符");
        return net_reply_error(req, 400, "bad_body", "请求体不完整");
    }
    err = ui_preview_show(px, got, seconds);
    heap_caps_free(px);
    switch (err) {
    case ESP_OK:                return reply_state(req);
    case ESP_ERR_INVALID_STATE: return net_reply_error(req, 409, "bad_orientation", "屏幕不是横屏 320×172");
    case ESP_ERR_NO_MEM:        return net_reply_error(req, 500, "no_memory", "");
    case ESP_ERR_TIMEOUT:       return net_reply_error(req, 503, "busy", "界面忙，拿不到 LVGL 锁");
    default:                    return net_reply_error(req, 400, "bad_args", esp_err_to_name(err));
    }
}

void apps_preview_routes(void)
{
    net_route(HTTP_GET, "/v1/ui/preview", NET_AUTH_HMAC, h_get);
    net_route(HTTP_PUT, "/v1/ui/preview", NET_AUTH_HMAC, h_put);
    net_route(HTTP_DELETE, "/v1/ui/preview", NET_AUTH_HMAC, h_delete);
}
