// 屏幕设置：常亮亮度、空闲多久调暗、多久关背光（docs/ui-arch.md 第 2.7 节，接口见 docs/interfaces.md 第 4 节
// 「屏幕设置」）。存 NVS ui 命名空间；内核与恢复固件都按它点背光，设的接口只在内核（stick_apps/apps_display.c 的
// /v1/display，恢复固件不链接）。
// 不依赖 LVGL：界面数据快照（ui_model.c）每 tick 读它。
#pragma once
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

#define UI_DISPLAY_BRIGHTNESS_MIN 10      // 常亮亮度范围（%）
#define UI_DISPLAY_BRIGHTNESS_MAX 100
#define UI_DISPLAY_DIM_PCT        20      // 调暗时的亮度（%）；常亮亮度比它低时取常亮亮度
#define UI_DISPLAY_IDLE_MIN_S     10      // 调暗 / 关背光的空闲秒数下限（0 = 不调暗 / 不关）
#define UI_DISPLAY_IDLE_MAX_S     86400

typedef struct {
    uint8_t  brightness;   // 常亮亮度 10–100（%）
    uint32_t dim_s;        // 空闲多少秒调暗；0 = 不调暗
    uint32_t off_s;        // 空闲多少秒关背光；0 = 不关
} ui_display_cfg_t;

// 出厂值：80% / 60 秒调暗 / 300 秒关（与 2026-12-02 之前写死的一样）
#define UI_DISPLAY_DEFAULT {.brightness = 80, .dim_s = 60, .off_s = 300}

// 当前设置。第一次调用时读 NVS（没存过用出厂值），之后读内存里的副本。任何任务都能调。
void ui_display_get(ui_display_cfg_t *out);

// 校验、存 NVS、立即生效（并算一次「有动静」，让新亮度马上看得到）。
// 校验：亮度 10–100；dim_s、off_s 为 0 或 10–86400；两个都不为 0 时 off_s 要大于 dim_s。
// 返回 ESP_ERR_INVALID_ARG（不合规，什么也没改）或 NVS 错误（内存里已生效，重启后回到旧值）。
esp_err_t ui_display_set(const ui_display_cfg_t *cfg);

// 校验但不存。原因码给接口组装 message（文字放调用方：stick_ui/src 里的字面量会被字库脚本收进内置字库）
typedef enum {
    UI_DISPLAY_OK = 0,
    UI_DISPLAY_BAD_BRIGHTNESS,   // 不在 10–100
    UI_DISPLAY_BAD_DIM,          // 不是 0 也不在 10–86400
    UI_DISPLAY_BAD_OFF,
    UI_DISPLAY_BAD_ORDER,        // 两个都不为 0 但 off_s ≤ dim_s
} ui_display_why_t;
ui_display_why_t ui_display_check(const ui_display_cfg_t *cfg);

#ifdef __cplusplus
}
#endif
