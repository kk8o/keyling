// 界面风格的登记表、NVS ui/style 与切换（docs/interfaces.md 第 4 节「屏幕设置」；docs/ui-arch.md 第 0.1、2.4 节）。
// 只在内核：stick_apps 的 /v1/display 引用这里的函数才把本文件链接进来；ui_init 对 ui_theme_load 是弱引用。
// 恢复固件不链接本文件，A、C 主题与等宽字库也跟着丢掉，永远用 ui_theme_b、不读这个设置。
// 风格显示名（中英）放在接口层 stick_apps/apps_display.c：这个目录里的中文字面量会被 tools/gen_font.py 收进内置字库。
#include <string.h>
#include "esp_log.h"
#include "nvs.h"
#include "stick_display.h"
#include "stick_ui.h"
#include "ui_priv.h"
#include "ui_theme.h"
#include "ui_view.h"

static const char *TAG = "ui_theme";

#define NVS_NS  "ui"
#define NVS_KEY "style"
#define ID_MAX  16

// 登记顺序就是对外列出的顺序，默认的放最前。站长 12-02 定三种风格 A / B / C；水晶（ui_theme_default）只留作令牌默认值，
// 不再给人选（NVS 里存着 classic 的设备开机按「不认识」退回默认 b）
static const struct {
    const char *id;
    const ui_theme_t *theme;
} THEMES[] = {
    {UI_THEME_DEFAULT_ID, &ui_theme_b},   // B 柔光（默认）
    {"a", &ui_theme_a},                   // A 极简
    {"c", &ui_theme_c},                   // C 仪器
};
#define N_THEMES ((int)(sizeof(THEMES) / sizeof(THEMES[0])))

static int find(const char *id)
{
    for (int i = 0; id && i < N_THEMES; i++)
        if (strcmp(id, THEMES[i].id) == 0) return i;
    return -1;
}

int ui_theme_count(void) { return N_THEMES; }
const char *ui_theme_id_at(int i) { return i >= 0 && i < N_THEMES ? THEMES[i].id : NULL; }
bool ui_theme_known(const char *id) { return find(id) >= 0; }

const char *ui_theme_id(void)
{
    const ui_theme_t *t = g_ui_theme;
    for (int i = 0; i < N_THEMES; i++)
        if (THEMES[i].theme == t) return THEMES[i].id;
    return THEMES[0].id;
}

// ui_init 调（界面还没建，不用锁）。顺带挂上 A、C 的画法表（扁平 / 线描部件、刻度环、等宽字体……）：系统页与部件
// （恢复固件也链接）只经 g_ui_kit_ext 用它们，这些代码与等宽字库因此只在内核链接
void ui_theme_load(void)
{
    g_ui_kit_ext = &ui_kit_ext;
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) return;
    char v[ID_MAX];
    size_t n = sizeof(v);
    if (nvs_get_str(h, NVS_KEY, v, &n) == ESP_OK) {
        const int i = find(v);
        if (i >= 0) g_ui_theme = THEMES[i].theme;
        else ESP_LOGW(TAG, "NVS 里的风格 %s 不认识，用默认 %s", v, THEMES[0].id);
    }
    nvs_close(h);
}

esp_err_t ui_theme_set_id(const char *id)
{
    const int i = find(id);
    if (i < 0) return ESP_ERR_INVALID_ARG;
    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &h);
    if (err == ESP_OK) {
        err = nvs_set_str(h, NVS_KEY, THEMES[i].id);
        if (err == ESP_OK) err = nvs_commit(h);
        nvs_close(h);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "存 NVS 失败：%s", esp_err_to_name(err));
        return err;
    }
    if (THEMES[i].theme == g_ui_theme) return ESP_OK;
    if (!display_lock(2000)) return ESP_ERR_TIMEOUT;
    g_ui_theme = THEMES[i].theme;   // LVGL 任务只在持锁时读主题
    ui_rebuild(UI_REBUILD_THEME);
    display_unlock();
    ESP_LOGI(TAG, "界面风格 %s", THEMES[i].id);
    return ESP_OK;
}
