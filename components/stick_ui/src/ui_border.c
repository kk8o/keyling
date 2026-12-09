// 安全描边（layer_sys，HID 输出中）：三种风格三种画法，颜色都是琥珀（docs/ui-arch.md 第 0.1 节「安全标识」，
// 样张 tools/ui_directions.py 的 a3 / b3 / c3）：
//   B 四边琥珀柔光向内渐隐 + 整屏圆角细边（水晶样张的 hid_glow）。呼吸只动四条柔光的外侧不透明度（各自小块重画）；
//     整屏细边是静态的，动它会整屏重画。
//   A 整屏圆角琥珀细框（2 px，离屏边 1 px），静态。
//   C 四角琥珀括号（边长 16、粗 2），静态。
#include "ui_priv.h"
#include "ui_view.h"

#define GLOW_W    9
#define GLOW_LO   60
#define GLOW_HI   130
#define BRACKET   16    // C：括号边长
// 呼吸按这么大一档变（60–130 之间约 9 档，一个来回约 16 次）。每变一次，四条柔光连同它们底下的页面都要重画；
// 逐帧变（每秒约 33 次）时界面任务占掉核 1 的大半，优先级比它低的 Lua 任务几乎拿不到处理器——手柄引擎持续出报告时
// HID 一直算「输出中」，这个动画就一直在跑（12-09 实测：15 万次空循环平时 0.27 秒，这时 4–6 秒；宏播放器的回调 4 秒只跑 9 次）
#define GLOW_STEP 8
static lv_obj_t *s_border, *s_glow[4];   // 上、左、下、右（只有 B 有柔光）
static bool s_border_on;
static int32_t s_glow_v;                 // 现在画的是哪一档（-1 = 还没画过）

static void glow_exec(void *var, int32_t v)
{
    (void)var;
    v = GLOW_LO + (v - GLOW_LO + GLOW_STEP / 2) / GLOW_STEP * GLOW_STEP;
    if (v > GLOW_HI) v = GLOW_HI;
    if (v == s_glow_v) return;   // 同一档不动：设样式就会重画，哪怕值没变
    s_glow_v = v;
    lv_obj_set_style_bg_main_opa(s_glow[0], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_main_opa(s_glow[1], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_grad_opa(s_glow[2], (lv_opa_t)v, 0);
    lv_obj_set_style_bg_grad_opa(s_glow[3], (lv_opa_t)v, 0);
}

// 一道琥珀边：sides 是 LV_BORDER_SIDE_*
static lv_obj_t *amber_edge(int32_t x, int32_t y, int32_t w, int32_t h, int32_t r, lv_border_side_t sides)
{
    lv_obj_t *o = ui_box(s_border);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_size(o, w, h);
    lv_obj_set_style_radius(o, r, 0);
    lv_obj_set_style_border_width(o, 2, 0);
    lv_obj_set_style_border_side(o, sides, 0);
    lv_obj_set_style_border_color(o, UI_C_AMBER, 0);
    return o;
}

// A、C（只在内核，经 g_ui_kit_ext 调，恢复固件不链接）：A 整屏圆角细框；C 四角括号
void ui_border_plain(lv_obj_t *box, bool line)
{
    (void)box;
    if (!line) {
        amber_edge(1, 1, UI_W - 2, UI_H - 2, 12, LV_BORDER_SIDE_FULL);
        return;
    }
    const int32_t r = UI_W - 1 - BRACKET, b = UI_H - 1 - BRACKET;
    amber_edge(1, 1, BRACKET, BRACKET, 0, LV_BORDER_SIDE_TOP | LV_BORDER_SIDE_LEFT);
    amber_edge(r, 1, BRACKET, BRACKET, 0, LV_BORDER_SIDE_TOP | LV_BORDER_SIDE_RIGHT);
    amber_edge(1, b, BRACKET, BRACKET, 0, LV_BORDER_SIDE_BOTTOM | LV_BORDER_SIDE_LEFT);
    amber_edge(r, b, BRACKET, BRACKET, 0, LV_BORDER_SIDE_BOTTOM | LV_BORDER_SIDE_RIGHT);
}

static void border_build(lv_obj_t *parent)
{
    const uint8_t sf = ui_theme()->surface;
    s_border = ui_box(parent);
    lv_obj_set_size(s_border, UI_W, UI_H);
    s_glow[0] = s_glow[1] = s_glow[2] = s_glow[3] = NULL;
    s_border_on = false;   // 新对象是藏着的（换主题重建时，正在输出的下个 tick 重新亮起）
    s_glow_v = -1;
    lv_obj_set_hidden(s_border, true);
    if (sf >= UI_SURFACE_FLAT && g_ui_kit_ext) {
        g_ui_kit_ext->border(s_border, sf == UI_SURFACE_LINE);
        return;
    }
    for (int i = 0; i < 4; i++) {
        lv_obj_t *g = s_glow[i] = ui_box(s_border);
        const bool hor = !(i & 1);   // 上下两条横放
        lv_obj_set_size(g, hor ? UI_W : GLOW_W, hor ? GLOW_W : UI_H);
        lv_obj_set_pos(g, i == 3 ? UI_W - GLOW_W : 0, i == 2 ? UI_H - GLOW_W : 0);
        lv_obj_set_style_bg_color(g, UI_C_AMBER, 0);
        lv_obj_set_style_bg_grad_color(g, UI_C_AMBER, 0);
        lv_obj_set_style_bg_grad_dir(g, hor ? LV_GRAD_DIR_VER : LV_GRAD_DIR_HOR, 0);
        lv_obj_set_style_bg_opa(g, LV_OPA_COVER, 0);
        // 上、左：渐变起点在外侧；下、右：终点在外侧
        lv_obj_set_style_bg_main_opa(g, i < 2 ? GLOW_HI : 0, 0);
        lv_obj_set_style_bg_grad_opa(g, i < 2 ? 0 : GLOW_HI, 0);
    }
    lv_obj_t *rim = amber_edge(0, 0, UI_W, UI_H, 12, LV_BORDER_SIDE_FULL);
    lv_obj_set_style_border_opa(rim, 230, 0);
}

static void border_destroy(void) { s_border = s_glow[0] = s_glow[1] = s_glow[2] = s_glow[3] = NULL; }

static void border_update(const ui_model_t *m, uint32_t now)
{
    (void)now;
    const bool on = m->hid.border;
    if (on == s_border_on) return;
    s_border_on = on;
    lv_anim_delete(s_border, glow_exec);
    if (!s_glow[0]) {
        // A、C 静态，只显示 / 隐藏
    } else if (on) {   // 呼吸：约 2.4 s 一个来回，无限循环
        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, s_border);
        lv_anim_set_exec_cb(&a, glow_exec);
        lv_anim_set_values(&a, GLOW_HI, GLOW_LO);
        lv_anim_set_duration(&a, 1200);
        lv_anim_set_reverse_duration(&a, 1200);
        lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
        lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
        lv_anim_start(&a);
    } else {
        glow_exec(NULL, GLOW_HI);
    }
    lv_obj_set_hidden(s_border, !on);
}

// 安全标识没有文字：换语言不用动（rebuild 空）；换主题 destroy → build
const ui_view_t ui_view_border = {
    .name = "border", .layer = UI_LAYER_SYS, .build = border_build, .update = border_update, .destroy = border_destroy,
};
