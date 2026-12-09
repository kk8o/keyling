// 手柄小引擎（docs/pad-actions.md 第 8 节）。纯逻辑、全整数：改这里的算式要同步 host/stick/hidtl.py 的 pad_eval
//（对照样例 web/test/pad_eval_vectors.json，设备上由 firmware/test_hid 跑）。
#include "hid_pad.h"
#include <string.h>

static const int16_t SIN_Q[1025] = {
#include "hid_pad_sin.inc"
};

// XInput 头文件给的常见死区（XINPUT_GAMEPAD_LEFT / RIGHT_THUMB_DEADZONE）
static const int32_t DEADZONE[2] = {7849, 8689};

typedef struct {
    uint8_t curve;                  // PAD_CURVE_HOLD = 没在变化
    uint8_t flags, src;
    uint8_t duty;                   // osc 按钮：一个周期里按下占 duty / 256
    uint8_t fade0, fade1;           // osc：幅度渐变起止，0–255
    int8_t f[2];                    // osc：倍频
    uint16_t ph[2];                 // osc：相位，1/65536 周
    uint32_t dur_ms, period_ms;
    int64_t t0;
    int32_t from[2], to[2];         // ramp
    int32_t c[2], a[2];             // osc：中心、幅度
} seg_t;

static seg_t s_seg[PAD_CH_N];
static int32_t s_val[PAD_CH_N][2];  // 当前值（映射死区之前）：按钮 0/1，扳机 0–255，摇杆 x、y
static uint16_t s_sent_buttons;     // 最近交出去的那份报告里的按钮
static uint8_t s_toggles[16];       // 每个按钮自上一份报告以来变了几次（封顶 2）

static inline bool is_button(uint8_t ch) { return ch < 16; }
static inline bool is_stick(uint8_t ch) { return ch >= PAD_CH_LEFT; }
static inline int ncomp(uint8_t ch) { return is_stick(ch) ? 2 : 1; }

// 向下取整的除法（d > 0）；C 的 / 向零取整
static int64_t fdiv(int64_t n, int64_t d)
{
    int64_t q = n / d;
    if (n % d != 0 && n < 0) q--;
    return q;
}

// 五入：floor(n / d + 0.5)
static int64_t rnd(int64_t n, int64_t d) { return fdiv(2 * n + d, 2 * d); }

static int32_t clampi(int64_t v, int32_t lo, int32_t hi) { return (int32_t)(v < lo ? lo : v > hi ? hi : v); }

static int64_t isqrt64(int64_t n)
{
    if (n <= 0) return 0;
    int64_t x = n, y = (x + 1) / 2;
    while (y < x) {
        x = y;
        y = (x + n / x) / 2;
    }
    return x;
}

// idx：1/65536 周；返回 Q15（−32767–32767）
static int32_t sin16(uint32_t idx)
{
    const uint32_t i = (idx & 0xFFFF) >> 4;   // 一周 4096 等分
    const uint32_t j = i & 1023;
    switch (i >> 10) {
    case 0: return SIN_Q[j];
    case 1: return SIN_Q[1024 - j];
    case 2: return -SIN_Q[j];
    default: return -SIN_Q[1024 - j];
    }
}

static void set_button(uint8_t bit, int32_t v)
{
    if (s_val[bit][0] == v) return;
    s_val[bit][0] = v;
    if (s_toggles[bit] < 2) s_toggles[bit]++;
}

static void set_value(uint8_t ch, int k, int64_t v)
{
    if (is_button(ch)) set_button(ch, v ? 1 : 0);
    else if (is_stick(ch)) s_val[ch][k] = clampi(v, -32768, 32767);
    else s_val[ch][0] = clampi(v, 0, 255);
}

