// stick_ui 内部共用：设计令牌、水晶部件、图标、动效、灯珠信号映射、标签小工具。视图与槽位见 ui_view.h。
// 视觉定稿见 tools/ui_mockup.py --crystal（out/ui/crystal/）：干净深色底，卡片、胶囊、键帽、进度条用「水晶」质感。
#pragma once
#include <stdint.h>
#include "lvgl.h"
#include "stick_status.h"
#include "stick_ui.h"
#include "ui_theme.h"

#define UI_W        320
#define UI_H        172
#define UI_BAR_H    24
#define UI_AREA_H   (UI_H - UI_BAR_H)
#define UI_M        12      // 页边距

// ---------- 界面语言 ----------
// 系统界面里的文字一律写成 L("中文", "English")（stick_ui.h 的 UI_TR）；英文名照 site/i18n/glossary.md「界面文字」。
#define L(zh, en) UI_TR(zh, en)
// 换语言后重画：ui_view.h 的 ui_rebuild(UI_REBUILD_LANG)（ui_lang.c 持 display_lock 时调）；换风格同样走 ui_rebuild（THEME）

// ---------- 设计令牌（ui_tokens.def 是唯一来源；ui_mockup.py、gen_tokens.mjs 也读它） ----------
// 下面的宏都在运行时读当前主题（ui_theme()），不是编译期常量：不能用在 static 初始化、case 标签、数组长度里。
#define UI_R_CARD     (ui_theme()->r_card)    // 卡片圆角
#define UI_R_SMALL    (ui_theme()->r_small)

#define UI_C_BG_TOP   lv_color_hex(ui_theme()->bg_top)
#define UI_C_BG_BOT   lv_color_hex(ui_theme()->bg_bot)
#define UI_C_SURF     lv_color_hex(ui_theme()->surf)
#define UI_C_SURF2    lv_color_hex(ui_theme()->surf2)
#define UI_C_LINE     lv_color_hex(ui_theme()->line)
#define UI_C_CARD     lv_color_hex(ui_theme()->card)
#define UI_C_TOAST    lv_color_hex(ui_theme()->toast)
#define UI_C_T1       lv_color_hex(ui_theme()->t1)
#define UI_C_T2       lv_color_hex(ui_theme()->t2)
#define UI_C_T3       lv_color_hex(ui_theme()->t3)
#define UI_C_INK      lv_color_hex(ui_theme()->ink)
#define UI_C_ACCENT   lv_color_hex(ui_theme()->accent)
#define UI_C_ACCENT2  lv_color_hex(ui_theme()->accent2)
#define UI_C_OK       lv_color_hex(ui_theme()->ok)
#define UI_C_AMBER    lv_color_hex(ui_theme()->amber)
#define UI_C_RED      lv_color_hex(ui_theme()->red)

// 动效时长（ms）
#define UI_ANIM_ENTER (ui_theme()->anim_enter)   // 换页：滑入 + 淡入
#define UI_ANIM_TOAST (ui_theme()->anim_toast)   // 提示条上浮（带回弹）
#define UI_ANIM_FADE  (ui_theme()->anim_fade)    // 淡出
#define UI_ANIM_VALUE (ui_theme()->anim_value)   // 进度、数值过渡

// ---------- 颜色小工具 ----------
lv_color_t ui_mix(lv_color_t a, lv_color_t b, uint8_t t);   // a → b 按 t/255 混合（t=0 得 a）
lv_color_t ui_on_color(lv_color_t bg);                      // 水晶色块上的字：亮色块 INK，暗色块 T1

// 底色：obj 设成竖向渐变底。y0、h 是它在整屏里的纵向位置与高度，渐变按整屏 0–172 截取，上下拼接无缝。
void ui_bg(lv_obj_t *obj, int32_t y0, int32_t h);
void ui_bg_reset(void);   // 换主题：背景缓存作废（之后用到背景的对象都要重新 ui_bg）

// ---------- 水晶部件 ----------
// 本体上亮下深（color 混白 16% → 混黑 42%）+ 1 px 亮边 + 上半截镜面高光（白，透明度上 150 → 下 22）。
// 子对象顺序：0 = 高光，1 = 底部回光（有 UI_XTL_REFRACT 时）；之后加的子对象在高光之上。
// 本体有 pad（让高光内缩），子对象坐标按内容区算；要贴边摆的子对象用 lv_obj_align（对齐也按内容区）。
#define UI_XTL_GLOW     0x01u   // 同色投光（阴影；动画中的部件慎用，按次计算）
#define UI_XTL_REFRACT  0x02u   // 底部回光
#define UI_XTL_SOFT     0x04u   // 面板：高光、亮边都淡（卡片、提示条用）
#define UI_XTL_SOLID    0x08u   // 扁平、线描：实心本色（状态点、停止钮、进度填充；ui_ball 自带）；水晶、玻璃不看它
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

