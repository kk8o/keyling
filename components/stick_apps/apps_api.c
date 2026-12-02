// /v1/apps*、/v1/eval（docs/interfaces.md 第 9 节）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <dirent.h>
#include "esp_log.h"
#include "stick_board.h"
#include "stick_lua.h"
#include "stick_net.h"
#include "stick_apps.h"
#include "apps_priv.h"

static const char *TAG = "apps_api";

#define MSG_ERR_MAX 160   // 409 app_error 里带的应用报错原文最长字节数

static bool need_storage(httpd_req_t *req)
{
    if (apps_mounted()) return true;
    net_reply_error(req, 503, "no_storage", "存储区没挂上");
    return false;
}

// 读请求体并解析 JSON；allow_empty 时空体给空对象。出错时已回复
static cJSON *read_json(httpd_req_t *req, size_t max, bool allow_empty)
{
    char *body;
    size_t len;
    if (net_body_read_all(req, max, &body, &len) != ESP_OK) return NULL;
    cJSON *j = NULL;
    if (len == 0 && allow_empty) j = cJSON_CreateObject();
    else j = cJSON_ParseWithLength(body, len);
    free(body);
    if (!cJSON_IsObject(j)) {
        cJSON_Delete(j);
        net_reply_error(req, 400, "bad_json", "请求体要是 JSON 对象");
        return NULL;
    }
    return j;
}

static const char *json_str(const cJSON *j, const char *key)
{
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(j, key);
    return cJSON_IsString(v) ? v->valuestring : NULL;
}

// ---------------- GET /v1/apps ----------------