static void eval_ch(uint8_t ch, int64_t t)
{
    seg_t *s = &s_seg[ch];
    if (s->curve == PAD_CURVE_HOLD) return;
    int64_t e = t - s->t0;
    if (e < 0) e = 0;
    if (s->curve == PAD_CURVE_RAMP) {
        const int64_t d = (int64_t)s->dur_ms * 1000;
        if (e >= d) {
            for (int k = 0; k < ncomp(ch); k++) set_value(ch, k, s->to[k]);
            s->curve = PAD_CURVE_HOLD;
            return;
        }
        int64_t sq = fdiv(e * 32768, d);
        if (s->flags & PAD_F_SMOOTH) sq = fdiv(fdiv(sq * sq, 32768) * (98304 - 2 * sq), 32768);
        for (int k = 0; k < ncomp(ch); k++) set_value(ch, k, s->from[k] + rnd((int64_t)(s->to[k] - s->from[k]) * sq, 32768));
        return;
    }
    // osc
    const bool until = s->dur_ms == PAD_DUR_UNTIL;
    const int64_t d = (int64_t)s->dur_ms * 1000, period = (int64_t)s->period_ms * 1000;
    const bool done = !until && e >= d;
    if (done) e = d;
    const int64_t em = e % period;
    if (is_button(ch)) {
        set_button(ch, !done && em * 256 < (int64_t)s->duty * period);
    } else {
        int64_t g;   // 幅度渐变，Q12
        if (until) g = fdiv((int64_t)s->fade0 * 4096, 255);
        else {
            const int64_t ems = fdiv(e, 1000);
            g = fdiv(((int64_t)s->fade0 * (s->dur_ms - ems) + (int64_t)s->fade1 * ems) * 4096, 255 * (int64_t)s->dur_ms);
        }
        for (int k = 0; k < ncomp(ch); k++) {
            const int64_t turn = fdiv((int64_t)s->f[k] * em * 65536, period);
            const uint32_t idx = (uint32_t)(((turn + s->ph[k]) % 65536 + 65536) % 65536);
            set_value(ch, k, s->c[k] + rnd((int64_t)s->a[k] * sin16(idx) * g, (int64_t)32767 * 4096));
        }
    }
    if (done) s->curve = PAD_CURVE_HOLD;
}

const char *pad_seg_check_head(uint8_t ch, uint8_t cf, uint8_t n)
{
    const uint8_t curve = cf & 0x0F, flags = cf >> 4;
    if (ch >= PAD_CH_N || ch == 11) return "pad_seg 的通道认不出（0–15 按钮位、16 lt、17 rt、18 left、19 right）";
    if (curve > PAD_CURVE_OSC) return "pad_seg 的曲线认不出（0 hold、1 ramp、2 osc）";
    if (flags & ~(PAD_F_SMOOTH | PAD_F_DEADZONE)) return "pad_seg 的标志认不出";
    if ((flags & PAD_F_SMOOTH) && curve != PAD_CURVE_RAMP) return "慢起慢停只用于 ramp";
    if ((flags & PAD_F_DEADZONE) && !is_stick(ch)) return "死区映射只用于摇杆";
    if (curve == PAD_CURVE_RAMP && is_button(ch)) return "按钮不能 ramp";
    const uint8_t want = curve == PAD_CURVE_HOLD ? (is_stick(ch) ? 2 : 1)
                       : curve == PAD_CURVE_RAMP ? 3
                       : is_button(ch) ? 2 : is_stick(ch) ? 8 : 5;
    return n == want ? NULL : "pad_seg 后面的 pad_data 条数不对";
}

const char *pad_seg_check(uint8_t ch, uint8_t cf, const uint16_t *p, const uint8_t *q, uint8_t n)
{
    const char *bad = pad_seg_check_head(ch, cf, n);
    if (bad) return bad;
    const uint8_t curve = cf & 0x0F;
    (void)q;
    if (curve == PAD_CURVE_HOLD) {
        if (is_button(ch) && p[0] > 1) return "按钮的值只有 0 / 1";
        if (!is_button(ch) && !is_stick(ch) && p[0] > 255) return "扳机的值超出 0–255";
        return NULL;
    }
    if (curve == PAD_CURVE_RAMP) {
        if (!is_stick(ch) && (p[0] > 255 || p[1] != 0)) return "扳机的目标超出 0–255";
        return p[2] >= 1 ? NULL : "ramp 的时长要 1–65535 毫秒";
    }
    if (p[0] < 2) return "osc 的周期要 2–65535 毫秒";
    if (p[1] < 1) return "osc 的时长要 1–65534 毫秒，或 65535（一直做到被接管）";
    if (!is_button(ch) && !is_stick(ch) && (p[2] > 255 || p[3] > 255)) return "扳机的中心 / 幅度超出 0–255";
    if (is_stick(ch) && (p[3] > 32767 || p[6] > 32767)) return "摇杆的幅度超出 0–32767";
    return NULL;
}

