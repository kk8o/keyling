// 界面语言：NVS ui/lang 存 "zh" / "en"；没存过按中文（chosen = false）。内核与恢复固件共用这一份。
// 规则见 docs/interfaces.md 第 4 节「界面语言」。
#include <string.h>
#include "esp_log.h"
#include "nvs.h"
#include "stick_display.h"
#include "ui_priv.h"
#include "ui_view.h"

static const char *TAG = "ui_lang";

#define NVS_NS  "ui"
#define NVS_KEY "lang"

static volatile ui_lang_t s_lang = UI_LANG_ZH;
static volatile bool s_chosen = false;

static const char *const CODES[UI_LANG_COUNT] = {"zh", "en"};

ui_lang_t ui_lang(void) { return s_lang; }
bool ui_lang_chosen(void) { return s_chosen; }
const char *ui_lang_code(void) { return CODES[s_lang]; }

bool ui_lang_parse(const char *code, ui_lang_t *out)
{
    if (!code) return false;
    for (int i = 0; i < UI_LANG_COUNT; i++) {
        if (strcmp(code, CODES[i]) == 0) {
            if (out) *out = (ui_lang_t)i;
            return true;
        }
    }
    return false;
}

void ui_lang_load(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return;
    char v[8];
    size_t n = sizeof(v);
    ui_lang_t l;
    if (nvs_get_str(h, NVS_KEY, v, &n) == ESP_OK && ui_lang_parse(v, &l)) {
        s_lang = l;
        s_chosen = true;
    }
    nvs_close(h);
}

// stick_ui.c 里有真正的实现（各槽视图按新语言重建、当前系统页重建）；没链接到时什么也不做
__attribute__((weak)) void ui_rebuild(ui_rebuild_why_t why) { (void)why; }

esp_err_t ui_lang_set_code(const char *code)
{
    ui_lang_t l;
    if (!ui_lang_parse(code, &l)) return ESP_ERR_INVALID_ARG;
    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (err == ESP_OK) {
        err = nvs_set_str(h, NVS_KEY, CODES[l]);
        if (err == ESP_OK) err = nvs_commit(h);
        nvs_close(h);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "存 NVS 失败：%s", esp_err_to_name(err));
        return err;
    }
    const bool changed = (l != s_lang);
    s_lang = l;
    s_chosen = true;
    ESP_LOGI(TAG, "界面语言 %s", CODES[l]);
    if (changed) {
        if (!display_lock(2000)) return ESP_ERR_TIMEOUT;
        ui_rebuild(UI_REBUILD_LANG);
        display_unlock();
    }
    return ESP_OK;
}
