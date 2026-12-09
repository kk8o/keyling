// 手柄小引擎（docs/pad-actions.md 第 8 节）：19 条通道各有一个当前片段，按时刻求值。
// 纯逻辑，不依赖 IDF；只在输出任务里调（不加锁）。求值全是整数运算，主机参考实现 host/stick/hidtl.py 的 pad_eval 逐点相同。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PAD_REPORT_LEN 20          // XInput 输入报告

// 通道：0–15 按钮位（11 不用）、16 左扳机、17 右扳机、18 左摇杆、19 右摇杆
#define PAD_CH_LT    16
#define PAD_CH_RT    17
#define PAD_CH_LEFT  18
#define PAD_CH_RIGHT 19
#define PAD_CH_N     20

#define PAD_CURVE_HOLD 0           // 跳到一个值并保持
#define PAD_CURVE_RAMP 1           // 从当前值过渡到目标
#define PAD_CURVE_OSC  2           // 振荡器（按钮是方波）
#define PAD_F_SMOOTH   1           // 过渡慢起慢停（只 ramp）
#define PAD_F_DEADZONE 2           // 出报告前按 XInput 死区映射（只摇杆）
#define PAD_DATA_MAX   8           // 一个片段最多几条数据记录
#define PAD_DUR_UNTIL  0xFFFF      // osc 的时长：一直做到被接管

// 电脑看到的手柄状态（最近一份报告）
typedef struct {
    uint16_t buttons;
    uint8_t lt, rt;
    int16_t lx, ly, rx, ry;
} pad_state_t;

typedef struct {
    uint8_t ch, curve;
    int32_t left_ms;               // −1 = 一直做到被接管
} pad_seg_info_t;

// 校验一个片段（PAD_SEG 的 a / b / c 与随后的数据）：合法返回 NULL，否则返回原因（静态字符串）
const char *pad_seg_check_head(uint8_t ch, uint8_t curve_flags, uint8_t n);
const char *pad_seg_check(uint8_t ch, uint8_t curve_flags, const uint16_t *p, const uint8_t *q, uint8_t n);

void pad_eng_reset(void);                                   // 全部回中、没有片段
void pad_eng_eval(int64_t t_us);                            // 把所有在变化的通道求到 t（到时长的变成保持）
// 新片段在 t 生效（调用前先 pad_eng_eval(t)）；数据已校验过
void pad_eng_seg(uint8_t ch, uint8_t curve_flags, const uint16_t *p, const uint8_t *q, uint8_t n, int64_t t_us, uint8_t src);
void pad_eng_button(uint8_t bit, bool on, uint8_t src);     // 旧记录：按钮保持
void pad_eng_trigger(uint8_t side, uint8_t v, uint8_t src); // 旧记录：扳机保持
void pad_eng_stick(uint8_t side, bool set_x, int16_t x, int16_t y, uint8_t src);   // 旧记录：摇杆保持（不给 x 就只改 y）
bool pad_eng_active(void);                                  // 有通道在变化（ramp / osc）
void pad_eng_freeze(uint8_t src);                           // src 来源在变化的通道停在当前值（连发中的按钮松开）
void pad_eng_report(uint8_t r[PAD_REPORT_LEN]);             // 按当前值出一份报告（映射死区；补上两份报告之间的按下又松开）
void pad_eng_sent(const uint8_t r[PAD_REPORT_LEN]);         // 这份报告交出去了
size_t pad_eng_segs(pad_seg_info_t *out, size_t max, int64_t t_us);   // 在变化的通道
void pad_report_state(const uint8_t r[PAD_REPORT_LEN], pad_state_t *o);
