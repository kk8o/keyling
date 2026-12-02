// 屏幕设置接口 GET / POST /v1/display（docs/interfaces.md 第 4 节「屏幕设置」）。只在内核：放在 stick_apps 里，
// 恢复固件不链接这些处理函数（它照旧经 ui_display_get 按设置点背光）。
#include <stdlib.h>
#include "stick_net.h"
#include "ui_display.h"
#include "apps_priv.h"

static esp_err_t reply(httpd_req_t *req)
{
    ui_display_cfg_t c;
    ui_display_get(&c);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddNumberToObject(o, "brightness", c.brightness);
    cJSON_AddNumberToObject(o, "dim_s", c.dim_s);
    cJSON_AddNumberToObject(o, "off_s", c.off_s);
    cJSON_AddNumberToObject(o, "dim_pct", UI_DISPLAY_DIM_PCT);
    return net_reply_cjson(req, 200, o);
}

static esp_err_t h_get(httpd_req_t *req) { return reply(req); }

// 只改带了的字段，其余保持
static esp_err_t h_post(httpd_req_t *req)
{
    char *body;
    if (net_body_read_all(req, 256, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    if (!cJSON_IsObject(j)) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_json", "要一个 JSON 对象");
    }
    ui_display_cfg_t c;
    ui_display_get(&c);
    static const char *const keys[] = {"brightness", "dim_s", "off_s"};
    for (int i = 0; i < 3; i++) {
        const cJSON *v = cJSON_GetObjectItemCaseSensitive(j, keys[i]);
        if (!v) continue;
        if (!cJSON_IsNumber(v) || v->valuedouble < 0 || v->valuedouble > UI_DISPLAY_IDLE_MAX_S ||
            v->valuedouble != (double)(uint32_t)v->valuedouble) {
            cJSON_Delete(j);
            return net_reply_error(req, 400, "bad_display", "brightness、dim_s、off_s 要是非负整数");
        }
        const uint32_t n = (uint32_t)v->valuedouble;
        if (i == 0) c.brightness = n > 255 ? 255 : (uint8_t)n;
        else if (i == 1) c.dim_s = n;
        else c.off_s = n;
    }
    cJSON_Delete(j);
    static const char *const WHY[] = {
        [UI_DISPLAY_BAD_BRIGHTNESS] = "brightness 要在 10–100",
        [UI_DISPLAY_BAD_DIM] = "dim_s 要是 0（不调暗）或 10–86400",
        [UI_DISPLAY_BAD_OFF] = "off_s 要是 0（不关）或 10–86400",
        [UI_DISPLAY_BAD_ORDER] = "off_s 要大于 dim_s",
    };
    const ui_display_why_t why = ui_display_check(&c);
    if (why != UI_DISPLAY_OK) return net_reply_error(req, 400, "bad_display", WHY[why]);
    esp_err_t err = ui_display_set(&c);
    if (err != ESP_OK) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    return reply(req);
}

void apps_display_routes(void)
{
    net_route(HTTP_GET, "/v1/display", NET_AUTH_HMAC, h_get);
    net_route(HTTP_POST, "/v1/display", NET_AUTH_HMAC, h_post);
}
