// 提示条（layer_top）：浮在主屏下部的胶囊，左边实心色圆 + 深色图标，右边 20 号文字（样张 out/ui/styles/B/02-toast、13-paired，
// tools/ui_styles.py 的 toast()）。显示哪一条、显示多久、何时淡出由 ui_model 定（toast 段），这里只跟着它的阶段放动画。
// A、C（out/ui/styles/{A,C}/02-toast、13-paired）：胶囊是深底 + 状态色细框（C 方角、色块是方块），下面自带一条整屏宽的
// 底色带（主屏底部有日期 / 秒刻度，不带底的话会叠字）：A 从胶囊顶上 8 px 到屏底，C 从 20 px 起、带顶一条细线。
#include <stdio.h>
#include <string.h>
#include "misc/lv_text_private.h"   // lv_text_get_next_line（不在公开头里）
#include "ui_priv.h"
#include "ui_view.h"

#define TOAST_Y       130   // 单行时的顶边；折两行时往上长，底边不动
#define TOAST_H       34
#define TOAST_BALL_X  19    // 色圆圆心离左沿
#define TOAST_BALL_R  11
#define TOAST_TEXT_X  40    // 文字左边离左沿
#define TOAST_BASE    24    // 第一行基线离顶边
#define TOAST_PAD     56    // 宽 = 文字宽 + 56（左边色圆与留白 40，右边 16）
#define TOAST_TEXT_W  (UI_W - 16 - TOAST_PAD)   // 文字最宽：屏宽减两侧 8 px
#define TOAST_RIM_OPA 120   // 亮边 = 状态色
#define TOAST_TINT    41    // B 胶囊：不透明实底，提示条本色里掺 16% 状态色（站长 12-02 定的方案 D：玻璃半透明会透出重影）
#define BAND_A        8     // 底色带顶边在胶囊顶上多少：A
#define BAND_C        20    // C（C1 的日期顶在 y≈114）
#define BAND_B        42    // B 渐隐底幕：顶边在胶囊顶上 42 px，往下渐到实色
#define BAND_B_SOLID  14    //   胶囊顶上 14 px 起是实色（被挡的那行字整行淡掉，不露半截）
#define BAND_B_OPA    245   //   实色段的不透明度

static lv_obj_t *s_toast, *s_toast_ball, *s_toast_icon, *s_toast_lbl;
static lv_obj_t *s_toast_lbl2;                   // 两行还放不下时的第二行：循环滚动（站长 12-02：不截断）
static lv_obj_t *s_band, *s_band_line;           // 底色带：A、C 实色（C 带顶细线），B 渐隐底幕
static uint32_t s_toast_seq;                     // 画过的 toast 段序号
static ui_toast_phase_t s_toast_ph;              // 画过的阶段
static uint32_t s_toast_n;                       // 画过的是第几条

// ---------- 底色带（只在内核：经 g_ui_kit_ext->band 调，恢复固件不链接） ----------
// 盖住主屏、应用里被提示条挡住的那一截，免得透出重影：A、C 是实色带（C 带顶一条细线），B 是从透明渐到底色的
// 渐隐底幕（后面的内容自然淡出）。跟着胶囊动：位移同步，透明度改它自己的 bg_opa（不走整块图层；B 的竖向渐变
// 各段透明度与 bg_opa 相乘，见 LVGL lv_draw_sw_fill.c）
enum { BAND_BUILD, BAND_Y, BAND_OPA, BAND_TOP, BAND_FADE, BAND_RESET, BAND_SHOW };
enum { BAND_KIND_A, BAND_KIND_C, BAND_KIND_B };   // BAND_BUILD 的 v

static void band_opa(int32_t v)
{
    lv_obj_set_style_bg_opa(s_band, (lv_opa_t)LV_CLAMP(0, v, 255), 0);
    if (s_band_line) lv_obj_set_style_bg_opa(s_band_line, (lv_opa_t)LV_CLAMP(0, v, 255), 0);
}
static void band_fade(void *o, int32_t v) { (void)o, band_opa(v); }
static void band_fade_done(lv_anim_t *a) { lv_obj_set_hidden(a->var, true); }

