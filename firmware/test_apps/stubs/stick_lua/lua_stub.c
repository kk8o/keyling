// stick_lua 替身：只为让 stick_apps 能编译、链接；不跑 Lua。
#include <string.h>
#include "stick_lua.h"

static char s_running[32];

esp_err_t lua_rt_init(void) { return ESP_OK; }

esp_err_t lua_app_start(const char *id)
{
    strlcpy(s_running, id, sizeof(s_running));
    return ESP_OK;
}

esp_err_t lua_app_stop(void)
{
    s_running[0] = 0;
    return ESP_OK;
}

const char *lua_app_running(void) { return s_running[0] ? s_running : NULL; }

void lua_app_state_json(cJSON *o)
{
    if (s_running[0]) cJSON_AddStringToObject(o, "running", s_running);
    else cJSON_AddNullToObject(o, "running");
    cJSON_AddStringToObject(o, "state", s_running[0] ? "running" : "stopped");
    cJSON_AddNullToObject(o, "error");
    cJSON_AddNumberToObject(o, "mem", 0);
    cJSON_AddNumberToObject(o, "mem_max", 2097152);
    cJSON_AddNumberToObject(o, "started_ms", 0);
}

esp_err_t lua_eval(const char *code, uint32_t timeout_ms, cJSON **out)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", false);
    cJSON_AddStringToObject(o, "error", "lua_error");
    cJSON_AddStringToObject(o, "message", "stub");
    cJSON_AddArrayToObject(o, "prints");
    *out = o;
    return ESP_OK;
}

esp_err_t lua_app_message(const char *json)
{
    return s_running[0] ? ESP_OK : ESP_ERR_INVALID_STATE;
}

void lua_events_json(uint32_t since, uint32_t max, cJSON *o)
{
    cJSON_AddNumberToObject(o, "next", 0);
    cJSON_AddArrayToObject(o, "events");
}
