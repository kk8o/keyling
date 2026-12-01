// stick_ui 内部共用：设计令牌、水晶部件、图标、动效、灯珠信号映射、系统页接口。
// 视觉定稿见 tools/ui_mockup.py --crystal（out/ui/crystal/）：干净深色底，卡片、胶囊、键帽、进度条用「水晶」质感。
#pragma once
#include <stdint.h>
#include "lvgl.h"
#include "stick_status.h"
#include "stick_ui.h"

#define UI_W        320
#define UI_H        172
#define UI_BAR_H    24
#define UI_AREA_H   (UI_H - UI_BAR_H)
#define UI_M        12      // 页边距
#define UI_R_CARD   14      // 卡片圆角
#define UI_R_SMALL  8

// ---------- 界面语言 ----------
// 系统界面里的文字一律写成 L("中文", "English")（stick_ui.h 的 UI_TR）；英文名照 site/i18n/glossary.md「界面文字」。
#define L(zh, en) UI_TR(zh, en)
// 换语言后重画：删掉重建常驻部件（主页、状态栏、提示条）并重建当前系统页。持 display_lock 时调（ui_lang.c）。
void ui_lang_apply(void);

// ---------- 设计令牌（与 ui_mockup.py 同值） ----------
#define UI_HEX_BG_TOP   0x0D1119   // 底：竖向渐变，上
#define UI_HEX_BG_BOT   0x06080C   // 下
#define UI_HEX_SURF     0x141A25
#define UI_HEX_SURF2    0x1C2433
#define UI_HEX_LINE     0x283245
#define UI_HEX_CARD     0x1D2636   // 水晶卡片本色
#define UI_HEX_TOAST    0x263247   // 提示条本色
#define UI_HEX_T1       0xF2F5F9   // 主文字
#define UI_HEX_T2       0x9AA5B8   // 次要
#define UI_HEX_T3       0x5A6478   // 最弱
#define UI_HEX_INK      0x0A0F18   // 亮色水晶上的深字
#define UI_HEX_ACCENT   0x4CC9FF   // 冰蓝
#define UI_HEX_ACCENT2  0x8B7CFF   // 靛紫
#define UI_HEX_OK       0x3EE08F
#define UI_HEX_AMBER    0xFFB020   // 只给 HID 安全与恢复模式
#define UI_HEX_RED      0xFF5A5F

#define UI_C_BG_TOP   lv_color_hex(UI_HEX_BG_TOP)
#define UI_C_BG_BOT   lv_color_hex(UI_HEX_BG_BOT)
#define UI_C_SURF     lv_color_hex(UI_HEX_SURF)
#define UI_C_SURF2    lv_color_hex(UI_HEX_SURF2)
#define UI_C_LINE     lv_color_hex(UI_HEX_LINE)
#define UI_C_CARD     lv_color_hex(UI_HEX_CARD)
#define UI_C_T1       lv_color_hex(UI_HEX_T1)
#define UI_C_T2       lv_color_hex(UI_HEX_T2)
#define UI_C_T3       lv_color_hex(UI_HEX_T3)
#define UI_C_INK      lv_color_hex(UI_HEX_INK)
#define UI_C_ACCENT   lv_color_hex(UI_HEX_ACCENT)
#define UI_C_ACCENT2  lv_color_hex(UI_HEX_ACCENT2)
#define UI_C_OK       lv_color_hex(UI_HEX_OK)
#define UI_C_AMBER    lv_color_hex(UI_HEX_AMBER)
#define UI_C_RED      lv_color_hex(UI_HEX_RED)

// 动效时长（ms）
#define UI_ANIM_ENTER   220     // 换页：滑入 + 淡入
#define UI_ANIM_TOAST   320     // 提示条上浮（带回弹）
#define UI_ANIM_FADE    180     // 淡出
#define UI_ANIM_VALUE   300     // 进度、数值过渡

// ---------- 颜色小工具 ----------
lv_color_t ui_mix(lv_color_t a, lv_color_t b, uint8_t t);   // a → b 按 t/255 混合（t=0 得 a）
lv_color_t ui_on_color(lv_color_t bg);                      // 水晶色块上的字：亮色块 INK，暗色块 T1

// 底色：obj 设成竖向渐变底。y0、h 是它在整屏里的纵向位置与高度，渐变按整屏 0–172 截取，上下拼接无缝。
void ui_bg(lv_obj_t *obj, int32_t y0, int32_t h);

