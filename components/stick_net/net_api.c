// 通用 /v1 接口：nonce、status、reboot、identify、wifi、debug/net_drop、debug/crash（故障注入）、debug/status（界面调试）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "stick_status.h"
#include "net_priv.h"

static esp_err_t h_nonce(httpd_req_t *req)
{
    char nonce[33];
    net_nonce_new(nonce);
    char buf[80];
    snprintf(buf, sizeof(buf), "{\"ok\":true,\"nonce\":\"%s\",\"ttl_s\":60}", nonce);
    return net_reply_json(req, 200, buf);
}

static esp_err_t h_status(httpd_req_t *req)
{
    size_t cap = 6144;
    for (int i = 0; i < 2; i++, cap *= 3) {
        char *buf = malloc(cap);
        if (!buf) break;
        if (status_json(buf, cap) > 0) {
            esp_err_t err = net_reply_json(req, 200, buf);
            free(buf);
            return err;
        }
        free(buf);
    }
    return net_reply_error(req, 500, "no_memory", "");
}

static esp_err_t h_reboot(httpd_req_t *req)
{
    net_set_restart_cause("net");   // 下次开机黑匣子文件名记 sw_net
    status_event(STATUS_REBOOTING, -1, "net");
    esp_err_t err = net_reply_ok(req);
    net_schedule_restart(500);
    return err;
}

static esp_err_t h_identify(httpd_req_t *req)
{
    status_event(STATUS_IDENTIFY, 5, NULL);
    return net_reply_ok(req);
}

