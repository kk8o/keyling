#include "stick_core.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "mbedtls/base64.h"
#include "stick_button.h"
#include "stick_console.h"
#include "stick_display.h"
#include "stick_led.h"
#include "stick_log.h"
#include "stick_net.h"
#include "stick_ota.h"
#include "stick_status.h"
#include "stick_ui.h"

static const char *TAG = "core";

#define BOOT_HINT_MS 2000

static core_mode_t s_mode;
static volatile bool s_hint_active;

static esp_err_t snap_handler(httpd_req_t *req)
{
    uint16_t *px = NULL, w = 0, h = 0;
    esp_err_t err = display_snap(&px, &w, &h);
    if (err != ESP_OK) return net_reply_error(req, 500, "snap_failed", esp_err_to_name(err));
    char num[8];
    httpd_resp_set_type(req, "application/octet-stream");
    snprintf(num, sizeof(num), "%u", w);
    httpd_resp_set_hdr(req, "X-Width", num);
    char num2[8];
    snprintf(num2, sizeof(num2), "%u", h);
    httpd_resp_set_hdr(req, "X-Height", num2);
    httpd_resp_set_hdr(req, "X-Format", "rgb565le");
    err = httpd_resp_send(req, (const char *)px, (ssize_t)w * h * 2);
    free(px);
    return err;
}

// 串口截屏：没联网时也能看屏幕。输出 SNAP-BEGIN w h / base64（每行 57 字节原文）/ SNAP-END，
// host/serial_tool.py snap 能直接解。
static int cmd_snap(int argc, char **argv)
{
    uint16_t *px = NULL, w = 0, h = 0;
    esp_err_t err = display_snap(&px, &w, &h);
    if (err != ESP_OK) {
        printf("ERR snap %s\n", esp_err_to_name(err));
        return 0;
    }
    printf("SNAP-BEGIN %u %u\n", w, h);
    const uint8_t *p = (const uint8_t *)px;
    const size_t total = (size_t)w * h * 2;
    unsigned char out[80];
    for (size_t off = 0; off < total; off += 57) {
        size_t n = total - off < 57 ? total - off : 57, ol = 0;
        mbedtls_base64_encode(out, sizeof(out), &ol, p + off, n);
        out[ol] = 0;
        printf("%s\n", out);
    }
    printf("SNAP-END\n");
    fflush(stdout);
    free(px);
    return 0;
}

// 只在串口上：制造一次空指针崩溃，测试崩溃转储、连续崩溃进恢复固件
static int cmd_panic(int argc, char **argv)
{
    printf("panic in 100 ms\n");
    fflush(stdout);
    vTaskDelay(pdMS_TO_TICKS(100));
    *(volatile int *)0 = 0;
    return 0;
}

// 系统按键规则（stick_button 的系统过滤：先于应用、主机事件环、stick_hid 收到每个事件）。
// 返回 true 吞掉这个手势，应用与主机都收不到。
static bool on_button(button_event_t ev, void *ctx)
{
    // 按下时 HID 已解锁或在输出：这一按是急停（stick_hid 处理），按住多久都不进配网
    static bool s_press_is_stop;
    if (ev == BUTTON_DOWN) {
        s_press_is_stop = status_get(STATUS_HID_ARMED, NULL, NULL, 0) || status_get(STATUS_HID_ACTIVE, NULL, NULL, 0);
        ui_activity();
        if (s_hint_active && s_mode == CORE_KERNEL) {
            ESP_LOGW(TAG, "BOOT pressed during hint: switching to rescue");
            ota_boot_into("rescue");
        }
    } else if (ev == BUTTON_HOLD && !s_hint_active && !s_press_is_stop && !button_press_stop()) {
        if (net_wifi_provisioning()) {   // 配网中再按住 5 秒：退出配网
            ESP_LOGI(TAG, "hold 5 s: leave provisioning");
            net_provision_stop();
        } else {
            ESP_LOGI(TAG, "hold 5 s: provisioning");
            net_provision_start();
        }
    } else if ((ev == BUTTON_CLICK || ev == BUTTON_DOUBLE) && !s_press_is_stop && !button_press_stop()) {
        // 配对请求在等：单击允许、双击拒绝，归系统。急停的那一按（stick_hid 标记，含只排着队的应用输出）不算
        return net_pair_answer(ev == BUTTON_CLICK);
    }
    return false;
}

static void boot_hint_task(void *arg)
{
    for (int left = BOOT_HINT_MS / 1000; left > 0; left--) {
        status_set(STATUS_BOOT_HINT, left, NULL);
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
    s_hint_active = false;
    status_clear(STATUS_BOOT_HINT);
    vTaskDelete(NULL);
}

// 界面语言（docs/interfaces.md 第 4 节）：GET / POST /v1/lang，内核与恢复固件都有
static esp_err_t lang_reply(httpd_req_t *req)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "lang", ui_lang_code());
    cJSON_AddBoolToObject(o, "chosen", ui_lang_chosen());
    cJSON *all = cJSON_AddArrayToObject(o, "langs");
    cJSON_AddItemToArray(all, cJSON_CreateString("zh"));
    cJSON_AddItemToArray(all, cJSON_CreateString("en"));
    return net_reply_cjson(req, 200, o);
}