static esp_err_t h_apps(httpd_req_t *req)
{
    if (!need_storage(req)) return ESP_OK;
    char auto_id[32];
    const bool has_auto = apps_auto_get(auto_id, sizeof(auto_id));
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON *arr = cJSON_AddArrayToObject(o, "apps");
    DIR *d = opendir(BOARD_FS_ROOT "/apps");
    struct dirent *e;
    char full[APPS_FULL_MAX + 64];
    while (d && (e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        if (strlen(e->d_name) > 24) continue;  // 不可能是合法应用编号
        strlcpy(full, BOARD_FS_ROOT "/apps/", sizeof(full));
        strlcat(full, e->d_name, sizeof(full));
        if (!apps_is_dir(full)) continue;
        cJSON *it = cJSON_CreateObject();
        cJSON *m = NULL;
        if (apps_manifest(e->d_name, &m) == ESP_OK) {
            cJSON_AddStringToObject(it, "id", e->d_name);
            cJSON_AddStringToObject(it, "name", json_str(m, "name"));
            cJSON_AddStringToObject(it, "version", json_str(m, "version"));
            cJSON_AddItemToObject(it, "perms", cJSON_Duplicate(cJSON_GetObjectItemCaseSensitive(m, "perms"), true));
            cJSON_Delete(m);
        } else {
            cJSON_AddStringToObject(it, "id", e->d_name);
            cJSON_AddStringToObject(it, "error", "bad_manifest");
        }
        cJSON_AddBoolToObject(it, "auto", has_auto && !strcmp(auto_id, e->d_name));
        cJSON_AddNumberToObject(it, "size", apps_dir_size(full));
        cJSON_AddItemToArray(arr, it);
    }
    if (d) closedir(d);
    lua_app_state_json(o);  // running state error mem mem_max started_ms
    if (has_auto) cJSON_AddStringToObject(o, "auto", auto_id);
    else cJSON_AddNullToObject(o, "auto");
    return net_reply_cjson(req, 200, o);
}

// ---------------- GET /v1/apps/events ----------------

static esp_err_t h_events(httpd_req_t *req)
{
    char v[16];
    uint32_t since = 0, max = 0;
    if (apps_query(req, "since", v, sizeof(v))) since = strtoul(v, NULL, 10);
    if (apps_query(req, "max", v, sizeof(v))) max = strtoul(v, NULL, 10);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    lua_events_json(since, max, o);
    return net_reply_cjson(req, 200, o);
}

// ---------------- POST /v1/apps/<动作> ----------------

// Lua 任务卡在不受时限管的 C 代码里（如 string.find 的病态回溯），8 秒没办完：先回复，HTTP 服务照常
static esp_err_t lua_busy(httpd_req_t *req)
{
    return net_reply_error(req, 503, "lua_busy", "Lua 卡在不受时限管的代码里（如复杂的字符串匹配）：POST /v1/reboot 重启设备");
}

static esp_err_t do_start(httpd_req_t *req, cJSON *j)
{
    const char *id = json_str(j, "id");
    if (!apps_id_valid(id, true)) return net_reply_error(req, 400, "bad_id", "id 要是 [a-z0-9_-]{1,24}");
    esp_err_t err = apps_manifest(id, NULL);
    if (err == ESP_ERR_NOT_FOUND) return net_reply_error(req, 404, "no_app", id);
    if (err != ESP_OK) return net_reply_error(req, 400, "bad_manifest", "manifest.json 不对");
    char idc[32];
    strlcpy(idc, id, sizeof(idc));
    err = lua_app_start(idc);
    if (err == ESP_OK) {
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddStringToObject(o, "running", idc);
        return net_reply_cjson(req, 200, o);
    }
    if (err == ESP_ERR_NOT_FOUND) return net_reply_error(req, 404, "no_app", idc);
    if (err == ESP_ERR_TIMEOUT) return lua_busy(req);
    if (err == ESP_ERR_INVALID_ARG) return net_reply_error(req, 400, "bad_manifest", "manifest.json 不对");
    if (err == ESP_FAIL) {
        // 顶层出错：HTTP 200，错误原文取自运行时状态
        cJSON *st = cJSON_CreateObject();
        lua_app_state_json(st);
        const char *msg = json_str(st, "error");
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", false);
        cJSON_AddStringToObject(o, "error", "app_error");
        cJSON_AddStringToObject(o, "message", msg ? msg : "");
        cJSON_Delete(st);
        return net_reply_cjson(req, 200, o);
    }
    return net_reply_error(req, 500, "start_failed", esp_err_to_name(err));
}

static esp_err_t do_auto(httpd_req_t *req, cJSON *j)
{
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(j, "id");
    if (cJSON_IsNull(v)) {
        if (apps_auto_set(NULL) != ESP_OK) return net_reply_error(req, 500, "nvs", "保存失败");
        return net_reply_json(req, 200, "{\"ok\":true,\"auto\":null}");
    }
    const char *id = cJSON_IsString(v) ? v->valuestring : NULL;
    if (!apps_id_valid(id, false)) return net_reply_error(req, 400, "bad_id", "id 要是 [a-z0-9_-]{1,24}，不能以 _ 开头");
    esp_err_t err = apps_manifest(id, NULL);
    if (err == ESP_ERR_NOT_FOUND) return net_reply_error(req, 404, "no_app", id);
    if (err != ESP_OK) return net_reply_error(req, 400, "bad_manifest", "manifest.json 不对");
    if (apps_auto_set(id) != ESP_OK) return net_reply_error(req, 500, "nvs", "保存失败");
    ESP_LOGI(TAG, "自启动设为 %s", id);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "auto", id);
    return net_reply_cjson(req, 200, o);
}

static esp_err_t do_delete(httpd_req_t *req, cJSON *j)
{
    const char *id = json_str(j, "id");
    if (!apps_id_valid(id, true)) return net_reply_error(req, 400, "bad_id", "id 要是 [a-z0-9_-]{1,24}");
    char full[APPS_FULL_MAX];
    snprintf(full, sizeof(full), BOARD_FS_ROOT "/apps/%s", id);
    if (!apps_is_dir(full)) return net_reply_error(req, 404, "no_app", id);
    const char *running = lua_app_running();
    if (running && !strcmp(running, id) && lua_app_stop() != ESP_OK) return lua_busy(req);
    char auto_id[32];
    if (apps_auto_get(auto_id, sizeof(auto_id)) && !strcmp(auto_id, id)) apps_auto_set(NULL);
    if (apps_rmrf(full) != ESP_OK) return net_reply_error(req, 500, "io_error", "删除目录失败");
    ESP_LOGI(TAG, "删除应用 %s", id);
    return net_reply_ok(req);
}