// ---------- 水晶部件 ----------
// 本体上亮下深（color 混白 16% → 混黑 42%）+ 1 px 亮边 + 上半截镜面高光（白，透明度上 150 → 下 22）。
// 子对象顺序：0 = 高光，1 = 底部回光（有 UI_XTL_REFRACT 时）；之后加的子对象在高光之上。
// 本体有 pad（让高光内缩），子对象坐标按内容区算；要贴边摆的子对象用 lv_obj_align（对齐也按内容区）。
#define UI_XTL_GLOW     0x01u   // 同色投光（阴影；动画中的部件慎用，按次计算）
#define UI_XTL_REFRACT  0x02u   // 底部回光
#define UI_XTL_SOFT     0x04u   // 面板：高光、亮边都淡（卡片、提示条用）
lv_obj_t *ui_crystal(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h, int32_t r, lv_color_t color,
                     uint32_t flags);
void ui_crystal_set_color(lv_obj_t *xtl, lv_color_t color);             // 换本色（本体、亮边、回光、投光一起）
void ui_crystal_set_glow(lv_obj_t *xtl, lv_opa_t opa);                  // 投光强度，0 = 关（不受 GLOW 旗标限制）
void ui_crystal_set_rim(lv_obj_t *xtl, lv_color_t color, lv_opa_t opa); // 亮边改成指定颜色（如恢复模式卡片的琥珀边）
void ui_crystal_set_size(lv_obj_t *xtl, int32_t w, int32_t h);         // 改尺寸，高光、回光跟着变
int32_t ui_crystal_inset(int32_t h);   // 高 h 的水晶，内容区离外沿多少（子对象坐标要减它）

// 卡片：中性石板蓝水晶面板（UI_C_CARD，SOFT），圆角 UI_R_CARD
lv_obj_t *ui_card(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h);
// 水晶球（状态点、停止按钮）：圆心 cx、cy，半径 r；r ≥ 8 带回光
lv_obj_t *ui_ball(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, lv_color_t color, uint32_t flags);
// 水晶胶囊：高 22、全圆角、20 号字、左右各留 8 px，宽度随字；字色按 ui_on_color 自动。y 是胶囊顶边
lv_obj_t *ui_chip(lv_obj_t *parent, int32_t x, int32_t y, lv_color_t color, const char *text);
void ui_chip_set(lv_obj_t *chip, lv_color_t color, const char *text);  // 只在变了时重画；宽度随字变
int32_t ui_chip_width(const char *text);

// 进度管：凹槽（深底 + 上沿内阴影 + 淡边）+ 水晶填充，全圆角
lv_obj_t *ui_tube(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h, lv_color_t color);
void ui_tube_set(lv_obj_t *tube, int32_t pct, bool anim);   // pct 0–100；< 0 隐藏填充；anim 时宽度 UI_ANIM_VALUE 过渡
void ui_tube_set_color(lv_obj_t *tube, lv_color_t color);
lv_obj_t *ui_tube_fill(lv_obj_t *tube);   // 填充本体（水晶，不带回光），可往上挂扫光之类的子对象

// ---------- 图标（tools/gen_icons.py 生成的 A8 线性图标，按 image_recolor 上色） ----------
typedef enum {
    UI_IC_NONE,
    UI_IC_WIFI0, UI_IC_WIFI1, UI_IC_WIFI2, UI_IC_WIFI3,   // 0–3 格；0 格 = 未联网
    UI_IC_LOCK, UI_IC_UNLOCK, UI_IC_KEYBOARD, UI_IC_DOWNLOAD, UI_IC_REFRESH, UI_IC_POWER, UI_IC_TARGET,
    UI_IC_CHECK, UI_IC_ALERT, UI_IC_STOP, UI_IC_GLOBE, UI_IC_MOUSE, UI_IC_BOLT,
    UI_IC__COUNT
} ui_icon_t;
extern const lv_image_dsc_t *const ui_icons_18[UI_IC__COUNT];
extern const lv_image_dsc_t *const ui_icons_24[UI_IC__COUNT];
extern const lv_image_dsc_t ui_logo_mark;   // 标志字形（K + 四角星），42×42，与开机页的键帽对齐
// size 只有 18、24 两档：< 21 取 18，否则 24。UI_IC_NONE 隐藏
lv_obj_t *ui_icon(lv_obj_t *parent, ui_icon_t ic, int32_t size, lv_color_t color);
void ui_icon_set(lv_obj_t *img, ui_icon_t ic, lv_color_t color);       // 只在变了时重画
ui_icon_t ui_icon_of(status_id_t id);                                  // status_map.def 的 icon 列