static esp_err_t lang_get_handler(httpd_req_t *req) { return lang_reply(req); }

static esp_err_t lang_post_handler(httpd_req_t *req)
{
    char *body;
    if (net_body_read_all(req, 128, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    const cJSON *l = j ? cJSON_GetObjectItemCaseSensitive(j, "lang") : NULL;
    esp_err_t err = cJSON_IsString(l) ? ui_lang_set_code(l->valuestring) : ESP_ERR_INVALID_ARG;
    cJSON_Delete(j);
    if (err == ESP_ERR_INVALID_ARG) return net_reply_error(req, 400, "bad_lang", "lang 要是 zh 或 en");
    if (err != ESP_OK && err != ESP_ERR_TIMEOUT) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    return lang_reply(req);
}

// 配网页经 stick_net 设语言（stick_net 不依赖界面组件，由这里接上）
static const char *net_lang_get(bool *chosen)
{
    if (chosen) *chosen = ui_lang_chosen();
    return ui_lang_code();
}

static esp_err_t net_lang_set(const char *code)
{
    esp_err_t err = ui_lang_set_code(code);
    return err == ESP_ERR_TIMEOUT ? ESP_OK : err;
}

static esp_err_t init_nvs(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_LOGW(TAG, "NVS erase: %s", esp_err_to_name(err));
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    return err;
}

// 恢复固件不链 stick_apps：时区直接读内核存的那份（stick_apps/apps_time.c，NVS apps/tz），只读。
// 救援没有对时，时钟只在从内核软重启、RTC 时间沿用过来时才有；没时区会按 UTC 显示。
static void rescue_tz_load(void)
{
    char tz[64] = "CST-8";
    nvs_handle_t h;
    if (nvs_open("apps", NVS_READONLY, &h) == ESP_OK) {
        size_t n = sizeof(tz);
        if (nvs_get_str(h, "tz", tz, &n) != ESP_OK) snprintf(tz, sizeof(tz), "CST-8");
        nvs_close(h);
    }
    setenv("TZ", tz, 1);
    tzset();
}

esp_err_t core_start(core_mode_t mode)
{
    s_mode = mode;
    const bool rescue = (mode == CORE_RESCUE);
    const ota_config_t ota_cfg = {.is_rescue = rescue};

    log_init(0);
    ESP_ERROR_CHECK(init_nvs());
    ESP_ERROR_CHECK(status_init());
    ota_boot_guard(&ota_cfg);
    if (rescue) rescue_tz_load();
    ui_lang_load();

    ESP_ERROR_CHECK(display_init(DISPLAY_LANDSCAPE));
    ESP_ERROR_CHECK(led_init());
    ESP_ERROR_CHECK(button_init());
    ESP_ERROR_CHECK(ui_init(rescue ? UI_MODE_RESCUE : UI_MODE_KERNEL, net_device_id()));
    if (rescue) status_set(STATUS_RESCUE_MODE, -1, NULL);

    if (!rescue) {
        s_hint_active = true;
        xTaskCreatePinnedToCore(boot_hint_task, "boot_hint", 3072, NULL, 4, NULL, 0);
    }
    ESP_ERROR_CHECK(button_set_filter(on_button, NULL));
    // 开机时已经按着 BOOT（例如插电时按住）也算
    if (!rescue && button_is_down()) ota_boot_into("rescue");

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    const net_config_t net_cfg = {.mode = rescue ? "rescue" : "kernel", .sta_timeout_s = 60,
                                   .lang_get = net_lang_get, .lang_set = net_lang_set};
    ESP_ERROR_CHECK(net_start(&net_cfg));
    ESP_ERROR_CHECK(ota_start(&ota_cfg));
    ESP_ERROR_CHECK(log_start_http());
    ESP_ERROR_CHECK(net_route(HTTP_GET, "/v1/snap", NET_AUTH_HMAC, snap_handler));
    ESP_ERROR_CHECK(net_route(HTTP_GET, "/v1/lang", NET_AUTH_HMAC, lang_get_handler));
    ESP_ERROR_CHECK(net_route(HTTP_POST, "/v1/lang", NET_AUTH_HMAC, lang_post_handler));
    console_register("snap", "截屏（base64）", cmd_snap);
    console_register("panic", "制造一次崩溃（测试用）", cmd_panic);
    ESP_ERROR_CHECK(console_start());

    ui_home_show(true);
    ESP_LOGI(TAG, "%s %s (%s) up as %s", rescue ? "rescue" : "kernel", ota_version(), ota_build_id(), net_device_id());
    return ESP_OK;
}