// 扁平（A）、线描（C）下上面这些部件自动换画法（ui_kit.c 的 plain_color）：没有高光、回光、投光；实心 / 小圆点是本色；
// 面板（SOFT）不填充、一道 frame 细框；有色部件深底 + 本色细框（亮色）或 frame_hi 框（中性色），字用本色（ui_on_color）；
// ui_crystal_set_rim 的透明度换成风格的 frame_opa。线描是方角：面板 r_card、部件 r_small，r ≥ 8 的 ui_ball 是方块。

// 进度管：凹槽（深底 + 上沿内阴影 + 淡边）+ 水晶填充，全圆角。扁平：贴底的 track 色细线（h ≥ 4 时高 h − 2）+ 实心填充，
// 主色填充画成白色；线描：分段格子（max(8, w / 8) 格、间隔 2，比槽上下宽出约 1 px），亮格数按百分比
lv_obj_t *ui_tube(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h, lv_color_t color);
void ui_tube_set(lv_obj_t *tube, int32_t pct, bool anim);   // pct 0–100；< 0 隐藏填充；anim 时宽度 UI_ANIM_VALUE 过渡
void ui_tube_set_color(lv_obj_t *tube, lv_color_t color);
lv_obj_t *ui_tube_fill(lv_obj_t *tube);   // 填充本体（水晶，不带回光），可往上挂扫光之类的子对象

// 刻度环（C 仪器的环形进度、转圈，找设备的虚线圈）：n 个记号均分一圈，0° 在 12 点、顺时针。len > 0 是径向刻度
// （外沿在半径 r、向内 len）；len = 0 是切向短划（半径 r 上、每个 dash 度长）。lw 线宽。从 start 起顺时针 span 度
// 的记号用 on 色，其余 off 色（默认主色 / track，span 360）；对象 2r + 3 见方、圆心在 (cx, cy)
lv_obj_t *ui_dial(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, int32_t len, int32_t n, int32_t dash, int32_t lw);
void ui_dial_set(lv_obj_t *dial, int32_t start, int32_t span);              // 变了才重画
void ui_dial_style(lv_obj_t *dial, lv_color_t on, lv_color_t off, lv_opa_t opa);
void ui_dial_move(lv_obj_t *dial, int32_t cx, int32_t cy, int32_t r);      // 换圆心、半径（扩散动画）
// 环形进度（只在内核；系统页经 g_ui_kit_ext->ring）：圆心 cx、cy，半径 r，环宽 w。水晶、玻璃：lv_arc，白色淡槽 + color 弧（宽 w，向内）；扁平：3 px 细弧，
// track 色槽，主色画成白色；线描：48 格刻度环，刻度长 w、以 r 为中线。ui_ring_set 的角度同 ui_dial（12 点起顺时针）
lv_obj_t *ui_ring(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, int32_t w, lv_color_t color);
void ui_ring_set(lv_obj_t *ring, int32_t start, int32_t span);

// ---------- 只在内核的画法（A、C）----------
// 恢复固件永远是 B，A、C 的画法不进恢复固件：系统页与部件（恢复固件也链接）只经 g_ui_kit_ext 调它们。内核的风格登记表
// （ui_theme_reg.c）开机挂上 &ui_kit_ext；恢复固件里是 NULL，这张表与表里的函数链接时丢掉。主屏视图（只在内核）
// 可以直接调 ui_dial、ui_font_mono
typedef struct {
    void (*color)(lv_obj_t *o, lv_color_t c, uint32_t flags);                  // 扁平 / 线描的 ui_crystal 上色
    void (*tube)(lv_obj_t *t, int32_t x, int32_t y, int32_t w, int32_t h);     // 扁平细线 / 线描格子进度
    lv_obj_t *(*dial)(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, int32_t len, int32_t n, int32_t dash,
                      int32_t lw);                                             // = ui_dial
    const lv_font_t *(*mono)(int size);                                         // = ui_font_mono
    void (*border)(lv_obj_t *box, bool line);                                   // A 琥珀细框 / C 四角括号
    void (*band)(int op, int32_t v, lv_obj_t *parent);                         // A、C 提示条的底色带（ui_toast.c 的 BAND_*）
    lv_obj_t *(*ring)(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r, int32_t w, lv_color_t color);  // = ui_ring
    void (*ring_set)(lv_obj_t *ring, int32_t start, int32_t span);              // = ui_ring_set
    void (*spin)(lv_obj_t *parent, int32_t cx, int32_t cy, int32_t r);          // C 重启页：转动的刻度环
    void (*id_rings)(lv_obj_t *parent);                                         // C 找设备页：扩散的虚线圈
    lv_color_t (*badge)(lv_obj_t *ball, lv_color_t c, bool main);              // A、C 的标题徽记（圆 / 方框），返回图标色
    void (*frame)(lv_obj_t *parent, int32_t x, int32_t y, int32_t w, int32_t h);  // C：主色 1 px 细框（配网二维码外圈）
} ui_kit_ext_t;
extern const ui_kit_ext_t *g_ui_kit_ext;
extern const ui_kit_ext_t ui_kit_ext;

