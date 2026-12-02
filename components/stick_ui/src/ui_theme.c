// 主题：令牌的运行时结构（docs/ui-arch.md 第 2.2 节）。默认值全在 ui_tokens.def，这里只展开。
#include "ui_theme.h"

const ui_theme_t ui_theme_default = {
#define UI_TOKEN(name, type, def, desc) .name = (def),
#include "ui_tokens.def"
#undef UI_TOKEN
};

const ui_theme_t *g_ui_theme = &ui_theme_default;
