// 板载 RGB 灯珠（GPIO38，WS2812 类，GRB）。只管怎么亮；亮什么由 stick_ui 按状态决定。
#pragma once
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    LED_PAT_OFF,
    LED_PAT_SOLID,
    LED_PAT_BLINK,    // 亮 250 ms / 灭 250 ms
    LED_PAT_SLOW,     // 亮 100 ms / 灭 1900 ms（心跳式提示）
    LED_PAT_BREATHE,  // 2 秒一个呼吸周期
    LED_PAT_FLASH,    // 快闪 80 ms / 80 ms
} led_pattern_t;

esp_err_t led_init(void);  // 起灯珠任务（core 0）
void led_show(led_pattern_t pat, uint8_t r, uint8_t g, uint8_t b);
void led_brightness(uint8_t pct);  // 总亮度上限，默认 25

#ifdef __cplusplus
}
#endif
