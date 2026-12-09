// 系统界面：状态栏、提示条、系统页、安全描边、主页、灯珠视图。只订阅 stick_status，不被其它组件直接调用画东西。
// 布局见 docs/design.md 第 6 节：layer_sys 安全描边，layer_top 状态栏（24 px）/ 提示条 / 系统页，screen 应用区。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { UI_MODE_KERNEL, UI_MODE_RESCUE } ui_mode_t;

// display_init、led_init、status_init 之后调用。name 是设备编号（主页、找设备页显示）。
esp_err_t ui_init(ui_mode_t mode, const char *name);

// 应用区容器（screen 上，状态栏下方，横屏 320×148）。动它要先 display_lock。
lv_obj_t *ui_app_root(void);

// 默认主页（IP、版本、运行时长）。没有前台应用时显示；M3 应用启动时关掉。
void ui_home_show(bool show);

// ---- 界面语言（docs/interfaces.md 第 4 节「界面语言」） ----
// 系统界面中英两套文字都编进固件，按 NVS ui/lang 选；没设过按中文。英文只用 ASCII，内置字库本来就有。
typedef enum { UI_LANG_ZH = 0, UI_LANG_EN = 1, UI_LANG_COUNT } ui_lang_t;
// 开机读 NVS（nvs_flash_init 之后、ui_init 之前调一次）
void ui_lang_load(void);
ui_lang_t ui_lang(void);
// "zh" / "en"
const char *ui_lang_code(void);
// 有没有人选过（配网页、设备网页、主机设过）；没选过时配网页按手机的语言先设一次
bool ui_lang_chosen(void);
bool ui_lang_parse(const char *code, ui_lang_t *out);
// 存 NVS 并立即重画（内部拿 display_lock，别先持锁；在 HTTP 等任务里调）。
// 返回 ESP_ERR_INVALID_ARG（不认识的代码）、NVS 错误、ESP_ERR_TIMEOUT（2 秒拿不到 LVGL 锁，已存，下次开机生效）
esp_err_t ui_lang_set_code(const char *code);
// 按当前语言取一句：UI_TR("恢复模式", "Rescue mode")。两句都要是常量（字库子集按字面量收字）。
#define UI_TR(zh, en) (ui_lang() == UI_LANG_EN ? (en) : (zh))

// ---- 界面风格（docs/interfaces.md 第 4 节「屏幕设置」；docs/ui-arch.md 第 0.1 节） ----
// 只在内核：存 NVS ui/style，开机按它选；没存过或存的不认识用默认 b（B 柔光）。恢复固件永远用 b，这一组函数不链接进去。
// 风格的 id 只用小写 ASCII；显示名（中英）在接口层（stick_apps 的 /v1/display），不进系统界面的内置字库。
#define UI_THEME_DEFAULT_ID "b"
int ui_theme_count(void);
const char *ui_theme_id_at(int i);   // 第 i 个风格的 id（登记顺序，默认的在最前）；越界 NULL
const char *ui_theme_id(void);       // 当前风格
bool ui_theme_known(const char *id);
// 存 NVS 并立即按新风格重建整套系统界面（不重启；应用区 ui_app_root 及其子对象不动）。内部拿 display_lock，别先持锁。
// 返回 ESP_ERR_INVALID_ARG（不认识的 id）、NVS 错误、ESP_ERR_TIMEOUT（2 秒拿不到 LVGL 锁：已存，下次开机生效）
esp_err_t ui_theme_set_id(const char *id);

// 字号阶梯（1.47 寸屏约 247 ppi，按一臂远可读定）
#define UI_FONT_SMALL 20  // 次要：标签、提示、状态栏
#define UI_FONT_BODY  24  // 正文
#define UI_FONT_TITLE 32  // 标题、关键值
#define UI_FONT_HUGE  48  // 大数字：内置子集只有数字与 : % . - + / 空格，其它字靠完整字库

// 中文字体（含 ASCII；图标回落到 Montserrat 符号）：size 取 20、24、32、48；其它值取不大于它的最近一档（小于 20 取 20）
const lv_font_t *ui_font(int size);
const lv_font_t *ui_font_display(void);  // 展示数字（约 72 号，只含 0–9 : / % - 空格）：只在内核的主屏用，恢复固件不链接
// C「仪器」风格的等宽字体（Cascadia Mono 子集：可打印 ASCII；只在内核，恢复固件不链接）。size 取 20、24、32、48，
// 其它值取不大于它的最近一档；中文不在里面（中文照旧用 ui_font）
const lv_font_t *ui_font_mono(int size);
const lv_font_t *ui_font_display_mono(void);   // C 风格的大号等宽数字（约 78 号，字符同 ui_font_display），只在内核

// 给某一档挂上完整字库（如存储区 TTF 用 tiny_ttf 建的同号字体），补内置子集没有的字；NULL 撤掉。
// size 必须是 20、24、32、48 之一。要先 display_lock。
void ui_font_register(int size, lv_font_t *full);

// 有交互时调用：点亮背光、重置调暗计时（空闲 60 s 调到 20%，300 s 关；系统页、提示条、安全描边出现时点亮）
void ui_activity(void);