// ---------- 等宽字体（C 仪器；只在内核，经 g_ui_kit_ext） ----------
const lv_font_t *ui_font_c(int size);                     // 线描（C）时等宽，否则 ui_font(size)
// 样张 ui_styles.py 的 tf()：线描（C）里 ≤ 14 字节的纯 ASCII 串，20 号以下或不含字母（纯数字、IP）用等宽；其余 Noto
const lv_font_t *ui_font_tf(int size, const char *s);
int32_t ui_font_text_w(const lv_font_t *f, const char *s, int32_t letter_space);   // 单行宽度（指定字体）
void ui_label_font(lv_obj_t *l, const lv_font_t *f, int32_t x, int32_t base);      // 换字体并按基线重摆
// 同 ui_label_at，字体按 ui_font_tf(size, txt) 选
lv_obj_t *ui_label_tf(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w);
// 站长 12-02：系统界面上单行字放不下不许用「…」截断，一律循环滚动。下面是定宽 w 的跑马灯单行标签（字体按 ui_font_tf），
// 放得下就静止；换字用 ui_run_text（只在变了时重设，返回改没改）
lv_obj_t *ui_label_run(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w);
lv_obj_t *ui_label_run_center(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t base);   // 左右留 UI_M、居中
bool ui_run_text(lv_obj_t *l, const char *s);

// ---------- 图标（tools/gen_icons.py 生成的 A8 线性图标，按 image_recolor 上色） ----------
typedef enum {
    UI_IC_NONE,
    UI_IC_WIFI0, UI_IC_WIFI1, UI_IC_WIFI2, UI_IC_WIFI3,   // 0–3 格；0 格 = 未联网
    UI_IC_LOCK, UI_IC_UNLOCK, UI_IC_KEYBOARD, UI_IC_DOWNLOAD, UI_IC_REFRESH, UI_IC_POWER, UI_IC_TARGET,
    UI_IC_CHECK, UI_IC_ALERT, UI_IC_STOP, UI_IC_GLOBE, UI_IC_MOUSE, UI_IC_BOLT,
    UI_IC_GAMEPAD,   // 手柄（USB 模式 xinput：主页标识、监视页圆章、系统页状态栏）
    UI_IC__COUNT
} ui_icon_t;
extern const lv_image_dsc_t *const ui_icons_18[UI_IC__COUNT];
extern const lv_image_dsc_t *const ui_icons_24[UI_IC__COUNT];
extern const lv_image_dsc_t ui_logo_mark;   // 标志字形（K + 四角星），42×42，与开机页的键帽对齐
extern const lv_image_dsc_t ui_logo_k, ui_logo_k_thin, ui_logo_star;   // 56 px 键帽里的 K（粗 / C 的细笔）、星芒（只在内核）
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

lv_obj_t *ui_screen_area(void);       // 应用区与主页的父对象（screen），监视页建在它们上面

// ---------- 标签与动效小工具（ui_util.c） ----------
int32_t ui_text_w(const char *s, int size);   // 单行文字宽度（size 号字）
// 单行标签，按基线摆；w > 0 时定宽、超长加省略号
lv_obj_t *ui_label_at(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t x, int32_t base, int32_t w);
// 左右各留 UI_M、居中的单行标签（系统页的标题、说明）
lv_obj_t *ui_label_center(lv_obj_t *p, int size, lv_color_t c, const char *txt, int32_t base);
bool ui_text_if(lv_obj_t *l, const char *text);    // 非 DOTS 标签：和现有文字不同才改；改了返回 true
void ui_color_if(lv_obj_t *l, lv_color_t c);       // 字色不同才改
// 起一个动画；done 可空。返回 lv_anim_start 的结果（要再设循环之类时用）
lv_anim_t *ui_anim_go(void *var, lv_anim_exec_xcb_t cb, int32_t from, int32_t to, uint32_t ms, lv_anim_path_cb_t path,
                      lv_anim_completed_cb_t done);
