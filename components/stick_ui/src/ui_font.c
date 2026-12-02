// 字体：四档内置子集（tools/gen_font.py 生成）与挂上去的完整字库；另有一档展示数字（ui_font_display）。
#include "esp_log.h"
#include "ui_priv.h"

static const char *TAG = "ui";

LV_FONT_DECLARE(ui_font_20);
LV_FONT_DECLARE(ui_font_24);
LV_FONT_DECLARE(ui_font_32);
LV_FONT_DECLARE(ui_font_48);
LV_FONT_DECLARE(ui_font_72);

// 内置子集字体的内存副本：完整字库从存储区载入后挂到 fallback 上（子集 → 完整字库 → 基础回落）。
// 基础回落：20、24 档是同号 Montserrat（图标）；32 档用 Montserrat 24 的图标；
// 48 档子集只有数字，没有完整字库时其它字回落到 32 档，再到图标。
// 救援固件关掉 Montserrat 24（分区紧），24、32 档的图标也回落到 20 号。
#if CONFIG_LV_FONT_MONTSERRAT_24
#define ICON_FONT_BIG (&lv_font_montserrat_24)
#else
#define ICON_FONT_BIG (&lv_font_montserrat_20)
#endif
enum { F20, F24, F32, F48, F_COUNT };
static const int s_font_size[F_COUNT] = {UI_FONT_SMALL, UI_FONT_BODY, UI_FONT_TITLE, UI_FONT_HUGE};
static lv_font_t s_font[F_COUNT];
static const lv_font_t *s_font_base[F_COUNT];
static bool s_font_ready;

static void fonts_prepare(void)
{
    if (s_font_ready) return;
    s_font[F20] = ui_font_20;
    s_font[F24] = ui_font_24;
    s_font[F32] = ui_font_32;
    s_font[F48] = ui_font_48;
    s_font_base[F20] = &lv_font_montserrat_20;
    s_font_base[F24] = ICON_FONT_BIG;
    s_font_base[F32] = ICON_FONT_BIG;
    s_font_base[F48] = &s_font[F32];
    for (int i = 0; i < F_COUNT; i++) s_font[i].fallback = s_font_base[i];
    s_font_ready = true;
}

static int font_slot(int size)
{
    int slot = F20;
    for (int i = 0; i < F_COUNT; i++)
        if (size >= s_font_size[i]) slot = i;
    return slot;
}

const lv_font_t *ui_font(int size)
{
    fonts_prepare();
    return &s_font[font_slot(size)];
}

void ui_font_register(int size, lv_font_t *full)
{
    fonts_prepare();
    const int i = font_slot(size);
    if (s_font_size[i] != size) {
        ESP_LOGW(TAG, "ui_font_register: unsupported size %d", size);
        return;
    }
    // 48 档的完整字库本身就全，基础回落只要图标
    if (full && !full->fallback) full->fallback = i == F48 ? ICON_FONT_BIG : s_font_base[i];
    s_font[i].fallback = full ? full : s_font_base[i];
    lv_obj_report_style_change(NULL);  // 已有标签按新字形重排
}

// 展示数字（主屏时钟）：不在 ui_font(size) 的阶梯里，单独取。只有内核的主屏视图调它，恢复固件里没人引用，
// 这个函数与 ui_font_72 都被链接器丢掉（分区紧）。子集只有数字与 : / % -，其它字回落到 48 档（再到完整字库）
const lv_font_t *ui_font_display(void)
{
    static lv_font_t f;
    if (!f.get_glyph_dsc) {
        fonts_prepare();
        f = ui_font_72;
        f.fallback = &s_font[F48];
    }
    return &f;
}
