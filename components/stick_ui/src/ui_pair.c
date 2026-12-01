// 配对请求页（docs/web.md 第 6 节；样张 tools/ui_mockup.py --crystal 的 11-pair）：
// 卡片里左上水晶锁 + 「配对请求」+ 请求方名字，左下「单击 BOOT 允许 / 双击拒绝」，右侧 48 号 4 位数字，底部 30 秒倒计时管。
// 英文版见样张 out/ui/crystal-en/11-pair（--lang en）。
// 只在内核：kernel 的 main 调 ui_pair_page_enable() 挂上钩子；恢复固件不调，这个文件链接时整个丢掉（恢复固件没余量）。
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"

#define PAGE_Y(y)  ((y) - UI_BAR_H)
#define CARD_X     UI_M
#define CARD_Y     (UI_BAR_H + 8)
#define CARD_W     (UI_W - 2 * UI_M)
#define CARD_H     (UI_H - UI_BAR_H - 16)
#define WAIT_MS    30000

static lv_obj_t *s_name, *s_code, *s_tube;
static uint32_t s_t0;          // 这次请求开始显示的时刻
static int32_t s_last_pct = -1;

static lv_obj_t *label_at(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w)
{
    lv_obj_t *l = ui_label(p, ui_font(size), c, txt);
    if (w > 0) {
        lv_obj_set_width(l, w);
        lv_label_set_long_mode(l, LV_LABEL_LONG_MODE_DOTS);
        ui_label_lines(l, 1);
    }
    ui_label_base(l, x, base);
    return l;
}

static void pair_build(lv_obj_t *p)
{
    const int32_t x = CARD_X, y = PAGE_Y(CARD_Y);
    ui_card(p, x, y, CARD_W, CARD_H);
    lv_obj_t *lock = ui_crystal(p, x + 12, y + 14, 36, 36, 11, UI_C_ACCENT, UI_XTL_GLOW);
    lv_obj_t *ic = ui_icon(lock, UI_IC_LOCK, 20, ui_on_color(UI_C_ACCENT));
    lv_obj_center(ic);
    label_at(p, UI_FONT_SMALL, UI_C_T1, L("配对请求", "Pairing request"), x + 58, y + 30, CARD_W - 58 - 14);
    s_name = label_at(p, UI_FONT_SMALL, UI_C_T2, "", x + 58, y + 50, CARD_W - 58 - 14);
    if (ui_lang() == UI_LANG_EN) {
        // 英文长：第一行左边只有 150 px（右边是 48 号数字）；第二行放到数字基线下面、可以占满卡片宽，倒计时管下移 6 px
        label_at(p, UI_FONT_SMALL, UI_C_T1, "Click to allow", x + 14, y + 86, 150);
        label_at(p, UI_FONT_SMALL, UI_C_T3, "Double-click to deny", x + 14, y + 113, CARD_W - 28);
    } else {
        label_at(p, UI_FONT_SMALL, UI_C_T1, "单击 BOOT 允许", x + 14, y + 82, 150);
        label_at(p, UI_FONT_SMALL, UI_C_T3, "双击拒绝", x + 14, y + 104, 150);
    }
    s_code = label_at(p, UI_FONT_HUGE, UI_C_ACCENT, "", x + CARD_W - 14 - 130, y + 96, 130);
    lv_obj_set_style_text_align(s_code, LV_TEXT_ALIGN_RIGHT, 0);
    s_tube = ui_tube(p, x + 14, y + CARD_H - (ui_lang() == UI_LANG_EN ? 10 : 16), CARD_W - 28, 6, UI_C_ACCENT);
    s_last_pct = -1;
}

// detail = 「4 位数字\t名字」（net_pair.c）；数字变了就是新的请求，倒计时从头算
static void pair_update(const char *detail, uint32_t now_ms)
{
    char code[8] = "";
    const char *tab = strchr(detail, '\t');
    size_t n = tab ? (size_t)(tab - detail) : strlen(detail);
    if (n >= sizeof(code)) n = sizeof(code) - 1;
    memcpy(code, detail, n);
    code[n] = 0;
    lv_label_set_text(s_code, code);
    lv_label_set_text(s_name, tab ? tab + 1 : "");
    s_t0 = now_ms;
    s_last_pct = -1;
}

static void pair_tick(uint32_t now_ms)
{
    if (!s_tube) return;
    const uint32_t el = now_ms - s_t0;
    const int32_t pct = el >= WAIT_MS ? 0 : (int32_t)((WAIT_MS - el) * 100 / WAIT_MS);
    if (pct == s_last_pct) return;
    s_last_pct = pct;
    ui_tube_set(s_tube, pct, false);
}

static void pair_gone(void) { s_name = s_code = s_tube = NULL; }

static const ui_page_hooks_t s_hooks = {.build = pair_build, .update = pair_update, .tick = pair_tick, .gone = pair_gone};

void ui_pair_page_enable(void) { g_ui_pair = &s_hooks; }
