// 状态栏（layer_top，不铺底，透出背景）：左名字（恢复模式时前面加琥珀徽章），右 18 号图标从右往左排，最高优先级贴右；
// 待确认倒计时是冰蓝小胶囊。样张 tools/ui_styles.py 的 status_bar（out/ui/styles/B/）。图标由 ui_model 选好（bar 段），这里只摆。
// 只在系统页、应用、恢复固件主页上显示：内核的主屏（主页、监视页）不要状态栏，联网等信息收在主屏自己的版式里。
// 三种风格同一版式；徽章、胶囊的画法由 ui_kit 按风格换，C 的名字是短英文时用等宽字体（ui_font_tf）。
#include <stdio.h>
#include <string.h>
#include "ui_priv.h"
#include "ui_view.h"

#define BAR_SLOTS UI_MODEL_BAR_SLOTS
#define BAR_BASE  18   // 名字基线
#define BAR_RIGHT 309  // 最右图标的右沿（中心 x = 300）
#define BADGE_X   10
#define BAR_IC    18
#define BAR_GAP   8    // 图标间距（中心距 26）
#define PILL_H    19

static lv_obj_t *s_bar, *s_badge, *s_name_lbl, *s_pill, *s_pill_lbl;
static lv_obj_t *s_slot[BAR_SLOTS];
static char s_name_shown[UI_MON_NAME_MAX + 1];   // 状态栏左边现在显示的名字
static int32_t s_badge_w;