void ui_toast_band(int op, int32_t v, lv_obj_t *parent)
{
    switch (op) {
    case BAND_BUILD:   // 先建，压在胶囊下面；C 带顶一条细线，B 是竖向渐变（渐变终点在 BAND_TOP 里按高度定）
        s_band = ui_box(parent);
        lv_obj_set_style_bg_color(s_band, UI_C_BG_TOP, 0);
        lv_obj_set_hidden(s_band, true);
        if (v == BAND_KIND_B) {
            lv_obj_set_style_bg_grad_color(s_band, UI_C_BG_TOP, 0);
            lv_obj_set_style_bg_grad_dir(s_band, LV_GRAD_DIR_VER, 0);
            lv_obj_set_style_bg_main_opa(s_band, LV_OPA_TRANSP, 0);
            lv_obj_set_style_bg_grad_opa(s_band, BAND_B_OPA, 0);
            lv_obj_set_style_bg_main_stop(s_band, 0, 0);
        } else if (v == BAND_KIND_C) {
            s_band_line = ui_box(s_band);
            lv_obj_set_pos(s_band_line, UI_M, 0);
            lv_obj_set_size(s_band_line, UI_W - 2 * UI_M, 1);
            lv_obj_set_style_bg_color(s_band_line, UI_C_LINE, 0);
        }
        band_opa(LV_OPA_COVER);
        break;
    case BAND_Y: lv_obj_set_style_translate_y(s_band, v, 0); break;
    case BAND_OPA: band_opa(v); break;
    case BAND_TOP: {   // v = 胶囊顶边：带顶在它上面 A 8 px、C 20 px、B 42 px，到屏底
        const uint8_t sf = ui_theme()->surface;
        const int32_t top = v - (sf == UI_SURFACE_LINE ? BAND_C : sf == UI_SURFACE_GLASS ? BAND_B : BAND_A);
        lv_obj_set_pos(s_band, 0, top);
        lv_obj_set_size(s_band, UI_W, UI_H - top);
        if (sf == UI_SURFACE_GLASS)   // 渐变到胶囊顶上 BAND_B_SOLID 处为止，再往下是实色
            lv_obj_set_style_bg_grad_stop(s_band, (int32_t)((BAND_B - BAND_B_SOLID) * 255 / (UI_H - top)), 0);
        break;
    }
    case BAND_FADE: ui_anim_go(s_band, band_fade, LV_OPA_COVER, 0, UI_ANIM_FADE, lv_anim_path_ease_in, band_fade_done); break;
    case BAND_RESET:
        lv_anim_delete(s_band, NULL);
        lv_obj_set_hidden(s_band, true);
        band_opa(LV_OPA_COVER);
        break;
    case BAND_SHOW:   // 入场：从透明起，位移由 BAND_Y 跟着胶囊
        lv_anim_delete(s_band, NULL);
        band_opa(0);
        lv_obj_set_hidden(s_band, false);
        break;
    }
}

static bool s_band_off;   // 这一条不用底色带（B 的主页：日期与胶囊已让开，底幕只会把时钟下半截淡掉）

static void band(int op, int32_t v)
{
    if (s_band && !s_band_off) g_ui_kit_ext->band(op, v, NULL);
}

static void anim_y(void *o, int32_t v)
{
    lv_obj_set_style_translate_y(o, v, 0);
    band(BAND_Y, v);
}
static void anim_opa(void *o, int32_t v)
{
    lv_obj_set_style_opa(o, (lv_opa_t)LV_CLAMP(0, v, 255), 0);
    band(BAND_OPA, v);
}
static void anim_opa_done(lv_anim_t *a) { lv_obj_remove_local_style_prop(a->var, LV_STYLE_OPA, 0); }