void pad_eng_reset(void)
{
    memset(s_seg, 0, sizeof(s_seg));
    memset(s_val, 0, sizeof(s_val));
    memset(s_toggles, 0, sizeof(s_toggles));   // 回中不补「按下又松开」：没交出去的那一下就不交了
}

void pad_eng_eval(int64_t t)
{
    for (uint8_t ch = 0; ch < PAD_CH_N; ch++) eval_ch(ch, t);
}

void pad_eng_seg(uint8_t ch, uint8_t cf, const uint16_t *p, const uint8_t *q, uint8_t n, int64_t t, uint8_t src)
{
    (void)n;
    seg_t *s = &s_seg[ch];
    const uint8_t curve = cf & 0x0F;
    memset(s, 0, sizeof(*s));
    s->flags = cf >> 4;
    s->src = src;
    s->t0 = t;
    if (curve == PAD_CURVE_HOLD) {
        if (is_stick(ch)) {
            s_val[ch][0] = (int16_t)p[0];
            s_val[ch][1] = (int16_t)p[1];
        } else {
            set_value(ch, 0, p[0]);
        }
        return;
    }
    s->curve = curve;
    if (curve == PAD_CURVE_RAMP) {
        for (int k = 0; k < ncomp(ch); k++) s->from[k] = s_val[ch][k];
        s->to[0] = is_stick(ch) ? (int16_t)p[0] : p[0];
        s->to[1] = is_stick(ch) ? (int16_t)p[1] : 0;
        s->dur_ms = p[2];
        return;
    }
    s->period_ms = p[0];
    s->duty = q[0] ? q[0] : 128;
    s->dur_ms = p[1];
    if (!is_button(ch)) {
        s->c[0] = is_stick(ch) ? (int16_t)p[2] : p[2];
        s->f[0] = (int8_t)q[2];
        s->a[0] = p[3];
        s->fade0 = (uint8_t)(255 - q[3]);
        s->ph[0] = p[4];
        s->fade1 = (uint8_t)(255 - q[4]);
        if (is_stick(ch)) {
            s->c[1] = (int16_t)p[5];
            s->f[1] = (int8_t)q[5];
            s->a[1] = p[6];
            s->ph[1] = p[7];
        }
    }
    eval_ch(ch, t);   // 一下跳到起点
}

static void take(uint8_t ch, uint8_t src)
{
    memset(&s_seg[ch], 0, sizeof(s_seg[ch]));
    s_seg[ch].src = src;
}

void pad_eng_button(uint8_t bit, bool on, uint8_t src)
{
    take(bit, src);
    set_button(bit, on);
}

void pad_eng_trigger(uint8_t side, uint8_t v, uint8_t src)
{
    const uint8_t ch = side ? PAD_CH_RT : PAD_CH_LT;
    take(ch, src);
    s_val[ch][0] = v;
}

void pad_eng_stick(uint8_t side, bool set_x, int16_t x, int16_t y, uint8_t src)
{
    const uint8_t ch = side ? PAD_CH_RIGHT : PAD_CH_LEFT;
    take(ch, src);
    if (set_x) s_val[ch][0] = x;
    s_val[ch][1] = y;
}

bool pad_eng_active(void)
{
    for (uint8_t ch = 0; ch < PAD_CH_N; ch++) {
        if (s_seg[ch].curve != PAD_CURVE_HOLD) return true;
    }
    return false;
}