static void bar_build(lv_obj_t *parent)
{
    s_bar = ui_box(parent);
    lv_obj_set_size(s_bar, UI_W, UI_BAR_H);
    lv_obj_set_overflow_visible(s_bar, true);   // 徽标投光伸到栏外

    const char *badge = ui_status_text(STATUS_RESCUE_MODE);
    s_badge = ui_chip(s_bar, BADGE_X, 1, UI_C_AMBER, badge);
    s_badge_w = ui_chip_width(badge);
    lv_obj_set_hidden(s_badge, true);

    const char *name = ui_name();
    s_name_lbl = ui_label(s_bar, ui_font_tf(UI_FONT_SMALL, name), UI_C_T2, name);
    snprintf(s_name_shown, sizeof(s_name_shown), "%s", name);
    ui_label_marquee(s_name_lbl);   // 名字（宏名、应用名）放不下就滚，不加省略号
    ui_marquee_text(s_name_lbl, name);
    ui_label_lines(s_name_lbl, 1);
    ui_label_base(s_name_lbl, UI_M, BAR_BASE);

    for (int i = 0; i < BAR_SLOTS; i++) {
        s_slot[i] = ui_icon(s_bar, UI_IC_NONE, BAR_IC, UI_C_T2);
        lv_obj_set_y(s_slot[i], 12 - BAR_IC / 2);
    }

    // 待确认倒计时：半透明冰蓝小胶囊，刷新图标 + 秒数
    s_pill = ui_box(s_bar);
    lv_obj_set_overflow_visible(s_pill, true);
    lv_obj_set_pos(s_pill, 0, 3);
    lv_obj_set_height(s_pill, PILL_H);
    lv_obj_set_style_radius(s_pill, ui_theme()->surface == UI_SURFACE_LINE ? UI_R_SMALL : LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(s_pill, UI_C_ACCENT, 0);
    lv_obj_set_style_bg_opa(s_pill, 46, 0);
    lv_obj_set_pos(ui_icon(s_pill, UI_IC_REFRESH, BAR_IC, UI_C_ACCENT), 3, 0);
    s_pill_lbl = ui_label_at(s_pill, UI_FONT_SMALL, UI_C_ACCENT, "", 24, BAR_BASE - 3, 0);
    lv_obj_set_hidden(s_pill, true);
}

// 换主题：layer_top 整层清空后 build 重来（build 不留旧缓存：名字由 build 定，其余每 tick 跟对象本身比）
static void bar_destroy(void)
{
    s_bar = s_badge = s_name_lbl = s_pill = s_pill_lbl = NULL;
    for (int i = 0; i < BAR_SLOTS; i++) s_slot[i] = NULL;
}

// 换语言：只有恢复模式徽标带字（名字、图标不动，跑马灯接着滚）。换主题不走这里（整体 destroy → build）
static void bar_rebuild(ui_rebuild_why_t why)
{
    (void)why;
    const char *badge = ui_status_text(STATUS_RESCUE_MODE);
    ui_chip_set(s_badge, UI_C_AMBER, badge);
    s_badge_w = ui_chip_width(badge);
}

// 状态栏图标与颜色
static ui_icon_t bar_icon(int id, uint32_t now, lv_color_t *c)
{
    switch (id) {
    case STATUS_WIFI_UP:         *c = UI_C_T2; return UI_IC_WIFI3;
    case STATUS_WIFI_CONNECTING: *c = UI_C_T2; return (ui_icon_t)(UI_IC_WIFI1 + now / 400 % 3);   // 格数 1→2→3 循环
    case STATUS_WIFI_OFFLINE:    *c = UI_C_T3; return UI_IC_WIFI0;
    case STATUS_HID_ARMED:       *c = UI_C_AMBER; return UI_IC_UNLOCK;
    case STATUS_HID_ACTIVE:      *c = UI_C_AMBER; return UI_IC_KEYBOARD;
    case STATUS_FAULT:           *c = UI_C_RED; return UI_IC_ALERT;
    case STATUS_OTA_PENDING:     *c = UI_C_ACCENT; return UI_IC_REFRESH;   // 没有倒计时
    default:                     *c = ui_color_of(id); return ui_icon_of(id);
    }
}

static void bar_update(const ui_model_t *m, uint32_t now)
{
    // 不显示：开机页整屏；没有系统页时的内核主屏（监视页、主页槽不是恢复固件那种主页）
    const ui_cover_t *cov = ui_cover_get(UI_SLOT_MONITOR);
    const bool mon = m->mon.visible && cov;
    const bool main_screen = m->page.id < 0 && (mon || (m->home.want && ui_view_get(UI_SLOT_HOME) != &ui_view_home));
    lv_obj_set_hidden(s_bar, m->page.fullscreen || main_screen);
    if (m->page.fullscreen || main_screen) return;

    // 监视页显示时，名字换成它给的（宏名、「实时控制」）
    const char *name = ui_name();
    if (mon) {
        const char *n = cov->bar_name();
        if (n && n[0]) name = n;
    }
    if (strcmp(s_name_shown, name) != 0) {
        snprintf(s_name_shown, sizeof(s_name_shown), "%s", name);
        const lv_font_t *f = ui_font_tf(UI_FONT_SMALL, s_name_shown);
        if (lv_obj_get_style_text_font(s_name_lbl, 0) != f) {
            lv_obj_set_style_text_font(s_name_lbl, f, 0);
            ui_label_lines(s_name_lbl, 1);
            ui_label_base(s_name_lbl, UI_M, BAR_BASE);   // x 下面每次重摆
        }
        ui_marquee_text(s_name_lbl, s_name_shown);
    }
    ui_color_if(s_name_lbl, mon ? UI_C_T1 : UI_C_T2);

    const bool badge = ui_mode() == UI_MODE_RESCUE || m->bar.rescue;
    lv_obj_set_hidden(s_badge, !badge);

    // 从右往左摆：图标由 ui_model 选好（BAR 类置位状态，prio 高到低），[0] 优先级最高，贴右边
    const int n = m->bar.n;
    int32_t right = BAR_RIGHT;
    bool pill = false;
    for (int k = 0; k < BAR_SLOTS; k++) {
        lv_obj_t *ic = s_slot[k];
        if (k >= n) {
            ui_icon_set(ic, UI_IC_NONE, UI_C_T2);
            continue;
        }
        const int id = m->bar.id[k];
        if (id == STATUS_OTA_PENDING && m->bar.value[k] >= 0) {
            char txt[16];
            snprintf(txt, sizeof(txt), "%lds", (long)m->bar.value[k]);
            ui_text_if(s_pill_lbl, txt);
            const int32_t w = ui_text_w(txt, UI_FONT_SMALL) + 30;
            lv_obj_set_width(s_pill, w);
            lv_obj_set_x(s_pill, right - w);
            right -= w + BAR_GAP;
            pill = true;
            ui_icon_set(ic, UI_IC_NONE, UI_C_T2);
            continue;
        }
        lv_color_t c;
        const ui_icon_t icn = bar_icon(id, now, &c);
        ui_icon_set(ic, icn, c);
        lv_obj_set_x(ic, right - BAR_IC);
        right -= BAR_IC + BAR_GAP;
    }
    lv_obj_set_hidden(s_pill, !pill);

    // 名字：恢复模式徽标右边 8 px 起，到最左图标前 8 px 止
    const int32_t nx = badge ? BADGE_X + s_badge_w + 8 : UI_M;
    lv_obj_set_x(s_name_lbl, nx);
    lv_obj_set_width(s_name_lbl, LV_MAX(0, right - nx));
}

const ui_view_t ui_view_bar = {
    .name = "bar", .layer = UI_LAYER_TOP, .build = bar_build, .update = bar_update, .destroy = bar_destroy,
    .rebuild = bar_rebuild,
};