// ---------- 动效 ----------
void ui_anim_enter(lv_obj_t *obj, int32_t dy, uint32_t delay_ms);  // 从 dy 处滑到原位（translate_y）并淡入，UI_ANIM_ENTER
void ui_anim_fade_out(lv_obj_t *obj, bool hide_at_end);            // 淡出，UI_ANIM_FADE；结束时可隐藏并复原透明度

// ---------- 灯珠信号（status_map.def 的 led 列） ----------
typedef enum {
    UI_LED_NONE,
    UI_LED_RESCUE,
    UI_LED_PROVISION,
    UI_LED_BUSY,
    UI_LED_FAULT,
    UI_LED_IDENTIFY,
    UI_LED_HID,
} ui_led_sig_t;

ui_led_sig_t ui_led_of(status_id_t id);
lv_color_t ui_color_of(status_id_t id);
const char *ui_detail_text(status_id_t id, const char *detail);  // 事件细节代码 → 界面文字（按界面语言）
const char *ui_status_text(status_id_t id);                      // status_map.def 的标题：text / text_en 按界面语言
ui_mode_t ui_mode(void);
const char *ui_name(void);

// 字号标记：原样展开成字面量，只给 tools/gen_font.py 看。UI_T20 = 只用 20 号显示，UI_T24 = 最大 24 号；
// 其中独有的字不进更大字号的子集（恢复固件分区很紧）。标了就不能拿更大的字号显示，否则恢复固件里显示方框
#define UI_T20(s) s
#define UI_T24(s) s

lv_obj_t *ui_label(lv_obj_t *parent, const lv_font_t *font, lv_color_t color, const char *text);
lv_obj_t *ui_box(lv_obj_t *parent);  // 去掉主题样式的空容器
void ui_label_lines(lv_obj_t *l, int lines);  // 标签高度定为 lines 行；配合 DOTS 截断，单行标签都要调用
// 跑马灯（名字类单行标签）：放不下停 1.5 秒后以 40 px/s 循环滚。先 ui_label_marquee 设模式，改字用 ui_marquee_text（按字宽算时长）
void ui_label_marquee(lv_obj_t *l);
void ui_marquee_text(lv_obj_t *l, const char *s);
// 标签按基线摆：baseline 是基线在父内容区里的 y（样张按基线定位，标签顶边 = 基线 − 字体 ascent）
void ui_label_base(lv_obj_t *l, int32_t x, int32_t baseline);

// 监视页（ui_monitor.c）：登记数据源后挂上这组钩子，stick_ui.c 只经钩子调用，恢复固件不链接监视页
typedef struct {
    void (*tick)(uint32_t now_ms, bool stopped_new, const char *stop_why);   // LVGL 任务里每个刷新周期调
    bool (*visible)(void);
    const char *(*bar_name)(void);   // 监视页显示时状态栏左边的名字；NULL / 空串 = 设备编号
} ui_mon_hooks_t;
extern const ui_mon_hooks_t *g_ui_mon;

// 只在内核的系统页（ui_pair.c 的配对请求页）：挂上钩子才用，恢复固件不链接，没挂时退回通用页
typedef struct {
    void (*build)(lv_obj_t *body);                         // 换到这一页时建
    void (*update)(const char *detail, uint32_t now_ms);   // detail 变了时
    void (*tick)(uint32_t now_ms);                         // 页面显示期间每个刷新周期
    void (*gone)(void);                                    // 换走、对象已删
} ui_page_hooks_t;
extern const ui_page_hooks_t *g_ui_pair;
lv_obj_t *ui_screen_area(void);       // 应用区与主页的父对象（screen），监视页建在它们上面

// 系统页（layer_top 上，状态栏下方 320×148）
void ui_pages_init(void);
// 每个刷新周期调用：id 变了就重建，否则只更新数值。now_ms 用于闪烁等动效。
void ui_pages_show(status_id_t id, int32_t value, const char *detail, uint32_t now_ms);
void ui_pages_hide(void);
// 换语言：正在显示的系统页按新语言立即重建（不放入场动画）
void ui_pages_relang(uint32_t now_ms);
bool ui_pages_visible(void);
// 开机页整屏显示（盖住状态栏）时为 true，stick_ui.c 据此隐藏状态栏
bool ui_pages_fullscreen(void);
