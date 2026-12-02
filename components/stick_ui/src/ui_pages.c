// 系统页的查表与换页：按 status_id 找到页（ui_page_t），换页时重建、放入场动画；其它 PAGE 状态用通用页。
// 底色容器整屏铺在 layer_top 上（状态栏透出背景画在它上面，主屏在 0–24 画了什么都被盖住）；
// 页内容在状态栏下方 320×148（开机页整屏 320×172），只在 LVGL 任务里调用。
// 各页在 ui_page_*.c（开机、配网、更新、找设备、重启），配对页在 ui_pair.c（只在内核，经 ui_page_set 挂上）。
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"
#include "ui_view.h"

static lv_obj_t *s_page;           // 页面容器（整屏底色）
static int s_cur = -1;              // 当前页的状态 id
static int32_t s_value = -2;
static char s_detail[STATUS_DETAIL_MAX] = "\x01";
static bool s_visible;
static const ui_page_t *s_cur_page;       // 当前页
static int s_built_lang = -1;             // 当前页建的时候的语言（ui_lang() | 选过 ? 2 : 0），变了就重建
static bool s_quiet;                      // 换语言重建：不放入场动画、不重置开机倒计时
static const ui_page_t *s_set[STATUS__COUNT];   // ui_page_set 登记的页（只在内核：配对页）

// 开机页只在内核（ui_page_boot.c 开头）：这里是弱引用，不会把它拉进链接；恢复固件里是 NULL，退回通用页
// （恢复固件本来不显示开机提示）。内核经 ui_pair_page_enable 的强引用链接进来，从开机第一帧就用它
extern const ui_page_t ui_page_boot __attribute__((weak));

// 内置页
static const ui_page_t *const s_builtin[STATUS__COUNT] = {
    [STATUS_BOOT_HINT] = &ui_page_boot,    [STATUS_PROVISIONING] = &ui_page_prov,
    [STATUS_OTA_RECEIVING] = &ui_page_ota, [STATUS_IDENTIFY] = &ui_page_identify,
    [STATUS_REBOOTING] = &ui_page_reboot,
};

