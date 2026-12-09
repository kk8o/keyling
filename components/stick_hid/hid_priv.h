// stick_hid 内部接口：各源文件之间共用，不对外
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "stick_hid.h"
#include "hid_pad.h"

#define HID_RID_KEYBOARD 1
#define HID_RID_MOUSE    2
#define HID_RID_CONSUMER 3
#define HID_RID_ABSMOUSE 4   // 绝对指针，X/Y 0–32767（Windows 只映射到主显示器）
#define HID_ABS_MAX      0x7FFF
#define HID_RID_PAD      5    // 不是 HID 报告 ID：只在 xinput 模式里标记「XInput 输入报告」（20 字节）
#define HID_PAD_REPORT   20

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
// xinput = true：装 XInput 手柄的描述符（VID 045E PID 028E，厂商类接口），否则装复合 HID
esp_err_t hid_usb_install(bool xinput);
bool hid_usb_installed(void);
bool hid_usb_ready(void);
// hid 模式发 HID 报告；xinput 模式只认 HID_RID_PAD（20 字节 XInput 输入报告），别的报告 ID 返回 false
bool hid_usb_send(uint8_t report_id, const void *data, uint16_t len);
uint8_t hid_usb_leds(void);            // bit0 num、bit1 caps、bit2 scroll
// 电脑发给手柄的：震动（左大 / 右小马达 0–255）与玩家灯（XInput LED 动画号 0–15）；没收到过为 0
void hid_usb_pad_feedback(uint8_t *rumble_l, uint8_t *rumble_r, uint8_t *led);

// ---- hid_xinput.c ----
// TinyUSB 自定义类驱动（usbd_app_driver_get_cb 交给协议栈）；只在 xinput 模式的描述符里有它认的接口
bool xinput_ready(void);
bool xinput_send(const uint8_t *report, uint16_t len);
void xinput_feedback(uint8_t *rumble_l, uint8_t *rumble_r, uint8_t *led);

// ---- stick_hid.c ----
void hid_core_usb_up(void);            // 枚举好或从挂起恢复：电脑端还记着按住的就补按再松开（TinyUSB 任务里调）
void hid_core_usb_lost(void);          // 拔出或挂起：丢掉队列、复位本地按键状态（TinyUSB 任务里调）
void hid_core_pad_in_done(void);       // xinput：IN 端点一份报告发完（电脑取走了），叫醒输出任务（TinyUSB 任务里调）
#define HID_PROBE_MS_MIN 100
#define HID_PROBE_MS_MAX 10000
size_t hid_count_items(const hid_action_t *actions, size_t n);
void hid_schedule_restart(uint32_t delay_ms);

void hid_button_json(uint32_t since, uint32_t max, cJSON *o);   // GET /v1/button

// ---- hid_api.c ----
esp_err_t hid_api_register(void);
