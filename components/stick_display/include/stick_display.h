// ST7789 + LVGL + 背光 + 截屏。引脚与面板参数取自 stick_board.h。
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { DISPLAY_LANDSCAPE, DISPLAY_PORTRAIT } display_orient_t;

// 初始化 SPI、面板、LVGL（esp_lvgl_port 的任务钉在 core 1）、背光（LEDC PWM，默认 80%）。
// 横屏 320×172，竖屏 172×320。
esp_err_t display_init(display_orient_t orient);

lv_display_t *display_get(void);
uint16_t display_width(void);
uint16_t display_height(void);

// 动 LVGL 对象前后必须加锁。timeout_ms = 0 表示一直等。
bool display_lock(uint32_t timeout_ms);
void display_unlock(void);

// 背光 0–100
void    display_backlight(uint8_t pct);
uint8_t display_backlight_get(void);

// 截屏：屏幕上实际显示的内容（全部层），RGB565 小端、按行排列，w*h*2 字节，调用方 free()。
// 实现：flush 回调把每块同时拷进 PSRAM 影子帧缓冲，这里加锁复制一份。
esp_err_t display_snap(uint16_t **px, uint16_t *w, uint16_t *h);

#ifdef __cplusplus
}
#endif