// ---- 整屏样张预览（只在内核里用；docs/interfaces.md 第 4 节 /v1/ui/preview） ----
// 主机给的 320×172 整屏图盖在 layer_sys 最上面（状态栏、系统页、安全描边都被盖住），seconds 秒后自动撤掉并释放缓冲。
// rgb565 是 RGB565 小端、按行排列，len 必须是 UI_PREVIEW_BYTES；像素拷进 PSRAM，调用方的缓冲用完可释放。
// 再调一次就换图并重新计时；预览期间背光保持点亮。在 HTTP 等任务里调用，内部自己拿 display_lock（别先持锁）。
// 返回：ESP_ERR_INVALID_ARG（长度不对、seconds 不在 1–600）、ESP_ERR_INVALID_STATE（屏幕不是横屏 320×172）、
// ESP_ERR_NO_MEM、ESP_ERR_TIMEOUT（2 秒拿不到 LVGL 锁）。
#define UI_PREVIEW_W     320
#define UI_PREVIEW_H     172
#define UI_PREVIEW_BYTES (UI_PREVIEW_W * UI_PREVIEW_H * 2)   // 110080
#define UI_PREVIEW_MAX_S 600
esp_err_t ui_preview_show(const uint8_t *rgb565, size_t len, uint32_t seconds);
// 立即撤掉（没在显示也可以调）
void ui_preview_hide(void);
// 是否在显示；left_s 剩余秒数（向上取整，不在显示时为 0），可传 NULL
bool ui_preview_active(uint32_t *left_s);

// ---- HID 监视页（只在内核里用；docs/interfaces.md 第 8 节「监视页」） ----
// 应用区上方的一层：左边画电脑正在收到的键盘 / 鼠标输入，右边画状态（模式、状态、轮次、步骤、进度）。
// 左边的数据由 stick_hid 提供（ui_monitor_source），右边由应用（Lua monitor.set）或主机（POST /v1/monitor）设；
// 都没设时，网络来源解锁或在输出就自动显示「实时控制」。

#define UI_MON_RECENT 8
typedef struct {
    // 闸门与队列
    bool armed, app_allowed, active;
    int32_t armed_left_s;
    uint32_t queue;
    bool batch_on;
    uint8_t batch_src;              // 0 网络、1 应用（= hid_src_t）
    uint16_t batch_done, batch_count;
    char batch_tag[33];
    // 当前按住（含修饰键 0xE0–0xE7）与鼠标键
    uint8_t keys[24], nkeys, btn;
    // 最近按下的键，旧的在前；key_seq 每按一次加一
    uint8_t recent_code[UI_MON_RECENT], recent_mods[UI_MON_RECENT], nrecent;
    uint32_t key_seq, key_ms;
    // 鼠标：键按下计数与位、滚轮累计、相对位移累计、绝对坐标（0–32767）
    uint32_t btn_seq, btn_ms;
    uint8_t btn_last;
    int32_t wheel_sum;
    uint32_t wheel_ms;
    int32_t rel_x, rel_y;
    uint32_t rel_ms;
    uint16_t abs_x, abs_y;
    uint32_t abs_seq, abs_ms;
    bool gamepad;                   // USB 模式 xinput：圆章画手柄，最近按键一行写「手柄模式」（12-09）
} ui_hid_snap_t;                    // *_ms 是开机毫秒，0 = 没有过
typedef void (*ui_hid_source_t)(ui_hid_snap_t *out);

// stick_hid 初始化时登记数据源；登记后监视页才工作（恢复固件不登记，监视页代码不链接进去）
void ui_monitor_source(ui_hid_source_t fn);

// 配对请求的专门页（docs/web.md 第 6 节）：内核 main 调一次；不调（恢复固件）就用通用系统页，页面代码不链接
void ui_pair_page_enable(void);

typedef enum { UI_MON_READY, UI_MON_RUNNING, UI_MON_STOPPED, UI_MON_ERROR, UI_MON_DONE } ui_mon_state_t;
typedef enum { UI_MON_NONE, UI_MON_APP, UI_MON_HOST } ui_mon_owner_t;
#define UI_MON_NAME_MAX   48   // 各字段字节上限（UTF-8，不含 \0）；名字与大字放不下就循环滚动，上限同宏名
#define UI_MON_MODE_MAX   12
#define UI_MON_SOURCE_MAX 24
#define UI_MON_TITLE_MAX  48
#define UI_MON_LINE_MAX   48
typedef struct {
    char name[UI_MON_NAME_MAX + 1];       // 状态栏左边（空 = 设备编号）
    char mode[UI_MON_MODE_MAX + 1];       // 徽章，如 "LOOP" "单次"
    char source[UI_MON_SOURCE_MAX + 1];   // 徽章右边的小字，如 "Lua"
    char title[UI_MON_TITLE_MAX + 1];     // 大字（空 = 按 state：就绪 / 运行中 / 已停止 / 出错 / 完成）
    char line1[UI_MON_LINE_MAX + 1];      // 如 "第 12 轮"
    char line2[UI_MON_LINE_MAX + 1];      // 如 "3/7 保存"
    ui_mon_state_t state;
    int8_t progress;                      // 0–100；-1 = 不画进度条
} ui_mon_status_t;

const char *ui_mon_state_name(ui_mon_state_t s);        // "ready" "running" "stopped" "error" "done"
bool ui_mon_state_parse(const char *name, ui_mon_state_t *out);
// 设状态（整体替换）。ttl_ms 0 = 不过期（应用用）；主机给 1–3600 秒，过期自动清。任何来源都能覆盖。
void ui_monitor_set(const ui_mon_status_t *st, ui_mon_owner_t owner, uint32_t ttl_ms);
// 清状态：owner 为 UI_MON_NONE 时不论谁设的都清，否则只在是它设的时候清（应用停止时清自己的）
void ui_monitor_clear(ui_mon_owner_t owner);
// 读当前状态；没有返回 false。ttl_left_ms 0 = 不过期
bool ui_monitor_get(ui_mon_status_t *st, ui_mon_owner_t *owner, uint32_t *ttl_left_ms);
bool ui_monitor_visible(void);

#ifdef __cplusplus
}
#endif