// A、C 的标题徽记（通用页、配对页；只在内核，经 g_ui_kit_ext->badge 调）：A 深灰实心圆，图标白（语义色时用本色）；
// C 本色细方框、本色图标。返回图标色
lv_color_t ui_badge_plain(lv_obj_t *ball, lv_color_t c, bool main)
{
    if (ui_theme()->surface == UI_SURFACE_LINE) {
        lv_obj_set_style_border_width(ball, 1, 0);
        lv_obj_set_style_border_color(ball, c, 0);
        return c;
    }
    lv_obj_set_style_radius(ball, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(ball, UI_C_SURF2, 0);
    lv_obj_set_style_bg_opa(ball, LV_OPA_COVER, 0);
    return main ? UI_C_T1 : c;
}

// ---------- 通用页：渐变圆 + 白色图标、标题、说明（样张 14-generic） ----------
static lv_obj_t *s_g_detail;

static void generic_build(lv_obj_t *p)
{
    const status_id_t id = (status_id_t)s_cur;
    const lv_color_t c = ui_color_of(id);
    // 渐变圆：主色是冰蓝 → 靛紫（同官网）、白图标；语义色（琥珀、红、绿）用纯色、深色图标
    // A、C 见 ui_badge_plain（只在内核）
    const bool main = lv_color_eq(c, UI_C_ACCENT);
    lv_obj_t *ball = ui_box(p);
    lv_obj_set_size(ball, 44, 44);
    lv_obj_set_pos(ball, UI_W / 2 - 22, UI_PAGE_Y(70) - 22);
    lv_color_t ink = main ? lv_color_white() : UI_C_INK;
    if (ui_theme()->surface >= UI_SURFACE_FLAT && g_ui_kit_ext) {
        ink = g_ui_kit_ext->badge(ball, c, main);
    } else {
        lv_obj_set_style_radius(ball, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_color(ball, c, 0);
        lv_obj_set_style_bg_grad_color(ball, main ? UI_C_ACCENT2 : c, 0);
        lv_obj_set_style_bg_grad_dir(ball, LV_GRAD_DIR_VER, 0);
        lv_obj_set_style_bg_opa(ball, LV_OPA_COVER, 0);
    }
    lv_obj_t *ic = ui_icon(ball, ui_icon_of(id), 24, ink);
    lv_obj_align(ic, LV_ALIGN_CENTER, 0, 1);
    ui_label_run_center(p, UI_FONT_BODY, UI_C_T1, ui_status_text(id), UI_PAGE_Y(122));
    s_g_detail = ui_label_run_center(p, UI_FONT_SMALL, UI_C_T2, "", UI_PAGE_Y(150));
}

static void generic_set(int32_t value, const char *detail, uint32_t now)
{
    (void)value;
    (void)now;
    ui_run_text(s_g_detail, ui_detail_text((status_id_t)s_cur, detail));
}

static void generic_gone(void) { s_g_detail = NULL; }

static const ui_page_t s_generic = {
    .view = {.name = "page", .layer = UI_LAYER_TOP, .build = generic_build, .destroy = generic_gone},
    .set = generic_set,
};

static const ui_page_t *page_of(status_id_t id)
{
    if (s_set[id]) return s_set[id];
    return s_builtin[id] ? s_builtin[id] : &s_generic;
}

void ui_page_set(status_id_t id, const ui_page_t *p) { s_set[id] = p; }

bool ui_pages_quiet(void) { return s_quiet; }

// ---------- 入口 ----------
void ui_pages_init(void)
{
    s_page = ui_box(lv_layer_top());
    lv_obj_set_size(s_page, UI_W, UI_H);
    ui_bg(s_page, 0, UI_H);
    lv_obj_set_hidden(s_page, true);
}

static void pages_hide(void)
{
    if (!s_visible) return;
    s_visible = false;
    lv_obj_set_hidden(s_page, true);
    lv_obj_clean(s_page);
    if (s_cur_page && s_cur_page->view.destroy) s_cur_page->view.destroy();
    s_cur_page = NULL;
    s_cur = -1;
}

// id 变了（或语言变了）就重建，否则只在 value / detail 变了时更新；页的 update（tick）每个周期都调
static void pages_show(const ui_model_t *m, status_id_t id, int32_t value, const char *detail, uint32_t now)
{
    bool rebuilt = false;
    // 语言变了（或配网页上第一次有人选了语言）就重建同一页
    const int lang = (int)ui_lang() | (ui_lang_chosen() ? 2 : 0);
    if ((int)id != s_cur || lang != s_built_lang) {
        s_quiet = (int)id == s_cur;
        // 开机页整屏（状态栏不显示），其它页在状态栏下方
        const bool full = id == STATUS_BOOT_HINT;
        const int32_t y0 = full ? 0 : UI_BAR_H;
        lv_obj_clean(s_page);
        if (s_cur_page && s_cur_page->view.destroy) s_cur_page->view.destroy();
        s_cur_page = page_of(id);
        s_cur = id;
        lv_obj_t *body = ui_box(s_page);   // 当前页内容，换页时整体滑入
        lv_obj_set_pos(body, 0, y0);
        lv_obj_set_size(body, UI_W, UI_H - y0);
        s_cur_page->view.build(body);
        if (!full && !s_quiet) ui_anim_enter(body, 8, 0);   // 开机页有自己的入场
        s_built_lang = lang;
        s_quiet = false;
        rebuilt = true;
    }
    if (!s_visible) {
        s_visible = true;
        lv_obj_set_hidden(s_page, false);
    }
    const ui_page_t *p = s_cur_page;
    if (rebuilt || value != s_value || strcmp(detail, s_detail) != 0) {
        s_value = value;
        snprintf(s_detail, sizeof(s_detail), "%s", detail);
        if (p->set) p->set(value, detail, now);
    }
    if (p->view.update) p->view.update(m, now);   // 配网页图标与底行轮换、配对页倒计时
}

void ui_pages_update(const ui_model_t *m, uint32_t now)
{
    if (m->page.id < 0) pages_hide();
    else pages_show(m, (status_id_t)m->page.id, m->page.value, m->page.detail, now);
}

// 当前页（s_cur）立即重建：同一页，pages_show 当安静重建
static void rebuild_cur(uint32_t now)
{
    char detail[STATUS_DETAIL_MAX];
    snprintf(detail, sizeof(detail), "%s", s_detail);   // pages_show 会改写 s_detail，先拷出来
    s_built_lang = -1;
    pages_show(ui_model_get(), (status_id_t)s_cur, s_value, detail, now);
}

// 换语言：正在显示的系统页按新语言立即重建（不放入场动画）
void ui_pages_rebuild(uint32_t now)
{
    if (s_visible && s_cur >= 0) rebuild_cur(now);
}

// 换主题：layer_top 已整层清空（页面容器与当前页的对象都没了）。按新主题建容器（底色），正在显示的页同换语言一样
// 立即重建：同一页算「安静重建」，不放入场动画、开机页倒计时接着走
void ui_pages_theme(uint32_t now)
{
    if (s_cur_page && s_cur_page->view.destroy) s_cur_page->view.destroy();
    s_cur_page = NULL;
    const bool shown = s_visible && s_cur >= 0;
    s_visible = false;
    ui_pages_init();
    if (shown) rebuild_cur(now);
    else s_cur = -1;
}