void pad_eng_freeze(uint8_t src)
{
    for (uint8_t ch = 0; ch < PAD_CH_N; ch++) {
        seg_t *s = &s_seg[ch];
        if (s->curve == PAD_CURVE_HOLD || s->src != src) continue;
        s->curve = PAD_CURVE_HOLD;
        if (is_button(ch)) set_button(ch, 0);   // 连发停下：松开
    }
}

void pad_eng_report(uint8_t r[PAD_REPORT_LEN])
{
    memset(r, 0, PAD_REPORT_LEN);
    r[1] = PAD_REPORT_LEN;
    uint16_t buttons = 0;
    for (uint8_t b = 0; b < 16; b++) {
        int v = s_val[b][0] != 0;
        // 两份报告之间变了两次又回到原样（按下又松开）：这一份先出中间那个状态，下一份再出现在的
        if (s_toggles[b] >= 2 && v == ((s_sent_buttons >> b) & 1)) v = !v;
        if (v) buttons |= (uint16_t)(1u << b);
    }
    r[2] = (uint8_t)buttons;
    r[3] = (uint8_t)(buttons >> 8);
    r[4] = (uint8_t)s_val[PAD_CH_LT][0];
    r[5] = (uint8_t)s_val[PAD_CH_RT][0];
    for (int side = 0; side < 2; side++) {
        const uint8_t ch = (uint8_t)(PAD_CH_LEFT + side);
        int64_t x = s_val[ch][0], y = s_val[ch][1];
        if ((s_seg[ch].flags & PAD_F_DEADZONE) && (x || y)) {
            const int64_t m = isqrt64(x * x + y * y);
            int64_t mm = DEADZONE[side] + fdiv(m * (32767 - DEADZONE[side]), 32767);
            if (mm > 32767) mm = 32767;
            x = clampi(rnd(x * mm, m), -32768, 32767);
            y = clampi(rnd(y * mm, m), -32768, 32767);
        }
        const uint16_t ux = (uint16_t)(int16_t)x, uy = (uint16_t)(int16_t)y;
        r[6 + 4 * side] = (uint8_t)ux;
        r[7 + 4 * side] = (uint8_t)(ux >> 8);
        r[8 + 4 * side] = (uint8_t)uy;
        r[9 + 4 * side] = (uint8_t)(uy >> 8);
    }
}

void pad_eng_sent(const uint8_t r[PAD_REPORT_LEN])
{
    s_sent_buttons = (uint16_t)(r[2] | r[3] << 8);
    for (uint8_t b = 0; b < 16; b++) {
        const int out = (s_sent_buttons >> b) & 1;
        s_toggles[b] = out == (s_val[b][0] != 0) ? 0 : 1;   // 出的是中间状态：还欠一次变化
    }
}

size_t pad_eng_segs(pad_seg_info_t *out, size_t max, int64_t t)
{
    size_t n = 0;
    for (uint8_t ch = 0; ch < PAD_CH_N && n < max; ch++) {
        const seg_t *s = &s_seg[ch];
        if (s->curve == PAD_CURVE_HOLD) continue;
        int64_t left = -1;
        if (!(s->curve == PAD_CURVE_OSC && s->dur_ms == PAD_DUR_UNTIL)) {
            left = (s->t0 + (int64_t)s->dur_ms * 1000 - t) / 1000;
            if (left < 0) left = 0;
        }
        out[n++] = (pad_seg_info_t){.ch = ch, .curve = s->curve, .left_ms = (int32_t)left};
    }
    return n;
}

void pad_report_state(const uint8_t r[PAD_REPORT_LEN], pad_state_t *o)
{
    o->buttons = (uint16_t)(r[2] | r[3] << 8);
    o->lt = r[4];
    o->rt = r[5];
    o->lx = (int16_t)(r[6] | r[7] << 8);
    o->ly = (int16_t)(r[8] | r[9] << 8);
    o->rx = (int16_t)(r[10] | r[11] << 8);
    o->ry = (int16_t)(r[12] | r[13] << 8);
}
