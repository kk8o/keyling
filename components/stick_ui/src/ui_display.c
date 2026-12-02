// 屏幕设置：亮度、调暗、关背光（docs/ui-arch.md 第 2.7 节）。NVS ui/bl、ui/dim、ui/off；内存里一份副本给 ui_model 每 tick 读。
#include "ui_display.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "nvs.h"
#include "stick_ui.h"

static const char *TAG = "ui_display";

#define NVS_NS "ui"

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static ui_display_cfg_t s_cfg = UI_DISPLAY_DEFAULT;
static bool s_loaded;

static void load(void)
{
    ui_display_cfg_t c = UI_DISPLAY_DEFAULT;
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) == ESP_OK) {
        uint8_t bl;
        uint32_t v;
        if (nvs_get_u8(h, "bl", &bl) == ESP_OK) c.brightness = bl;
        if (nvs_get_u32(h, "dim", &v) == ESP_OK) c.dim_s = v;
        if (nvs_get_u32(h, "off", &v) == ESP_OK) c.off_s = v;
        nvs_close(h);
    }
    if (ui_display_check(&c) != UI_DISPLAY_OK) {   // 存坏了：按出厂值
        ESP_LOGW(TAG, "NVS 里的屏幕设置不合规，用出厂值");
        c = (ui_display_cfg_t)UI_DISPLAY_DEFAULT;
    }
    taskENTER_CRITICAL(&s_mux);
    if (!s_loaded) {
        s_cfg = c;
        s_loaded = true;
    }
    taskEXIT_CRITICAL(&s_mux);
}

void ui_display_get(ui_display_cfg_t *out)
{
    if (!s_loaded) load();
    taskENTER_CRITICAL(&s_mux);
    *out = s_cfg;
    taskEXIT_CRITICAL(&s_mux);
}

static bool idle_ok(uint32_t s) { return s == 0 || (s >= UI_DISPLAY_IDLE_MIN_S && s <= UI_DISPLAY_IDLE_MAX_S); }

ui_display_why_t ui_display_check(const ui_display_cfg_t *c)
{
    if (c->brightness < UI_DISPLAY_BRIGHTNESS_MIN || c->brightness > UI_DISPLAY_BRIGHTNESS_MAX)
        return UI_DISPLAY_BAD_BRIGHTNESS;
    if (!idle_ok(c->dim_s)) return UI_DISPLAY_BAD_DIM;
    if (!idle_ok(c->off_s)) return UI_DISPLAY_BAD_OFF;
    if (c->dim_s && c->off_s && c->off_s <= c->dim_s) return UI_DISPLAY_BAD_ORDER;
    return UI_DISPLAY_OK;
}

esp_err_t ui_display_set(const ui_display_cfg_t *c)
{
    if (!c || ui_display_check(c) != UI_DISPLAY_OK) return ESP_ERR_INVALID_ARG;
    if (!s_loaded) load();
    taskENTER_CRITICAL(&s_mux);
    s_cfg = *c;
    taskEXIT_CRITICAL(&s_mux);
    ui_activity();   // 新亮度马上看得到（关着的屏也点亮）
    ESP_LOGI(TAG, "屏幕设置：亮度 %u%%，%lu 秒调暗，%lu 秒关", c->brightness, (unsigned long)c->dim_s,
             (unsigned long)c->off_s);
    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    err = nvs_set_u8(h, "bl", c->brightness);
    if (err == ESP_OK) err = nvs_set_u32(h, "dim", c->dim_s);
    if (err == ESP_OK) err = nvs_set_u32(h, "off", c->off_s);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    if (err != ESP_OK) ESP_LOGE(TAG, "存 NVS 失败：%s", esp_err_to_name(err));
    return err;
}