static void toast_build(lv_obj_t *parent)
{
    const uint8_t sf = ui_theme()->surface;
    const bool plain = sf >= UI_SURFACE_FLAT && g_ui_kit_ext;
    s_band = s_band_line = NULL;
    if (g_ui_kit_ext && (plain || sf == UI_SURFACE_GLASS))
        g_ui_kit_ext->band(BAND_BUILD, sf == UI_SURFACE_LINE ? BAND_KIND_C : sf == UI_SURFACE_GLASS ? BAND_KIND_B : BAND_KIND_A,
                           parent);
    s_toast = ui_crystal(parent, 0, 0, 100, TOAST_H, TOAST_H / 2, UI_C_TOAST, UI_XTL_SOFT);
    if (sf == UI_SURFACE_GLASS) lv_obj_set_style_bg_opa(s_toast, LV_OPA_COVER, 0);   // 实底，颜色随状态（toast_layout）
    if (plain) {   // 面板默认不填充：提示条要盖住下面的内容（A #141414、C 底色）
        lv_obj_set_style_bg_color(s_toast, sf == UI_SURFACE_LINE ? UI_C_BG_TOP : UI_C_SURF, 0);
        lv_obj_set_style_bg_opa(s_toast, LV_OPA_COVER, 0);
    } else {   // 黑色投影（样张：下移 3、模糊 6）
        lv_obj_set_style_shadow_color(s_toast, lv_color_black(), 0);
        lv_obj_set_style_shadow_opa(s_toast, 90, 0);
        lv_obj_set_style_shadow_width(s_toast, 12, 0);
        lv_obj_set_style_shadow_offset_y(s_toast, 3, 0);
    }
    // 子对象坐标按内容区（外框内缩 o）算，下面按样张的外框坐标减 o
    const int32_t o = lv_obj_get_style_space_left(s_toast, 0);
    s_toast_ball = ui_ball(s_toast, TOAST_BALL_X - o, TOAST_H / 2 - o, TOAST_BALL_R, UI_C_AMBER, 0);
    s_toast_icon = ui_icon(s_toast_ball, UI_IC_NONE, 18, UI_C_INK);
    lv_obj_center(s_toast_icon);
    s_toast_lbl = ui_label(s_toast, ui_font(UI_FONT_SMALL), UI_C_T1, "");
    // 折行（WRAP）；高度由 toast_layout 按量好的行数定，字数按两行量好，不会被裁。
    // 不能用 CLIP：LVGL 9 的 CLIP 不折行（lv_label_set_long_mode 里 expand = 1），两行的字会挤在第一行被裁掉
    lv_label_set_long_mode(s_toast_lbl, LV_LABEL_LONG_MODE_WRAP);
    ui_label_base(s_toast_lbl, TOAST_TEXT_X - o, TOAST_BASE - o);
    s_toast_lbl2 = ui_label(s_toast, ui_font(UI_FONT_SMALL), UI_C_T1, "");
    lv_obj_set_width(s_toast_lbl2, TOAST_TEXT_W);
    ui_label_marquee(s_toast_lbl2);
    ui_label_lines(s_toast_lbl2, 1);
    ui_label_base(s_toast_lbl2, TOAST_TEXT_X - o, TOAST_BASE - o + lv_font_get_line_height(ui_font(UI_FONT_SMALL)));
    lv_obj_set_hidden(s_toast_lbl2, true);
    lv_obj_set_hidden(s_toast, true);
    // 新对象还什么都没画：缓存退到「什么也没画过」，正在显示的那条下个 tick 重新入场（换主题时）
    const struct ui_model_toast *t = &ui_model_get()->toast;
    s_toast_seq = t->seq - 1;
    s_toast_ph = UI_TOAST_NONE;
    s_toast_n = t->n - 1;
}

static void toast_destroy(void)
{
    s_toast = s_toast_ball = s_toast_icon = s_toast_lbl = s_toast_lbl2 = s_band = s_band_line = NULL;
}

