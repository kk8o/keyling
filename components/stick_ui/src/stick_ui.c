// 系统界面的编排（docs/ui-arch.md 第 2.3、2.4 节）：初始化、每 tick 调各视图、槽位表、统一重建。
// 画什么在各视图文件（ui_bar.c、ui_toast.c、ui_border.c、ui_home.c、ui_led.c、ui_light.c、系统页 ui_pages.c 与 ui_page_*.c）。
// 线程模型：状态缓冲与「该显示什么」的裁决在 ui_model.c；LVGL 定时器（LVGL 任务内，已持锁）每 50 ms
// 先让 ui_model 出一份快照，各视图只读快照把它画出来。
#include <stdio.h>
#include "esp_log.h"
#include "esp_timer.h"
#include "stick_display.h"
#include "ui_model.h"
#include "ui_priv.h"
#include "ui_view.h"

static const char *TAG = "ui";

#define TICK_MS 50

static ui_mode_t s_mode;
static char s_name[32];
static bool s_inited;
static lv_obj_t *s_app, *s_home;   // 应用区、主页槽的容器（screen 上，状态栏下方）
static lv_timer_t *s_tick;

// 只在内核的两样，弱引用（不把它们拉进恢复固件）：风格登记表（ui_theme_reg.c）、整屏样张预览（ui_preview.c）
extern void ui_theme_load(void) __attribute__((weak));
extern void ui_preview_hide(void) __attribute__((weak));

// 槽位表：内置视图编进来；只在内核的视图（监视页）经 ui_view_set / ui_cover_set 登记，恢复固件不链接它们
static const ui_view_t *s_slot[UI_SLOT__COUNT] = {
    [UI_SLOT_BAR] = &ui_view_bar,   [UI_SLOT_TOAST] = &ui_view_toast, [UI_SLOT_BORDER] = &ui_view_border,
    [UI_SLOT_HOME] = &ui_view_home, [UI_SLOT_LED] = &ui_view_led,     [UI_SLOT_LIGHT] = &ui_view_light,
};

ui_mode_t ui_mode(void) { return s_mode; }
const char *ui_name(void) { return s_name; }

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

void ui_activity(void) { ui_model_activity(); }

lv_obj_t *ui_app_root(void) { return s_app; }
lv_obj_t *ui_screen_area(void) { return lv_screen_active(); }
void ui_home_show(bool show) { ui_model_home_want(show); }

// ---------- 槽位 ----------
// 主页槽的容器：清掉子对象重建，容器本身不动，叠放次序（应用区之上、监视页之下）不变
static void home_box_rebuild(const ui_view_t *old, const ui_view_t *v)
{
    if (old && old->destroy) old->destroy();
    lv_obj_clean(s_home);
    if (v && v->build) v->build(s_home);
}

void ui_view_set(ui_slot_t slot, const ui_view_t *v)
{
    const ui_view_t *old = s_slot[slot];
    s_slot[slot] = v;
    if (s_inited && slot == UI_SLOT_HOME && old != v) home_box_rebuild(old, v);
}

const ui_view_t *ui_view_get(ui_slot_t slot) { return s_slot[slot]; }

static lv_obj_t *parent_of(ui_slot_t slot, const ui_view_t *v)
{
    if (slot == UI_SLOT_HOME) return s_home;
    switch (v->layer) {
    case UI_LAYER_SCREEN: return lv_screen_active();
    case UI_LAYER_TOP:    return lv_layer_top();
    case UI_LAYER_SYS:    return lv_layer_sys();
    default:              return NULL;
    }
}

// 换主题（ui_theme_reg.c 持 display_lock、已换好 g_ui_theme 时调）：除应用区（ui_app_root 及其子对象，应用持有它们的指针）
// 外，整套系统界面拆掉按新主题重建。layer_top（系统页容器、状态栏、提示条）、layer_sys（安全描边、样张预览）只放系统界面，
// 整层清空；各视图 destroy 丢掉对象指针与「只在变了时改」的缓存（监视页把自己建在 screen 上的那层删掉，下次要显示时按
// 新主题再建）；主页槽清容器重建；背景缓存按新主题重画；然后按 ui_init 的顺序重建，叠放次序不变。
static void theme_rebuild(void)
{
    if (ui_preview_hide) ui_preview_hide();   // 样张在 layer_sys 最上面：先撤掉（它自己释放缓冲、删定时器）
    lv_obj_clean(lv_layer_top());
    lv_obj_clean(lv_layer_sys());
    for (int i = 0; i < UI_SLOT__COUNT; i++) {
        const ui_view_t *v = s_slot[i];
        if (v && v->destroy && i != UI_SLOT_HOME) v->destroy();
    }
    ui_bg_reset();
    lv_obj_t *scr = lv_screen_active();
    ui_bg(scr, 0, UI_H);
    ui_pages_theme(now_ms());   // 系统页容器最先建（layer_top 最下），正在显示的页立即重建
    for (int i = 0; i < UI_SLOT__COUNT; i++) {
        const ui_view_t *v = s_slot[i];
        if (!v) continue;
        if (i == UI_SLOT_HOME) home_box_rebuild(v, v);
        else if (v->build) v->build(parent_of((ui_slot_t)i, v));
    }
    lv_obj_invalidate(scr);
    // 新建的对象还没按快照摆好（状态栏该不该显示、提示条、描边）：让刷新定时器在下一次重画之前先跑一轮
    lv_timer_ready(s_tick);
}

