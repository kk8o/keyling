// 时区：POSIX TZ 串存 NVS，开机与设置时立即生效；GET / POST /v1/time（docs/interfaces.md 第 9 节）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <time.h>
#include "esp_log.h"
#include "nvs.h"
#include "stick_net.h"
#include "apps_priv.h"

static const char *TAG = "apps_time";

#define NVS_NS       "apps"
#define NVS_TZ       "tz"
#define NVS_ZONE     "zone"
#define TZ_MAX       64      // 含结尾 0
#define DEFAULT_TZ   "CST-8"
#define DEFAULT_ZONE "Asia/Shanghai"

static char s_tz[TZ_MAX] = DEFAULT_TZ;
static char s_zone[TZ_MAX] = DEFAULT_ZONE;

static bool tz_valid(const char *s)
{
    size_t n = strlen(s);
    if (n == 0 || n >= TZ_MAX) return false;
    for (const char *p = s; *p; p++) {
        char c = *p;
        bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || strchr("<>+-,.:/", c);
        if (!ok) return false;
    }
    return true;
}

static bool zone_valid(const char *s)
{
    size_t n = strlen(s);
    if (n >= TZ_MAX) return false;
    for (const char *p = s; *p; p++) {
        if ((unsigned char)*p < 0x21 || (unsigned char)*p > 0x7E) return false;
    }
    return true;
}

static void tz_apply(void)
{
    setenv("TZ", s_tz, 1);
    tzset();
}

void apps_tz_load(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) == ESP_OK) {
        char tz[TZ_MAX], zone[TZ_MAX];
        size_t n = sizeof(tz);
        if (nvs_get_str(h, NVS_TZ, tz, &n) == ESP_OK && tz_valid(tz)) {
            strcpy(s_tz, tz);
            n = sizeof(zone);
            if (nvs_get_str(h, NVS_ZONE, zone, &n) != ESP_OK || !zone_valid(zone)) zone[0] = 0;
            strcpy(s_zone, zone);
        }
        nvs_close(h);
    }
    tz_apply();
    ESP_LOGI(TAG, "时区 %s（%s）", s_zone[0] ? s_zone : "-", s_tz);
}

static esp_err_t tz_save(const char *tz, const char *zone)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    err = nvs_set_str(h, NVS_TZ, tz);
    if (err == ESP_OK) err = nvs_set_str(h, NVS_ZONE, zone);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

static esp_err_t reply_time(httpd_req_t *req)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    bool synced = apps_time_synced();
    cJSON_AddBoolToObject(o, "synced", synced);
    if (synced) {
        time_t now = time(NULL);
        struct tm tm;
        char buf[24];
        localtime_r(&now, &tm);
        strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S", &tm);
        cJSON_AddNumberToObject(o, "epoch", (double)now);
        cJSON_AddStringToObject(o, "local", buf);
    } else {
        cJSON_AddNullToObject(o, "epoch");
        cJSON_AddNullToObject(o, "local");
    }
    cJSON_AddStringToObject(o, "tz", s_tz);
    cJSON_AddStringToObject(o, "zone", s_zone);
    return net_reply_cjson(req, 200, o);
}

static esp_err_t h_time_get(httpd_req_t *req) { return reply_time(req); }

static esp_err_t h_time_post(httpd_req_t *req)
{
    char *body;
    size_t len;
    if (net_body_read_all(req, 256, &body, &len) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_ParseWithLength(body, len);
    free(body);
    const cJSON *tz = cJSON_GetObjectItemCaseSensitive(j, "tz");
    const cJSON *zone = cJSON_GetObjectItemCaseSensitive(j, "zone");
    const char *zs = cJSON_IsString(zone) ? zone->valuestring : "";
    if (!cJSON_IsString(tz) || !tz_valid(tz->valuestring) || !zone_valid(zs)) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_tz", "tz 要是 1–63 字节的 POSIX TZ 串，zone ≤ 63 字节");
    }
    esp_err_t err = tz_save(tz->valuestring, zs);
    if (err == ESP_OK) {
        strcpy(s_tz, tz->valuestring);
        strcpy(s_zone, zs);
        tz_apply();
        ESP_LOGI(TAG, "时区改为 %s（%s）", s_zone[0] ? s_zone : "-", s_tz);
    }
    cJSON_Delete(j);
    if (err != ESP_OK) return net_reply_error(req, 500, "nvs", "保存失败");
    return reply_time(req);
}

void apps_time_routes(void)
{
    net_route(HTTP_GET, "/v1/time", NET_AUTH_HMAC, h_time_get);
    net_route(HTTP_POST, "/v1/time", NET_AUTH_HMAC, h_time_post);
}