static esp_err_t do_msg(httpd_req_t *req, cJSON *j)
{
    const cJSON *data = cJSON_GetObjectItemCaseSensitive(j, "data");
    if (!data) return net_reply_error(req, 400, "bad_json", "缺少 data");
    char *text = cJSON_PrintUnformatted(data);
    if (!text) return net_reply_error(req, 500, "no_memory", "");
    esp_err_t err = lua_app_message(text);
    cJSON_free(text);
    if (err == ESP_ERR_INVALID_STATE) return net_reply_error(req, 409, "no_app_running", "没有应用在运行");
    if (err == ESP_FAIL) {
        // 应用出错停着：消息没送到。带上报错原文（截到 MSG_ERR_MAX 字节，不切开汉字）
        cJSON *st = cJSON_CreateObject();
        const char *e = NULL;
        if (st) {
            lua_app_state_json(st);
            e = json_str(st, "error");
        }
        char cut[MSG_ERR_MAX + 4];
        size_t n = e ? strlen(e) : 0;
        const bool more = n > MSG_ERR_MAX;
        if (more) {
            n = MSG_ERR_MAX;
            while (n > 0 && ((unsigned char)e[n] & 0xC0) == 0x80) n--;
        }
        if (n) memcpy(cut, e, n);
        if (more) {
            memcpy(cut + n, "…", 3);
            n += 3;
        }
        cut[n] = 0;
        cJSON_Delete(st);
        char m[sizeof(cut) + 128];
        snprintf(m, sizeof(m), "应用出错停着，消息没送到：%s（stick_start 重启应用）", cut);
        return net_reply_error(req, 409, "app_error", m);
    }
    if (err == ESP_ERR_NOT_SUPPORTED) {
        const char *id = lua_app_running();
        char m[128];
        snprintf(m, sizeof(m), "应用 %.24s 没注册 app.on_message，收不了消息", id ? id : "?");
        return net_reply_error(req, 409, "no_handler", m);
    }
    if (err != ESP_OK) return net_reply_error(req, 500, "msg_failed", esp_err_to_name(err));
    return net_reply_ok(req);
}

static esp_err_t h_apps_post(httpd_req_t *req)
{
    const char *act = req->uri + strlen("/v1/apps/");
    size_t n = strcspn(act, "?");
    char name[12] = {0};
    if (n >= sizeof(name)) return net_reply_error(req, 404, "not_found", req->uri);
    memcpy(name, act, n);
    const bool known = !strcmp(name, "start") || !strcmp(name, "stop") || !strcmp(name, "auto") ||
                       !strcmp(name, "delete") || !strcmp(name, "msg");
    if (!known) return net_reply_error(req, 404, "not_found", req->uri);
    if (strcmp(name, "stop") && strcmp(name, "msg") && !need_storage(req)) return ESP_OK;

    cJSON *j = read_json(req, APPS_JSON_MAX, !strcmp(name, "stop"));
    if (!j) return ESP_OK;  // 已回复
    esp_err_t err;
    if (!strcmp(name, "start")) err = do_start(req, j);
    else if (!strcmp(name, "auto")) err = do_auto(req, j);
    else if (!strcmp(name, "delete")) err = do_delete(req, j);
    else if (!strcmp(name, "msg")) err = do_msg(req, j);
    else {
        err = lua_app_stop() == ESP_OK ? net_reply_ok(req) : lua_busy(req);
    }
    cJSON_Delete(j);
    return err;
}

// ---------------- POST /v1/eval ----------------

static esp_err_t h_eval(httpd_req_t *req)
{
    cJSON *j = read_json(req, APPS_EVAL_MAX, false);
    if (!j) return ESP_OK;
    const char *code = json_str(j, "code");
    if (!code) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_json", "缺少 code");
    }
    const cJSON *t = cJSON_GetObjectItemCaseSensitive(j, "timeout_ms");
    uint32_t timeout = 0;
    if (cJSON_IsNumber(t) && t->valuedouble > 0) timeout = t->valuedouble > 10000 ? 10000 : (uint32_t)t->valuedouble;
    cJSON *out = NULL;
    esp_err_t err = lua_eval(code, timeout, &out);
    cJSON_Delete(j);
    if (err == ESP_ERR_TIMEOUT) return lua_busy(req);
    if (!out) return net_reply_error(req, 500, "eval_failed", esp_err_to_name(err));
    return net_reply_cjson(req, 200, out);
}

void apps_api_routes(void)
{
    net_route(HTTP_GET, "/v1/apps", NET_AUTH_HMAC, h_apps);
    net_route(HTTP_GET, "/v1/apps/events", NET_AUTH_HMAC, h_events);
    net_route(HTTP_POST, "/v1/apps/*", NET_AUTH_HMAC, h_apps_post);  // start stop auto delete msg：一条路由省路由表
    net_route(HTTP_POST, "/v1/eval", NET_AUTH_HMAC, h_eval);
}
