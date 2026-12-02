// 配对请求页（docs/web.md 第 6 节；样张 tools/ui_styles.py 的 pair()，out/ui/styles/B/11-pair、12-pair-agent，英文 B-en）：
// 半透明卡片里左上渐变圆 + 锁、「配对请求」与请求方名字，左下「单击 BOOT 允许 / 双击拒绝」，右侧 48 号 4 位数字，底部 30 秒倒计时条。
// A（out/ui/styles/A/11-pair）：细线卡片、深灰实心圆 + 白锁、白色细线倒计时；C：线框卡片、主色方框 + 主色锁、等宽数字、格子倒计时，
// 短英文名字（如 Claude Code）等宽。卡片、倒计时条的画法由 ui_kit 按风格换，这里只管徽记与字体。
// 只在内核：kernel 的 main 调 ui_pair_page_enable() 经 ui_page_set 挂上；恢复固件不调，这个文件链接时整个丢掉（恢复固件没余量）。
// 开机页（ui_page_boot.c）也只在内核，借这里的强引用链接进来（ui_pages.c 里对它是弱引用）。
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"
#include "ui_view.h"

lv_color_t ui_badge_plain(lv_obj_t *ball, lv_color_t c, bool main);   // ui_pages.c

#define CARD_X     10
#define CARD_Y     30
#define CARD_W     300
#define CARD_H     136
#define TXT_X      24    // 左下两行与倒计时条的左边
#define HEAD_X     62    // 标题与名字的左边
#define CODE_R     294   // 配对码右沿
#define WAIT_MS    30000

static lv_obj_t *s_name, *s_code, *s_tube;
static uint32_t s_t0;          // 这次请求开始显示的时刻
static int32_t s_last_pct = -1;

static void pair_build(lv_obj_t *p)
{
    const uint8_t sf = ui_theme()->surface;
    ui_card(p, CARD_X, UI_PAGE_Y(CARD_Y), CARD_W, CARD_H);
    // 徽记：B 渐变圆（冰蓝 → 靛紫）+ 白锁；A 深灰实心圆 + 白锁；C 主色细方框 + 主色锁
    lv_obj_t *ball = ui_box(p);
    lv_obj_set_size(ball, 32, 32);
    lv_obj_set_pos(ball, 36 - 16, UI_PAGE_Y(58) - 16);
    lv_color_t ink = lv_color_white();
    if (sf >= UI_SURFACE_FLAT) {
        ink = ui_badge_plain(ball, UI_C_ACCENT, true);   // 本页只在内核，直接调
    } else {
        lv_obj_set_style_radius(ball, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_color(ball, UI_C_ACCENT, 0);
        lv_obj_set_style_bg_grad_color(ball, UI_C_ACCENT2, 0);
        lv_obj_set_style_bg_grad_dir(ball, LV_GRAD_DIR_VER, 0);
        lv_obj_set_style_bg_opa(ball, LV_OPA_COVER, 0);
    }
    lv_obj_t *ic = ui_icon(ball, UI_IC_LOCK, 18, ink);
    lv_obj_align(ic, LV_ALIGN_CENTER, 0, 1);

    const int32_t hw = CARD_X + CARD_W - 14 - HEAD_X;
    ui_label_run(p, UI_FONT_SMALL, UI_C_T1, L("配对请求", "Pairing request"), HEAD_X, UI_PAGE_Y(54), hw);
    s_name = ui_label_run(p, UI_FONT_SMALL, UI_C_T2, "", HEAD_X, UI_PAGE_Y(78), hw);
    // 第一行左边到数字前（数字约 100 px 宽）；第二行在数字基线下面，可以占满卡片宽
    lv_obj_t *al = ui_label_run(p, UI_FONT_SMALL, UI_C_T1, L("单击 BOOT 允许", "Click to allow"), TXT_X, UI_PAGE_Y(116), 160);
    ui_label_font(al, ui_font(UI_FONT_SMALL), TXT_X, UI_PAGE_Y(116));   // 操作提示一律 Noto（C 的等宽英文太宽）
    ui_label_run(p, UI_FONT_SMALL, UI_C_T3, L("双击拒绝", "Double-click to deny"), TXT_X, UI_PAGE_Y(144),
                CODE_R + 2 - TXT_X);
    s_code = ui_label_run(p, UI_FONT_HUGE, UI_C_ACCENT, "", CODE_R - 130, UI_PAGE_Y(124), 130);
    ui_label_font(s_code, ui_font_c(UI_FONT_HUGE), CODE_R - 130, UI_PAGE_Y(124));
    lv_obj_set_style_text_align(s_code, LV_TEXT_ALIGN_RIGHT, 0);
    s_tube = ui_tube(p, TXT_X, UI_PAGE_Y(154), CODE_R + 2 - TXT_X, 4, UI_C_ACCENT);
    s_last_pct = -1;
}

// detail = 「4 位数字\t名字」（net_pair.c）；数字变了就是新的请求，倒计时从头算（随后的 pair_tick 画满）
static void pair_set(int32_t value, const char *detail, uint32_t now_ms)
{
    (void)value;
    char code[8] = "";
    const char *tab = strchr(detail, '\t');
    size_t n = tab ? (size_t)(tab - detail) : strlen(detail);
    if (n >= sizeof(code)) n = sizeof(code) - 1;
    memcpy(code, detail, n);
    code[n] = 0;
    ui_run_text(s_code, code);
    ui_run_text(s_name, tab ? tab + 1 : "");
    ui_label_font(s_name, ui_font_tf(UI_FONT_SMALL, tab ? tab + 1 : ""), HEAD_X, UI_PAGE_Y(78));
    s_t0 = now_ms;
    s_last_pct = -1;
}

// 页面显示期间每个周期（在 pair_set 之后）
static void pair_tick(const ui_model_t *m, uint32_t now_ms)
{
    (void)m;
    if (!s_tube) return;
    const uint32_t el = now_ms - s_t0;
    const int32_t pct = el >= WAIT_MS ? 0 : (int32_t)((WAIT_MS - el) * 100 / WAIT_MS);
    if (pct == s_last_pct) return;
    s_last_pct = pct;
    ui_tube_set(s_tube, pct, false);
}

static void pair_gone(void) { s_name = s_code = s_tube = NULL; }

static const ui_page_t s_page = {
    .view = {.name = "page.pair", .layer = UI_LAYER_TOP, .build = pair_build, .update = pair_tick, .destroy = pair_gone},
    .set = pair_set,
};

void ui_pair_page_enable(void)
{
    ui_page_set(STATUS_PAIRING, &s_page);
    ui_page_set(STATUS_BOOT_HINT, &ui_page_boot);   // 与内置表里的是同一页；这一处强引用把开机页链接进内核
}
