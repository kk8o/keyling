// stick_hid 内部接口：各源文件之间共用，不对外
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "stick_hid.h"

#define HID_RID_KEYBOARD 1
#define HID_RID_MOUSE    2
#define HID_RID_CONSUMER 3
#define HID_RID_ABSMOUSE 4   // 绝对指针，X/Y 0–32767（Windows 只映射到主显示器）
#define HID_ABS_MAX      0x7FFF

#define HID_QUEUE_MAX    4096  // 队列上限（项数：text 按字符计，时间线按记录计），PSRAM
#define HID_JSON_MAX     512   // 一次 POST /v1/hid 最多几个动作
#define HID_TEXT_MAX     256
#define HID_MOVE_MAX     2000
#define HID_WAIT_MAX     5000
#define HID_MEDIA_MAX    0x03FF  // 报告描述符里 Consumer 用途码的上限
#define HID_KEY_MOD_MIN  0xE0    // LCTRL；0xE0–0xE7 是修饰键
#define HID_KEY_MOD_MAX  0xE7

// ---- hid_tables.c ----
// ASCII → 键盘用途码（美式布局）。可打印字符与 \n \t；认不出返回 false
bool hid_ascii_key(char c, uint8_t *code, bool *shift);
bool hid_key_code_valid(uint16_t code);

// ---- hid_usb.c ----
esp_err_t hid_usb_install(void);
bool hid_usb_installed(void);
bool hid_usb_ready(void);
bool hid_usb_send(uint8_t report_id, const void *data, uint16_t len);
uint8_t hid_usb_leds(void);            // bit0 num、bit1 caps、bit2 scroll

// ---- stick_hid.c ----
void hid_core_usb_up(void);            // 枚举好或从挂起恢复：电脑端还记着按住的就补按再松开（TinyUSB 任务里调）
void hid_core_usb_lost(void);          // 拔出或挂起：丢掉队列、复位本地按键状态（TinyUSB 任务里调）
size_t hid_count_items(const hid_action_t *actions, size_t n);
void hid_schedule_restart(uint32_t delay_ms);

void hid_button_json(uint32_t since, uint32_t max, cJSON *o);   // GET /v1/button

// ---- hid_api.c ----
esp_err_t hid_api_register(void);
