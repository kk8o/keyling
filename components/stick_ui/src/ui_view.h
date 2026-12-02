// 视图（docs/ui-arch.md 第 2.3、2.4 节）：状态栏、提示条、安全描边、主页、监视页、灯珠、背光、各系统页都是同一个形状，
// 常驻视图登记到固定槽位，系统页按 status_id 查表。stick_ui.c 只做编排：建、每 tick 调 update、重建。
// 视图只读 ui_model_t 与 ui_theme()，不直接取状态、时间、网络；只在 LVGL 任务里（或持 display_lock）被调用。
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "lvgl.h"
#include "stick_status.h"
#include "ui_model.h"

// 视图在哪一层（第 3 节图层契约）；NONE = 没有 LVGL 对象（灯珠、背光）
typedef enum { UI_LAYER_NONE, UI_LAYER_SCREEN, UI_LAYER_TOP, UI_LAYER_SYS } ui_layer_t;

typedef enum { UI_REBUILD_LANG, UI_REBUILD_THEME } ui_rebuild_why_t;

typedef struct {
    const char *name;                                    // "bar" "toast" "home" "page.ota" …（日志、/v1/ui 用）
    ui_layer_t layer;
    void (*build)(lv_obj_t *parent);                     // 建对象（只读主题与当前语言）；可空。换主题时会再调：
                                                         // 要把自己「只在变了时改」的缓存全部复位，新对象才会被刷新
    void (*update)(const ui_model_t *m, uint32_t now);   // 每 tick；系统页是「页面显示期间每 tick」；可空
    void (*destroy)(void);                               // 对象已删，清掉自己的指针；可空。盖层（监视页）的对象
                                                         // 建在 screen 上、编排不替它删：它的 destroy 自己删
    void (*rebuild)(ui_rebuild_why_t why);               // 原地重建（换语言只换字、重排，不重放动画）；空时
                                                         // 有槽位容器的（主页槽）destroy → 清容器 → build，其它不动
} ui_view_t;

// 盖在内容区上的视图（监视页；以后的屏保、媒体）：多报两样给别的视图让位。两个都不能空
typedef struct {
    ui_view_t view;
    bool (*shown)(void);              // 正在显示（提示条、状态栏据此让位）
    const char *(*bar_name)(void);    // 显示时状态栏左边的名字；NULL / 空串 = 设备编号
} ui_cover_t;

// ---------- 槽位 ----------
// 顺序就是每 tick 调 update 的顺序（监视页例外：它在 ui_model_update 与 ui_model_finish 之间先调）。
typedef enum {
    UI_SLOT_BAR, UI_SLOT_TOAST, UI_SLOT_BORDER, UI_SLOT_HOME, UI_SLOT_MONITOR,
    UI_SLOT_LED, UI_SLOT_LIGHT,
    UI_SLOT_IDLE,    // 屏保（第 2.8 节），这一轮空着
    UI_SLOT_MEDIA,   // 媒体播放（第 2.6 节），这一轮空着
    UI_SLOT__COUNT
} ui_slot_t;

// 换掉某一槽。只换指针；界面建好之后只有主页槽会跟着清掉重建（持 display_lock）。
// 其它槽要么在 ui_init 之前登记，要么像监视页那样不在 build 里建对象（第一次要显示时自己建）
void ui_view_set(ui_slot_t slot, const ui_view_t *v);
const ui_view_t *ui_view_get(ui_slot_t slot);
// MONITOR、IDLE、MEDIA 槽只放 ui_cover_t，经这一对存取
static inline void ui_cover_set(ui_slot_t slot, const ui_cover_t *c) { ui_view_set(slot, c ? &c->view : NULL); }
static inline const ui_cover_t *ui_cover_get(ui_slot_t slot) { return (const ui_cover_t *)ui_view_get(slot); }

// 常驻视图（各自一个文件）
extern const ui_view_t ui_view_bar, ui_view_toast, ui_view_border, ui_view_home, ui_view_led, ui_view_light;
extern const ui_view_t ui_view_home_b;   // 内核的 B 主页（大号时钟）：监视页登记后换进主页槽，恢复固件不链接
extern const ui_view_t ui_view_home_a, ui_view_home_c;   // 内核的 A、C 主页：按当前风格换进主页槽（ui_monitor.c）

// ---------- 统一重建 ----------
// 持 display_lock 时调。图层与叠放次序不变，应用区（ui_app_root 及其子对象）不动。
// LANG（ui_lang.c）：各槽按顺序 rebuild（或清容器重建），再把正在显示的系统页按新语言立即重建（不放入场动画）。
//   不顺带 update：下一个 tick（≤ 50 ms）照常按快照更新，与原来的 ui_lang_apply 一样。
// THEME（ui_theme_reg.c，已换好主题）：layer_top、layer_sys 整层清空，各槽 destroy → build（主页槽清容器重建），
//   背景缓存重画，正在显示的系统页按新主题重建（不放入场动画），样张预览撤掉；监视页拆掉，下次要显示时按新主题再建。
//   刷新定时器提前到下一次重画之前跑一轮，不露出没摆好的新对象。
void ui_rebuild(ui_rebuild_why_t why);

// ---------- 系统页（ui_pages.c：查表、换页、入场动画） ----------
// 一页一个 ui_page_t：build（不能空）建在页内容容器上；update 当 tick 用（页面显示期间每 tick，在 set 之后）；
// destroy 在换走、对象已删时；set 在 value / detail 变了（含刚建好）时
typedef struct {
    ui_view_t view;
    void (*set)(int32_t value, const char *detail, uint32_t now);   // 可空
} ui_page_t;

#define UI_PAGE_Y(y) ((y) - UI_BAR_H)   // 样张整屏 y → 页内 y（开机页整屏，不用它）

// 内置的页（各自一个文件）；表里没有的 PAGE 状态用通用页（水晶球图标 + 标题 + 说明）
extern const ui_page_t ui_page_boot, ui_page_prov, ui_page_ota, ui_page_identify, ui_page_reboot;
// 某个状态的系统页（只在内核的页经它挂上，如配对页）；NULL = 退回内置 / 通用页。下次换到这一页时生效
void ui_page_set(status_id_t id, const ui_page_t *p);

void ui_pages_init(void);                                   // 系统页容器：layer_top 上最先建，压在状态栏、提示条下面
void ui_pages_update(const ui_model_t *m, uint32_t now);    // 每 tick：按快照显示 / 换页 / 隐藏
void ui_pages_rebuild(uint32_t now);                        // ui_rebuild 调：当前页按新语言重建，不放入场动画
void ui_pages_theme(uint32_t now);                          // 换主题（layer_top 已清空）：建新容器，当前页按新主题重建
bool ui_pages_quiet(void);                                  // 正在做的是同一页的重建（换语言）：开机页据此不重放入场、不重置倒计时
