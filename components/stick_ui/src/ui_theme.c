// 主题：令牌的运行时结构（docs/ui-arch.md 第 2.2 节）。默认值全在 ui_tokens.def；各主题只写与默认不同的令牌
// （ui_theme_b.def、ui_theme_a.def、ui_theme_c.def），用「后写的指定初始化覆盖先写的」展开。
#include "ui_theme.h"

#define UI_TOKEN(name, type, def, desc) .name = (def),

// 水晶：ui_tokens.def 的默认值（2026-12-02 之前的样式）
const ui_theme_t ui_theme_default = {
#include "ui_tokens.def"
};

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Woverride-init"
#define UI_SET(name, val) .name = (val),
// B 柔光（默认）
const ui_theme_t ui_theme_b = {
#include "ui_tokens.def"
#include "ui_theme_b.def"
};
// A 极简、C 仪器：只被风格登记表（ui_theme_reg.c，只在内核）引用，恢复固件链接时丢掉
const ui_theme_t ui_theme_a = {
#include "ui_tokens.def"
#include "ui_theme_a.def"
};
const ui_theme_t ui_theme_c = {
#include "ui_tokens.def"
#include "ui_theme_c.def"
};
#undef UI_SET
#pragma GCC diagnostic pop

#undef UI_TOKEN

const ui_theme_t *g_ui_theme = &ui_theme_b;
