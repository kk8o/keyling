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
enum { UI_SURFACE_CRYSTAL = 0, UI_SURFACE_GLASS = 1 };

typedef struct {
#define UI_TOKEN(name, type, def, desc) UI_TT_##type name;
#include "ui_tokens.def"
#undef UI_TOKEN
} ui_theme_t;

extern const ui_theme_t ui_theme_default;   // 水晶：ui_tokens.def 的默认值（Flash，const）
extern const ui_theme_t ui_theme_b;         // B 柔光（ui_theme_b.def），默认主题；恢复固件也用它
extern const ui_theme_t *g_ui_theme;        // 当前主题，指向 ui_theme_b

// 当前主题。预留（不实现）：ui_theme_set(const ui_theme_t *) 换指针后调 ui_rebuild(UI_REBUILD_THEME)
static inline const ui_theme_t *ui_theme(void) { return g_ui_theme; }