static esp_err_t h_wifi(httpd_req_t *req)
{
    char *body;
    if (net_body_read_all(req, 512, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    memset(body, 0, strlen(body));
    free(body);
    const cJSON *ssid = cJSON_GetObjectItemCaseSensitive(j, "ssid");
    const cJSON *pass = cJSON_GetObjectItemCaseSensitive(j, "pass");
    esp_err_t err = ESP_ERR_INVALID_ARG;
    if (cJSON_IsString(ssid) && (!pass || cJSON_IsString(pass))) {
        err = net_wifi_save(ssid->valuestring, pass ? pass->valuestring : "");
    }
    if (cJSON_IsString(pass)) memset(pass->valuestring, 0, strlen(pass->valuestring));
    cJSON_Delete(j);
    if (err != ESP_OK) return net_reply_error(req, 400, "bad_wifi", "ssid 1–32 字节；密码为空或 8–64 字节");
    return net_reply_ok(req);
}

// 故障注入（演练用）：{"seconds":1–60}，回复后约 300 ms 断开 Wi-Fi，到时自动重连
static esp_err_t h_net_drop(httpd_req_t *req)
{
    char *body;
    size_t len = 0;
    if (net_body_read_all(req, 64, &body, &len) != ESP_OK) return ESP_OK;
    int seconds = 20;
    bool ok = true;
    if (len > 0) {
        cJSON *j = cJSON_Parse(body);
        const cJSON *s = cJSON_GetObjectItemCaseSensitive(j, "seconds");
        if (!cJSON_IsObject(j)) ok = false;
        else if (s) {
            ok = cJSON_IsNumber(s) && s->valuedouble == (int)s->valuedouble;
            if (ok) seconds = (int)s->valuedouble;
        }
        cJSON_Delete(j);
    }
    free(body);
    if (!ok || seconds < 1 || seconds > 60) return net_reply_error(req, 400, "bad_args", "seconds 要写 1–60 的整数");
    const esp_err_t err = net_wifi_drop((uint32_t)seconds);
    if (err == ESP_ERR_INVALID_STATE) return net_reply_error(req, 409, "not_connected", "Wi-Fi 没连上");
    if (err != ESP_OK) return net_reply_error(req, 500, "wifi", esp_err_to_name(err));
    char out[48];
    snprintf(out, sizeof(out), "{\"ok\":true,\"seconds\":%d}", seconds);
    return net_reply_json(req, 200, out);
}

// 故障注入（演练用）：{"kind":"panic"|"int_wdt"}（省略 panic），回复后约 500 ms 崩溃。
// 先打一行 E 级日志：黑匣子 100 ms 内把它写进卡，崩溃后能在上一次开机的日志末尾看到。
static void crash_cb(void *arg)
{
    if (arg) {                         // int_wdt：关掉本核中断空转，中断看门狗（800 ms）触发
        portDISABLE_INTERRUPTS();
        for (;;) {}
    }
    abort();
}

static esp_err_t h_crash(httpd_req_t *req)
{
    char *body;
    size_t len = 0;
    if (net_body_read_all(req, 64, &body, &len) != ESP_OK) return ESP_OK;
    int wdt = 0;
    bool ok = true;
    if (len > 0) {
        cJSON *j = cJSON_Parse(body);
        const cJSON *k = cJSON_GetObjectItemCaseSensitive(j, "kind");
        if (!cJSON_IsObject(j)) ok = false;
        else if (k) {
            ok = cJSON_IsString(k) && (!strcmp(k->valuestring, "panic") || !strcmp(k->valuestring, "int_wdt"));
            if (ok) wdt = !strcmp(k->valuestring, "int_wdt");
        }
        cJSON_Delete(j);
    }
    free(body);
    if (!ok) return net_reply_error(req, 400, "bad_args", "kind 要写 panic 或 int_wdt");
    static esp_timer_handle_t t;
    if (!t) {
        esp_timer_create_args_t a = {.callback = crash_cb, .arg = wdt ? (void *)1 : NULL, .name = "crash"};
        if (esp_timer_create(&a, &t) != ESP_OK) return net_reply_error(req, 500, "no_memory", "");
    } else {
        return net_reply_error(req, 409, "busy", "已经安排过一次崩溃");
    }
    const char *kind = wdt ? "int_wdt" : "panic";
    ESP_LOGE("debug", "故障注入：%s，约 500 ms 后崩溃", kind);
    net_set_restart_cause("crash_test");   // 下次开机记 panic_crash_test / int_wdt_crash_test
    esp_timer_start_once(t, 500 * 1000);
    char out[48];
    snprintf(out, sizeof(out), "{\"ok\":true,\"kind\":\"%s\"}", kind);
    return net_reply_json(req, 200, out);
}

// 界面调试：注入一条状态，叫出某个系统页 / 提示条 / 状态栏图标来看。
// {"id":"PROVISIONING","op":"set"|"clear"|"event","value":n,"detail":"..","seconds":1–120}；set 的在 seconds（省略 10）后自动清掉。
// 状态总线只有界面订阅；BOOT 键按 HID 状态判断急停，注入 HID_* 的那几秒里单击 BOOT 会当急停。
// 注入前记下这条状态原来的样子，到期或 clear 时还原；只改界面看到的，不动设备实际状态
// （以前到期直接 clear：注入 WIFI_UP 会把真的 WIFI_UP 一起清掉，屏幕不再显示地址，直到下次重连）。
static struct {
    int id;                              // -1 = 没有注入着的
    bool had;                            // 注入前这条持续状态是不是置着
    int32_t old_v, inj_v;
    char old_d[STATUS_DETAIL_MAX], inj_d[STATUS_DETAIL_MAX];
} s_inj = {.id = -1};
static portMUX_TYPE s_inj_mux = portMUX_INITIALIZER_UNLOCKED;   // httpd 任务与 esp_timer 任务
static esp_timer_handle_t s_inject_t;

// 撤掉注入：这条状态还是注入的值就还原成注入前的样子；已被真的来源改写过就不动
static void inject_undo(void)
{
    taskENTER_CRITICAL(&s_inj_mux);
    const int id = s_inj.id;
    s_inj.id = -1;
    taskEXIT_CRITICAL(&s_inj_mux);
    if (id < 0) return;
    int32_t v;
    char d[STATUS_DETAIL_MAX];
    if (!status_get((status_id_t)id, &v, d, sizeof(d)) || v != s_inj.inj_v || strcmp(d, s_inj.inj_d) != 0) return;
    if (s_inj.had) status_set((status_id_t)id, s_inj.old_v, s_inj.old_d);
    else status_clear((status_id_t)id);
}

static void inject_clear_cb(void *arg)
{
    (void)arg;
    inject_undo();
}

static esp_err_t h_status_inject(httpd_req_t *req)
{
    char *body;
    size_t len = 0;
    if (net_body_read_all(req, 256, &body, &len) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    const cJSON *jid = cJSON_GetObjectItemCaseSensitive(j, "id");
    const cJSON *jop = cJSON_GetObjectItemCaseSensitive(j, "op");
    const cJSON *jv = cJSON_GetObjectItemCaseSensitive(j, "value");
    const cJSON *jd = cJSON_GetObjectItemCaseSensitive(j, "detail");
    const cJSON *js = cJSON_GetObjectItemCaseSensitive(j, "seconds");
    int id = -1;
    for (int i = 0; cJSON_IsString(jid) && i < STATUS__COUNT; i++)
        if (strcmp(status_info(i)->name, jid->valuestring) == 0) id = i;
    const char *op = cJSON_IsString(jop) ? jop->valuestring : "set";
    const int32_t value = cJSON_IsNumber(jv) ? (int32_t)jv->valuedouble : -1;
    const int seconds = cJSON_IsNumber(js) ? (int)js->valuedouble : 10;
    char detail[STATUS_DETAIL_MAX] = "";
    if (cJSON_IsString(jd)) snprintf(detail, sizeof(detail), "%s", jd->valuestring);
    // op 指向 j 里的字符串：释放 j 之前先认出来
    const int kind = !strcmp(op, "set") ? 1 : !strcmp(op, "clear") ? 2 : !strcmp(op, "event") ? 3 : 0;
    const bool ok = id >= 0 && seconds >= 1 && seconds <= 120 && kind;
    cJSON_Delete(j);
    if (!ok) return net_reply_error(req, 400, "bad_args", "id 写状态名（如 PROVISIONING），op 写 set / clear / event，seconds 1–120");
    if (kind == 3) {
        status_event((status_id_t)id, value, detail);
    } else if (kind == 2) {
        if (s_inject_t) esp_timer_stop(s_inject_t);
        if (s_inj.id == id) inject_undo();   // 只撤自己注入的；别的状态是设备实际状态，不动
    } else {
        if (!s_inject_t) {
            esp_timer_create_args_t a = {.callback = inject_clear_cb, .name = "inject"};
            if (esp_timer_create(&a, &s_inject_t) != ESP_OK) return net_reply_error(req, 500, "no_memory", "");
        }
        esp_timer_stop(s_inject_t);
        if (s_inj.id >= 0 && s_inj.id != id) inject_undo();   // 同一时间只留最近注入的一条
        if (s_inj.id != id) {   // 同一条再注入：原来的样子早记下了
            s_inj.had = status_get((status_id_t)id, &s_inj.old_v, s_inj.old_d, sizeof(s_inj.old_d));
            if (!s_inj.had) s_inj.old_d[0] = 0;
        }
        s_inj.inj_v = value;
        snprintf(s_inj.inj_d, sizeof(s_inj.inj_d), "%s", detail);
        taskENTER_CRITICAL(&s_inj_mux);
        s_inj.id = id;
        taskEXIT_CRITICAL(&s_inj_mux);
        status_set((status_id_t)id, value, detail);
        esp_timer_start_once(s_inject_t, (uint64_t)seconds * 1000000);
    }
    return net_reply_ok(req);
}

// 体可省：{"ssid":".."} 只忘记这一个；不带名字全部清掉并进配网
static esp_err_t h_wifi_forget(httpd_req_t *req)
{
    char *body;
    size_t len = 0;
    if (net_body_read_all(req, 128, &body, &len) != ESP_OK) return ESP_OK;
    char ssid[33] = {0};
    bool ok = true, one = false;
    if (len > 0) {
        cJSON *j = cJSON_Parse(body);
        const cJSON *s = cJSON_GetObjectItemCaseSensitive(j, "ssid");
        if (!cJSON_IsObject(j)) ok = false;
        else if (s) {
            ok = cJSON_IsString(s) && s->valuestring[0] && strlen(s->valuestring) <= 32;
            if (ok) strcpy(ssid, s->valuestring), one = true;
        }
        cJSON_Delete(j);
    }
    free(body);
    if (!ok) return net_reply_error(req, 400, "bad_args", "ssid 要写 1–32 字节的网络名称");
    esp_err_t err = net_wifi_forget(one ? ssid : NULL);
    if (err == ESP_ERR_NOT_FOUND) return net_reply_error(req, 404, "not_found", "没记住这个网络");
    if (err != ESP_OK) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    return net_reply_ok(req);
}

// 记住的网络：{"ok":true,"current":".."|null,"max":3,"networks":[{"ssid","last_ok","channel"}]}，不含密码
static esp_err_t h_wifi_list(httpd_req_t *req)
{
    cJSON *root = cJSON_CreateObject();
    cJSON_AddBoolToObject(root, "ok", true);
    char cur[33];
    if (net_wifi_current(cur, sizeof(cur))) cJSON_AddStringToObject(root, "current", cur);
    else cJSON_AddNullToObject(root, "current");
    cJSON_AddNumberToObject(root, "max", NET_WIFI_SLOTS);
    net_wifi_known(cJSON_AddArrayToObject(root, "networks"));
    return net_reply_cjson(req, 200, root);
}

void net_api_routes(void)
{
    net_route(HTTP_GET, "/v1/nonce", NET_AUTH_OPEN, h_nonce);
    net_route(HTTP_GET, "/v1/status", NET_AUTH_HMAC, h_status);
    net_route(HTTP_POST, "/v1/reboot", NET_AUTH_HMAC, h_reboot);
    net_route(HTTP_POST, "/v1/identify", NET_AUTH_HMAC, h_identify);
    net_route(HTTP_GET, "/v1/wifi", NET_AUTH_HMAC, h_wifi_list);
    net_route(HTTP_POST, "/v1/wifi", NET_AUTH_HMAC, h_wifi);
    net_route(HTTP_POST, "/v1/wifi/forget", NET_AUTH_HMAC, h_wifi_forget);
    net_route(HTTP_POST, "/v1/debug/net_drop", NET_AUTH_HMAC, h_net_drop);
    net_route(HTTP_POST, "/v1/debug/crash", NET_AUTH_HMAC, h_crash);
    net_route(HTTP_POST, "/v1/debug/status", NET_AUTH_HMAC, h_status_inject);
}