// 提示条的文字、尺寸、颜色（不含动画）
static void toast_layout(status_id_t id, const char *detail)
{
    char txt[STATUS_DETAIL_MAX + 48];
    const char *title = ui_status_text(id);
    if (detail[0]) snprintf(txt, sizeof(txt), "%s · %s", title, ui_detail_text(id, detail));
    else snprintf(txt, sizeof(txt), "%s", title);
    const lv_color_t c = ui_color_of(id);
    ui_crystal_set_color(s_toast_ball, c);
    ui_icon_set(s_toast_icon, ui_icon_of(id), UI_C_INK);   // 实心色圆上的深色图标

    // 按文字定尺寸：一行放得下就一行；放不下折两行；两行还放不下，第一行照折、其余放第二行循环滚动
    lv_point_t sz;
    const lv_font_t *f = ui_font(UI_FONT_SMALL);
    const int32_t lh = lv_font_get_line_height(f);
    lv_text_get_size(&sz, txt, f, 0, 0, TOAST_TEXT_W, LV_TEXT_FLAG_NONE);
    const int lines = sz.y > lh ? 2 : 1;
    const bool run = sz.y > 2 * lh;
    if (run) {
        lv_text_attributes_t at;
        lv_text_attributes_init(&at);
        at.max_width = TOAST_TEXT_W;
        const uint32_t brk = lv_text_get_next_line(txt, (uint32_t)strlen(txt), f, NULL, &at);
        ui_marquee_text(s_toast_lbl2, txt + brk);
        txt[brk] = 0;
    }
    lv_obj_set_hidden(s_toast_lbl2, !run);
    lv_label_set_text(s_toast_lbl, txt);
    const int32_t w = (lines > 1 ? TOAST_TEXT_W : sz.x) + TOAST_PAD, h = TOAST_H + (lines - 1) * lh;
    lv_obj_set_width(s_toast_lbl, w - TOAST_PAD);
    ui_label_lines(s_toast_lbl, run ? 1 : lines);
    ui_crystal_set_size(s_toast, w, h);
    lv_obj_set_pos(s_toast, (UI_W - w) / 2, TOAST_Y + TOAST_H - h);
    const int32_t o = lv_obj_get_style_space_left(s_toast, 0);
    lv_obj_set_y(s_toast_ball, h / 2 - TOAST_BALL_R - o);
    ui_crystal_set_rim(s_toast, c, TOAST_RIM_OPA);   // 亮边 = 状态色（故障红、急停琥珀、成功绿）
    if (ui_theme()->surface == UI_SURFACE_GLASS)      // B 的实底掺一点状态色，一眼分得出是哪类消息
        lv_obj_set_style_bg_color(s_toast, lv_color_mix(c, UI_C_TOAST, TOAST_TINT), 0);
    band(BAND_TOP, TOAST_Y + TOAST_H - h);
}

static void toast_update(const ui_model_t *m, uint32_t now)
{
    (void)now;
    const struct ui_model_toast *t = &m->toast;
    if (t->seq == s_toast_seq) return;
    s_toast_seq = t->seq;
    const ui_toast_phase_t ph = s_toast_ph;
    const uint32_t n = s_toast_n;
    s_toast_ph = t->phase;
    s_toast_n = t->n;
    if (ph == UI_TOAST_SHOW && t->phase == UI_TOAST_FADE && t->n == n) {   // 到时：淡出，淡完再取下一条
        ui_anim_fade_out(s_toast, true);
        band(BAND_FADE, 0);
        return;
    }
    if (ph == UI_TOAST_FADE && (t->phase != UI_TOAST_FADE || t->n != n)) {   // 淡完：收起（下一条可能紧接着出来）
        lv_anim_delete(s_toast, NULL);
        lv_obj_set_hidden(s_toast, true);
        lv_obj_remove_local_style_prop(s_toast, LV_STYLE_OPA, 0);
        band(BAND_RESET, 0);
    }
    if (t->phase != UI_TOAST_SHOW || t->n == n) return;
    // 底色带每条入场时定：B 主页在显示（没有前台应用、监视页没开）就不加，见 ui_home.c 的 home_b_update
    s_band_off = ui_theme()->surface == UI_SURFACE_GLASS && m->home.want && !m->mon.visible;
    toast_layout(t->id, t->detail);

    // 入场：从下方 22 px 上浮到位（轻微回弹）并淡入
    lv_anim_delete(s_toast, NULL);
    lv_obj_set_style_opa(s_toast, LV_OPA_TRANSP, 0);
    lv_obj_set_style_translate_y(s_toast, 22, 0);
    ui_anim_go(s_toast, anim_y, 22, 0, UI_ANIM_TOAST, lv_anim_path_overshoot, NULL);
    band(BAND_SHOW, 0);
    band(BAND_Y, 22);
    ui_anim_go(s_toast, anim_opa, 0, 255, UI_ANIM_TOAST * 5 / 8, lv_anim_path_ease_out, anim_opa_done);
    lv_obj_set_hidden(s_toast, false);
}

// 换语言：正在显示的提示条按新语言重排（不重放入场）。换主题不走这里（整体 destroy → build）
static void toast_rebuild(ui_rebuild_why_t why)
{
    (void)why;
    const ui_model_t *m = ui_model_get();
    if (s_toast_ph == UI_TOAST_SHOW) toast_layout(m->toast.id, m->toast.detail);
}

const ui_view_t ui_view_toast = {
    .name = "toast", .layer = UI_LAYER_TOP, .build = toast_build, .update = toast_update, .destroy = toast_destroy,
    .rebuild = toast_rebuild,
};
