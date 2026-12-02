// 屏幕设置接口 GET / POST /v1/display（docs/interfaces.md 第 4 节「屏幕设置」）：背光与界面风格。只在内核：放在 stick_apps 里，
// 恢复固件不链接这些处理函数（它照旧经 ui_display_get 按设置点背光，界面风格永远是默认的 b）。
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "stick_net.h"
#include "stick_ui.h"
#include "ui_display.h"
#include "apps_priv.h"

// 风格显示名（网页、主机列出来给人选；不上设备屏幕，所以放这里，不进系统界面的内置字库）。
// id 与 stick_ui 的风格登记表（ui_theme_reg.c）对应；登记表里有、这里没写的，名字就用 id
static const struct {
    const char *id, *name, *name_en;
} STYLE_NAMES[] = {
    {"b", "柔光", "Soft glow"},
    {"a", "极简", "Minimal"},
    {"c", "仪器", "Instrument"},
};

static void style_names(const char *id, const char **zh, const char **en)
{
    *zh = *en = id;
    for (size_t i = 0; i < sizeof(STYLE_NAMES) / sizeof(STYLE_NAMES[0]); i++) {
        if (strcmp(STYLE_NAMES[i].id, id) == 0) {
            *zh = STYLE_NAMES[i].name;
            *en = STYLE_NAMES[i].name_en;
        }
    }
}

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
    cJSON_AddStringToObject(o, "style", ui_theme_id());
    cJSON *arr = cJSON_AddArrayToObject(o, "styles");
    for (int i = 0; i < ui_theme_count(); i++) {
        const char *id = ui_theme_id_at(i), *zh, *en;
        style_names(id, &zh, &en);
        cJSON *s = cJSON_CreateObject();
        cJSON_AddStringToObject(s, "id", id);
        cJSON_AddStringToObject(s, "name", zh);
        cJSON_AddStringToObject(s, "name_en", en);
        cJSON_AddItemToArray(arr, s);
    }
    return net_reply_cjson(req, 200, o);
}

static esp_err_t h_get(httpd_req_t *req) { return reply(req); }

// 400 bad_display：风格不认识，message 列出可选值
static esp_err_t bad_style(httpd_req_t *req)
{
    char msg[96];
    int n = snprintf(msg, sizeof(msg), "style 要是这几个之一：");
    for (int i = 0; i < ui_theme_count() && n > 0 && n < (int)sizeof(msg); i++)
        n += snprintf(msg + n, sizeof(msg) - n, "%s%s", i ? "、" : "", ui_theme_id_at(i));
    return net_reply_error(req, 400, "bad_display", msg);
}

// 只改带了的字段，其余保持。先全部校验，都合规才改：背光（存 NVS）、风格（存 NVS 并立即重建界面）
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
    char style[16] = "";
    const cJSON *sv = cJSON_GetObjectItemCaseSensitive(j, "style");
    if (sv) {
        if (!cJSON_IsString(sv) || !ui_theme_known(sv->valuestring)) {
            cJSON_Delete(j);
            return bad_style(req);
        }
        snprintf(style, sizeof(style), "%s", sv->valuestring);
    }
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
    if (style[0]) {
        // 2 秒拿不到 LVGL 锁：已存，下次开机生效（同 /v1/lang）；回复里的 style 是眼下实际在用的
        err = ui_theme_set_id(style);
        if (err != ESP_OK && err != ESP_ERR_TIMEOUT) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    }
    return reply(req);
}

void apps_display_routes(void)
{
    net_route(HTTP_GET, "/v1/display", NET_AUTH_HMAC, h_get);
    net_route(HTTP_POST, "/v1/display", NET_AUTH_HMAC, h_post);
}