// 换语言（ui_lang.c 持 display_lock 时调）：状态栏徽标换字、提示条重排、主页清掉重建，再把当前系统页重建。
// 监视页的文字每个刷新周期按语言重算（只在变了时改），不用管。换主题见上面的 theme_rebuild。
void ui_rebuild(ui_rebuild_why_t why)
{
    if (!s_inited) return;
    if (why == UI_REBUILD_THEME) {
        theme_rebuild();
        return;
    }
    for (int i = 0; i < UI_SLOT__COUNT; i++) {
        const ui_view_t *v = s_slot[i];
        if (!v) continue;
        if (v->rebuild) v->rebuild(why);
        else if (i == UI_SLOT_HOME) home_box_rebuild(v, v);
    }
    ui_pages_rebuild(now_ms());
}

// ---------- 刷新 ----------
static void ui_tick(lv_timer_t *t)
{
    (void)t;
    const uint32_t now = now_ms();
    const ui_model_t *m = ui_model_update(now);   // 快照与不依赖监视页的结论
    // 监视页先刷（要用这一轮的急停事件），刷完才知道它在不在显示：据此选提示条，再算闲暇、背光档、特效档
    const ui_cover_t *mon = ui_cover_get(UI_SLOT_MONITOR);
    if (mon) mon->view.update(m, now);
    m = ui_model_finish(now, mon && mon->shown(), UI_ANIM_FADE);

    ui_pages_update(m, now);   // 系统页：选哪一页由 ui_model 定，每个周期都调（页内动效要 now）
    for (int i = 0; i < UI_SLOT__COUNT; i++) {
        const ui_view_t *v = s_slot[i];
        if (i == UI_SLOT_MONITOR || !v || !v->update) continue;
        if (i == UI_SLOT_HOME) {   // 主页槽：没有前台应用才显示（槽位的规则，换了表盘也一样）
            lv_obj_set_hidden(s_home, !m->home.want);
            if (!m->home.want) continue;
        }
        v->update(m, now);
    }
}

esp_err_t ui_init(ui_mode_t mode, const char *name)
{
    if (s_inited) return ESP_OK;
    s_mode = mode;
    snprintf(s_name, sizeof(s_name), "%s", name ? name : "stick");
    ui_model_init();
    if (mode == UI_MODE_KERNEL && ui_theme_load) ui_theme_load();   // 恢复固件永远用默认风格（B 柔光）

    if (!display_lock(0)) return ESP_ERR_TIMEOUT;
    // screen：底、应用区、主页容器（监视页以后建在它们上面）
    lv_obj_t *scr = lv_screen_active();
    ui_bg(scr, 0, UI_H);
    lv_obj_set_scrollable(scr, false);
    s_app = ui_box(scr);
    lv_obj_set_size(s_app, UI_W, UI_AREA_H);
    lv_obj_set_pos(s_app, 0, UI_BAR_H);
    s_home = ui_box(scr);   // 主页槽：整屏（内核主屏不显示状态栏，A、C 的标签行在 y < 24；恢复主页的内容在状态栏下方）
    lv_obj_set_size(s_home, UI_W, UI_H);
    lv_obj_set_pos(s_home, 0, 0);
    // layer_top 的叠放：系统页容器最先建（最下），再按槽位顺序建状态栏、提示条；layer_sys 上是安全描边
    ui_pages_init();
    for (int i = 0; i < UI_SLOT__COUNT; i++) {
        const ui_view_t *v = s_slot[i];
        if (v && v->build) v->build(parent_of((ui_slot_t)i, v));
    }
    s_tick = lv_timer_create(ui_tick, TICK_MS, NULL);
    display_unlock();

    s_inited = true;
    esp_err_t err = ui_model_subscribe();
    if (err != ESP_OK) ESP_LOGE(TAG, "status_subscribe: %s", esp_err_to_name(err));
    ESP_LOGI(TAG, "ui ready (%s, %s)", mode == UI_MODE_RESCUE ? "rescue" : "kernel", s_name);
    return err;
}
