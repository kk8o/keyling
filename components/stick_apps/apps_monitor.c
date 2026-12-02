// GET / POST /v1/monitor：监视页右边的状态（docs/interfaces.md 第 8 节「监视页」）
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "stick_net.h"
#include "stick_ui.h"
#include "apps_priv.h"

#define MON_BODY_MAX   2048
#define MON_TTL_DEF_S  60
#define MON_TTL_MAX_S  3600

static const struct {
    const char *key;
    size_t off, max;
} s_fields[] = {
    {"name", offsetof(ui_mon_status_t, name), UI_MON_NAME_MAX},
    {"mode", offsetof(ui_mon_status_t, mode), UI_MON_MODE_MAX},
    {"source", offsetof(ui_mon_status_t, source), UI_MON_SOURCE_MAX},
    {"title", offsetof(ui_mon_status_t, title), UI_MON_TITLE_MAX},
    {"line1", offsetof(ui_mon_status_t, line1), UI_MON_LINE_MAX},
    {"line2", offsetof(ui_mon_status_t, line2), UI_MON_LINE_MAX},
};
#define NFIELDS (sizeof(s_fields) / sizeof(s_fields[0]))

static esp_err_t h_get(httpd_req_t *req)
{
    ui_mon_status_t st;
    ui_mon_owner_t owner;
    uint32_t ttl;
    const bool have = ui_monitor_get(&st, &owner, &ttl);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddBoolToObject(o, "visible", ui_monitor_visible());
    if (!have) {
        cJSON_AddNullToObject(o, "owner");
        cJSON_AddNullToObject(o, "status");
        cJSON_AddNullToObject(o, "ttl_s");
        return net_reply_cjson(req, 200, o);
    }
    cJSON_AddStringToObject(o, "owner", owner == UI_MON_APP ? "app" : "host");
    if (ttl) cJSON_AddNumberToObject(o, "ttl_s", (ttl + 999) / 1000);
    else cJSON_AddNullToObject(o, "ttl_s");
    cJSON *s = cJSON_AddObjectToObject(o, "status");
    for (size_t i = 0; i < NFIELDS; i++) cJSON_AddStringToObject(s, s_fields[i].key, (char *)&st + s_fields[i].off);
    cJSON_AddStringToObject(s, "state", ui_mon_state_name(st.state));
    if (st.progress >= 0) cJSON_AddNumberToObject(s, "progress", st.progress);
    else cJSON_AddNullToObject(s, "progress");
    return net_reply_cjson(req, 200, o);
}

// 体：{"clear":true} 清；否则是状态字段（都可省）+ ttl_s（1–3600，默认 60）
static esp_err_t h_post(httpd_req_t *req)
{
    char *body;
    size_t len;
    if (net_body_read_all(req, MON_BODY_MAX, &body, &len) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_ParseWithLength(body, len);
    free(body);
    if (!cJSON_IsObject(j)) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_json", "请求体要是 JSON 对象");
    }
    char msg[96] = "";
    ui_mon_status_t st = {.state = UI_MON_RUNNING, .progress = -1};
    uint32_t ttl_s = MON_TTL_DEF_S;
    bool clear = false;
    for (const cJSON *it = j->child; it && !msg[0]; it = it->next) {
        const char *k = it->string;
        size_t i = 0;
        while (i < NFIELDS && strcmp(k, s_fields[i].key) != 0) i++;
        if (i < NFIELDS) {
            if (!cJSON_IsString(it)) snprintf(msg, sizeof(msg), "%s 要是字符串", k);
            else if (strlen(it->valuestring) > s_fields[i].max)
                snprintf(msg, sizeof(msg), "%s 最长 %u 字节", k, (unsigned)s_fields[i].max);
            else strcpy((char *)&st + s_fields[i].off, it->valuestring);
        } else if (!strcmp(k, "state")) {
            if (!cJSON_IsString(it) || !ui_mon_state_parse(it->valuestring, &st.state))
                snprintf(msg, sizeof(msg), "state 只能是 ready running done stopped error");
        } else if (!strcmp(k, "progress")) {
            if (cJSON_IsNull(it)) st.progress = -1;
            else if (!cJSON_IsNumber(it) || it->valuedouble < 0 || it->valuedouble > 100)
                snprintf(msg, sizeof(msg), "progress 要是 0–100 或 null");
            else st.progress = (int8_t)(it->valuedouble + 0.5);
        } else if (!strcmp(k, "ttl_s")) {
            if (!cJSON_IsNumber(it) || it->valuedouble < 1 || it->valuedouble > MON_TTL_MAX_S)
                snprintf(msg, sizeof(msg), "ttl_s 要是 1–%d", MON_TTL_MAX_S);
            else ttl_s = (uint32_t)it->valuedouble;
        } else if (!strcmp(k, "clear")) {
            if (!cJSON_IsBool(it)) snprintf(msg, sizeof(msg), "clear 要是 true / false");
            else clear = cJSON_IsTrue(it);
        } else {
            snprintf(msg, sizeof(msg), "没有字段 %.40s", k);
        }
    }
    cJSON_Delete(j);
    if (msg[0]) return net_reply_error(req, 400, "bad_args", msg);
    if (clear) ui_monitor_clear(UI_MON_NONE);
    else ui_monitor_set(&st, UI_MON_HOST, ttl_s * 1000);
    return net_reply_ok(req);
}

void apps_monitor_routes(void)
{
    net_route(HTTP_GET, "/v1/monitor", NET_AUTH_HMAC, h_get);
    net_route(HTTP_POST, "/v1/monitor", NET_AUTH_HMAC, h_post);
}
