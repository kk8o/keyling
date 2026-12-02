// 主题：ui_tokens.def 展开成的运行时结构（docs/ui-arch.md 第 2.2 节）。界面代码经 ui_priv.h 的 UI_C_* 等宏读它。
#pragma once
#include <stdint.h>

// 令牌类型 → 字段类型。都比 int 窄，参与运算时提升成 int，与原来的字面量算法一致（有符号、同样取整）
#define UI_TT_COLOR uint32_t   // 0xRRGGBB
#define UI_TT_RGB   uint32_t   // 0xRRGGBB（灯珠）
#define UI_TT_PX    int16_t
#define UI_TT_OPA   uint8_t
#define UI_TT_MIX   uint8_t
#define UI_TT_PCT   uint8_t
#define UI_TT_MS    uint16_t
#define UI_TT_KIND  uint8_t    // 枚举（如 surface）

// surface 令牌的取值
// 主屏版式也跟着它走：水晶、玻璃 → B 版式；扁平 → A 版式；线描 → C 版式（docs/ui-arch.md 第 0.1 节）
enum { UI_SURFACE_CRYSTAL = 0, UI_SURFACE_GLASS = 1, UI_SURFACE_FLAT = 2, UI_SURFACE_LINE = 3 };

typedef struct {
#define UI_TOKEN(name, type, def, desc) UI_TT_##type name;
#include "ui_tokens.def"
#undef UI_TOKEN
} ui_theme_t;

extern const ui_theme_t ui_theme_default;   // 水晶：ui_tokens.def 的默认值（Flash，const）；只当令牌默认值，不再登记给人选
extern const ui_theme_t ui_theme_b;         // B 柔光（ui_theme_b.def），默认主题；恢复固件永远用它
extern const ui_theme_t ui_theme_a;         // A 极简（ui_theme_a.def）：只在内核（登记表引用）
extern const ui_theme_t ui_theme_c;         // C 仪器（ui_theme_c.def）：只在内核（登记表引用）
extern const ui_theme_t *g_ui_theme;        // 当前主题：开机指向 ui_theme_b，内核按 NVS 换（ui_theme_reg.c），只在持 display_lock 时改

// 当前主题
static inline const ui_theme_t *ui_theme(void) { return g_ui_theme; }

// 风格登记表（ui_theme_reg.c，只在内核）：开机按 NVS ui/style 选主题。ui_init 在内核模式下经弱引用调它，
// 恢复固件不链接 ui_theme_reg.c（连同 A、C 主题），永远用 ui_theme_b、也不读这个设置。切换见 stick_ui.h 的 ui_theme_set_id
void ui_theme_load(void);
