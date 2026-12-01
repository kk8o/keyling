// 绑定：ui（LVGL 9 薄绑定）。对象 = userdata + 元表；LVGL 删掉对象时（obj:delete、ui.clear、父对象删除）
// LV_EVENT_DELETE 回调把 userdata 标记失效，之后再用抛 "deleted object"。
// 规矩：持 display_lock 期间不调用任何可能抛错的 Lua API（先在锁外解析、分配，锁内只动 LVGL）。
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include "esp_heap_caps.h"
#include "lvgl.h"
#include "misc/cache/instance/lv_image_cache.h"  // lv_image_cache_drop（不在公开头里）
#include "stick_board.h"
#include "stick_display.h"
#include "stick_sd.h"
#include "stick_ui.h"
#include "lua_priv.h"

#define UI_MT      "stick.ui"
#define LOCK_MS    2000
#define TEXT_MAX   4096
#define QR_MAX     1024
#define POINTS_MAX 256

enum { T_ROOT, T_BOX, T_LABEL, T_BAR, T_ARC, T_LINE, T_QR, T_IMAGE, T__N };
static const char *const TYPE_NAME[T__N] = {"root", "box", "label", "bar", "arc", "line", "qr", "image"};
#define B(t)  (1u << (t))
#define T_ALL (B(T_BOX) | B(T_LABEL) | B(T_BAR) | B(T_ARC) | B(T_LINE) | B(T_QR) | B(T_IMAGE))

typedef struct {
    lv_obj_t *obj;
    lrt_app_t *app;
    uint8_t type;
    bool dead;
    void *extra;        // line：点数组；qr：文本；image：lv_image_dsc_t + 像素
    size_t extra_size;  // 计入应用内存
} uiobj_t;

// ---------- 属性表 ----------
enum {
    P_X, P_Y, P_W, P_H, P_ALIGN, P_HIDDEN, P_BG, P_BG_OPA, P_BORDER, P_BORDER_COLOR, P_RADIUS, P_PAD, P_OPA,
    P_TEXT, P_COLOR, P_FONT, P_TEXT_ALIGN, P_LONG, P_VALUE, P_MIN, P_MAX, P_START, P_END, P_WIDTH,
    P_POINTS, P_SIZE, P_SRC, P__N
};
typedef enum { V_INT, V_SIZE, V_ALIGN, V_BOOL, V_COLOR, V_TEXT, V_FONT, V_TALIGN, V_LONG, V_POINTS, V_FILE } vkind_t;

static const struct {
    const char *name;
    uint8_t kind;
    uint32_t types;
    int32_t lo, hi;
} PROPS[P__N] = {
    [P_X] = {"x", V_INT, T_ALL, -10000, 10000},
    [P_Y] = {"y", V_INT, T_ALL, -10000, 10000},
    [P_W] = {"w", V_SIZE, T_ALL, 0, 10000},
    [P_H] = {"h", V_SIZE, T_ALL, 0, 10000},
    [P_ALIGN] = {"align", V_ALIGN, T_ALL, 0, 0},
    [P_HIDDEN] = {"hidden", V_BOOL, T_ALL, 0, 0},
    [P_BG] = {"bg", V_COLOR, T_ALL, 0, 0xFFFFFF},
    [P_BG_OPA] = {"bg_opa", V_INT, T_ALL, 0, 255},
    [P_BORDER] = {"border", V_INT, T_ALL, 0, 100},
    [P_BORDER_COLOR] = {"border_color", V_COLOR, T_ALL, 0, 0xFFFFFF},
    [P_RADIUS] = {"radius", V_INT, T_ALL, 0, 1000},
    [P_PAD] = {"pad", V_INT, T_ALL, 0, 1000},
    [P_OPA] = {"opa", V_INT, T_ALL, 0, 255},
    [P_TEXT] = {"text", V_TEXT, B(T_LABEL) | B(T_QR), 0, 0},
    [P_COLOR] = {"color", V_COLOR, B(T_LABEL) | B(T_BAR) | B(T_ARC) | B(T_LINE) | B(T_QR), 0, 0xFFFFFF},
    [P_FONT] = {"font", V_FONT, B(T_LABEL), 0, 0},
    [P_TEXT_ALIGN] = {"text_align", V_TALIGN, B(T_LABEL), 0, 0},
    [P_LONG] = {"long", V_LONG, B(T_LABEL), 0, 0},
    [P_VALUE] = {"value", V_INT, B(T_BAR) | B(T_ARC), -1000000000, 1000000000},
    [P_MIN] = {"min", V_INT, B(T_BAR) | B(T_ARC), -1000000000, 1000000000},
    [P_MAX] = {"max", V_INT, B(T_BAR) | B(T_ARC), -1000000000, 1000000000},
    [P_START] = {"start_angle", V_INT, B(T_ARC), -360, 720},
    [P_END] = {"end_angle", V_INT, B(T_ARC), -360, 720},
    [P_WIDTH] = {"width", V_INT, B(T_ARC) | B(T_LINE), 0, 200},
    [P_POINTS] = {"points", V_POINTS, B(T_LINE), -10000, 10000},
    [P_SIZE] = {"size", V_INT, B(T_QR), 10, 320},
    [P_SRC] = {"src", V_FILE, B(T_IMAGE), 0, 0},
};

static const char *const ALIGN_NAME[] = {"top_left", "top_mid", "top_right", "left_mid", "center", "right_mid",
                                         "bottom_left", "bottom_mid", "bottom_right", NULL};
static const lv_align_t ALIGN_VAL[] = {LV_ALIGN_TOP_LEFT, LV_ALIGN_TOP_MID, LV_ALIGN_TOP_RIGHT,
                                       LV_ALIGN_LEFT_MID, LV_ALIGN_CENTER, LV_ALIGN_RIGHT_MID,
                                       LV_ALIGN_BOTTOM_LEFT, LV_ALIGN_BOTTOM_MID, LV_ALIGN_BOTTOM_RIGHT};
static const char *const TALIGN_NAME[] = {"left", "center", "right", NULL};
static const lv_text_align_t TALIGN_VAL[] = {LV_TEXT_ALIGN_LEFT, LV_TEXT_ALIGN_CENTER, LV_TEXT_ALIGN_RIGHT};
static const char *const LONG_NAME[] = {"wrap", "dot", "scroll", "clip", NULL};
static const lv_label_long_mode_t LONG_VAL[] = {LV_LABEL_LONG_MODE_WRAP, LV_LABEL_LONG_MODE_DOTS,
                                                LV_LABEL_LONG_MODE_SCROLL, LV_LABEL_LONG_MODE_CLIP};

typedef struct {
    uint32_t has;
    int32_t v[P__N];
    uint8_t wk, hk;        // 0 像素 1 content 2 百分比
    int tidx;              // 属性表在栈上的位置
    const char *text;
    size_t text_len;
    const char *src;
    uint32_t npoints;
} props_t;

typedef struct {
    void *ptr;
    size_t size;
    uint32_t n;
} extra_t;

#define HAS(p, id) ((p)->has & (1u << (id)))

static char *s_tmp;                 // get / children 的临时缓冲（下次用时释放，防抛错泄漏）
static size_t s_tmp_cap;

static void *tmp_buf(size_t n)
{
    if (n > s_tmp_cap) {
        free(s_tmp);
        s_tmp = malloc(n);
        s_tmp_cap = s_tmp ? n : 0;
    }
    return s_tmp;
}

// ---------- 对象表 ----------
static int perr(lua_State *L, int type, int id, const char *what)
{
    return luaL_error(L, "ui.%s: property '%s' expects %s", TYPE_NAME[type], PROPS[id].name, what);
}

static int find_name(const char *const *names, const char *s)
{
    for (int i = 0; names[i]; i++)
        if (strcmp(names[i], s) == 0) return i;
    return -1;
}

static bool int_value(lua_State *L, int idx, int32_t lo, int32_t hi, int32_t *out)
{
    if (lua_type(L, idx) != LUA_TNUMBER) return false;
    int isint;
    lua_Integer v = lua_tointegerx(L, idx, &isint);
    if (!isint || v < lo || v > hi) return false;
    *out = (int32_t)v;
    return true;
}

static void parse_value(lua_State *L, int idx, int type, int id, props_t *p)
{
    char what[64];
    const char *s;
    int k;
    switch (PROPS[id].kind) {
    case V_INT:
    case V_COLOR:
        if (!int_value(L, idx, PROPS[id].lo, PROPS[id].hi, &p->v[id])) {
            if (PROPS[id].kind == V_COLOR) perr(L, type, id, "a color 0xRRGGBB");
            snprintf(what, sizeof(what), "an integer %d..%d", (int)PROPS[id].lo, (int)PROPS[id].hi);
            perr(L, type, id, what);
        }
        break;
    case V_SIZE: {
        uint8_t *kind = id == P_W ? &p->wk : &p->hk;
        if (lua_type(L, idx) == LUA_TNUMBER) {
            if (!int_value(L, idx, 0, 10000, &p->v[id])) perr(L, type, id, "0..10000, \"content\" or \"N%\"");
            *kind = 0;
        } else if (lua_type(L, idx) == LUA_TSTRING) {
            s = lua_tostring(L, idx);
            char *end;
            long pct = strtol(s, &end, 10);
            if (strcmp(s, "content") == 0) *kind = 1;
            else if (end != s && strcmp(end, "%") == 0 && pct >= 0 && pct <= 1000) {
                *kind = 2;
                p->v[id] = (int32_t)pct;
            } else perr(L, type, id, "0..10000, \"content\" or \"N%\"");
        } else perr(L, type, id, "0..10000, \"content\" or \"N%\"");
        break;
    }
    case V_ALIGN:
        if (lua_type(L, idx) != LUA_TSTRING || (k = find_name(ALIGN_NAME, lua_tostring(L, idx))) < 0)
            perr(L, type, id, "top_left|top_mid|top_right|left_mid|center|right_mid|bottom_left|bottom_mid|bottom_right");
        p->v[id] = k;
        break;
    case V_TALIGN:
        if (lua_type(L, idx) != LUA_TSTRING || (k = find_name(TALIGN_NAME, lua_tostring(L, idx))) < 0)
            perr(L, type, id, "left|center|right");
        p->v[id] = k;
        break;
    case V_LONG:
        if (lua_type(L, idx) != LUA_TSTRING || (k = find_name(LONG_NAME, lua_tostring(L, idx))) < 0)
            perr(L, type, id, "wrap|dot|scroll|clip");
        p->v[id] = k;
        break;
    case V_BOOL:
        if (lua_type(L, idx) != LUA_TBOOLEAN) perr(L, type, id, "a boolean");
        p->v[id] = lua_toboolean(L, idx);
        break;
    case V_FONT: {  // 只认字号阶梯的四档（stick_ui.h）
        int32_t f = 0;
        if (!int_value(L, idx, UI_FONT_SMALL, UI_FONT_HUGE, &f) ||
            (f != UI_FONT_SMALL && f != UI_FONT_BODY && f != UI_FONT_TITLE && f != UI_FONT_HUGE))
            perr(L, type, id, "20, 24, 32 or 48");
        p->v[id] = f;
        break;
    }
    case V_TEXT: {
        int t = lua_type(L, idx);
        if (t != LUA_TSTRING && t != LUA_TNUMBER) perr(L, type, id, "a string");
        size_t n = 0;
        if (t == LUA_TSTRING) lua_tolstring(L, idx, &n);
        if (n > (type == T_QR ? QR_MAX : TEXT_MAX)) perr(L, type, id, type == T_QR ? "at most 1024 bytes" : "at most 4096 bytes");
        break;
    }
    case V_FILE:
        if (lua_type(L, idx) != LUA_TSTRING || !lrt_name_ok(lua_tostring(L, idx)))
            perr(L, type, id, "a file name in the app directory");
        break;
    case V_POINTS: {
        if (lua_type(L, idx) != LUA_TTABLE) perr(L, type, id, "{{x,y},{x,y},...}");
        lua_Integer n = (lua_Integer)lua_rawlen(L, idx);
        if (n < 2 || n > POINTS_MAX) perr(L, type, id, "2..256 points");
        luaL_checkstack(L, 3, NULL);
        for (lua_Integer i = 1; i <= n; i++) {
            lua_rawgeti(L, idx, i);
            int32_t xy;
            bool ok = lua_type(L, -1) == LUA_TTABLE;
            for (int j = 1; ok && j <= 2; j++) {
                lua_rawgeti(L, -1, j);
                ok = int_value(L, -1, PROPS[id].lo, PROPS[id].hi, &xy);
                lua_pop(L, 1);
            }
            lua_pop(L, 1);
            if (!ok) perr(L, type, id, "{{x,y},...} with integer coordinates");
        }
        p->npoints = (uint32_t)n;
        break;
    }
    }
}

// 解析 props（idx 处的表，可省）。会把 text / src 的字符串留在栈顶，调用期间不被回收。
static void parse_props(lua_State *L, int idx, int type, props_t *p)
{
    memset(p, 0, sizeof(*p));
    if (lua_isnoneornil(L, idx)) return;
    if (type == T_ROOT) luaL_error(L, "ui.root() is read-only");
    luaL_checktype(L, idx, LUA_TTABLE);
    idx = lua_absindex(L, idx);
    p->tidx = idx;
    luaL_checkstack(L, 6, NULL);
    lua_pushnil(L);
    while (lua_next(L, idx)) {
        if (lua_type(L, -2) != LUA_TSTRING) luaL_error(L, "ui.%s: property names must be strings", TYPE_NAME[type]);
        const char *k = lua_tostring(L, -2);
        int id = -1;
        for (int i = 0; i < P__N; i++)
            if (strcmp(PROPS[i].name, k) == 0) id = i;
        if (id < 0) luaL_error(L, "ui.%s: unknown property '%s'", TYPE_NAME[type], k);
        if (!(PROPS[id].types & B(type))) luaL_error(L, "ui.%s: property '%s' is not supported", TYPE_NAME[type], k);
        parse_value(L, -1, type, id, p);
        p->has |= 1u << id;
        lua_pop(L, 1);
    }
    if (HAS(p, P_TEXT)) {
        lua_getfield(L, idx, "text");
        p->text = lua_tolstring(L, -1, &p->text_len);  // 数字在这里转成字符串（留在栈上）
    }
    if (HAS(p, P_SRC)) {
        lua_getfield(L, idx, "src");
        p->src = lua_tostring(L, -1);
    }
}

// ---------- 附加数据（点、二维码文本、图片）：锁外准备 ----------
static void extra_discard(extra_t *ex)
{
    heap_caps_free(ex->ptr);
    ex->ptr = NULL;
}

static void *extra_alloc(lua_State *L, lrt_app_t *a, size_t n)
{
    if (a->mem + n > a->mem_max) luaL_error(L, "not enough memory");
    void *p = heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!p) luaL_error(L, "not enough memory");
    return p;
}

#define IMG_DATA_OFF ((sizeof(lv_image_dsc_t) + 63) & ~(size_t)63)

// "sd:<名字>" 从应用卡目录读：卡锁最多等 100 毫秒，持锁期间不抛错
static const char *sd_lock(void)
{
    switch (sd_acquire_wait(100)) {
    case SD_OK:   return NULL;
    case SD_BUSY: return "sd_busy";
    default:      return "no_card";
    }
}

static void load_image(lua_State *L, lrt_app_t *a, const char *name, extra_t *ex)
{
    const bool on_sd = strncmp(name, "sd:", 3) == 0;
    char path[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    if (on_sd) {
        if (!lrt_sd_path(a, name + 3, false, path, sizeof(path))) luaL_error(L, "ui.image: bad_path '%s'", name);
    } else {
        snprintf(path, sizeof(path), "%s/apps/%s/%s", BOARD_FS_ROOT, a->id, name);
    }
    const char *le = on_sd ? sd_lock() : NULL;
    if (le) luaL_error(L, "ui.image: '%s': %s", name, le);
    struct stat st;
    const bool found = stat(path, &st) == 0 && S_ISREG(st.st_mode);
    if (on_sd) sd_release();
    if (!found) luaL_error(L, "ui.image: '%s' not found", name);
    size_t fsize = (size_t)st.st_size;
    if (fsize <= sizeof(lv_image_header_t) || fsize > LRT_IMAGE_MAX) luaL_error(L, "ui.image: '%s' size out of range (max 1 MB)", name);
    size_t data_size = fsize - sizeof(lv_image_header_t);
    size_t total = IMG_DATA_OFF + data_size;
    uint8_t *buf = extra_alloc(L, a, total);
    lv_image_dsc_t *dsc = (lv_image_dsc_t *)buf;
    memset(dsc, 0, sizeof(*dsc));
    if (on_sd && (le = sd_lock()) != NULL) {
        heap_caps_free(buf);
        luaL_error(L, "ui.image: '%s': %s", name, le);
    }
    FILE *f = fopen(path, "rb");
    bool ok = f && fread(&dsc->header, 1, sizeof(lv_image_header_t), f) == sizeof(lv_image_header_t) &&
              fread(buf + IMG_DATA_OFF, 1, data_size, f) == data_size;
    if (f) fclose(f);
    if (on_sd) sd_release();
    const char *why = !ok ? "read failed" : NULL;
    if (!why && dsc->header.magic != LV_IMAGE_HEADER_MAGIC) why = "not an LVGL 9 binary image";
    if (!why && (dsc->header.flags & LV_IMAGE_FLAGS_COMPRESSED)) why = "compressed images are not supported";
    if (!why) {
        uint32_t stride = dsc->header.stride ? dsc->header.stride
                                             : lv_draw_buf_width_to_stride(dsc->header.w, (lv_color_format_t)dsc->header.cf);
        if ((size_t)stride * dsc->header.h > data_size || dsc->header.w == 0 || dsc->header.h == 0) why = "truncated image data";
    }
    if (why) {
        heap_caps_free(buf);
        luaL_error(L, "ui.image: '%s': %s", name, why);
    }
    dsc->data = buf + IMG_DATA_OFF;
    dsc->data_size = (uint32_t)data_size;
    ex->ptr = buf;
    ex->size = total;
}

static void prepare_extra(lua_State *L, lrt_app_t *a, int type, const props_t *p, extra_t *ex)
{
    memset(ex, 0, sizeof(*ex));
    if (type == T_IMAGE && HAS(p, P_SRC)) load_image(L, a, p->src, ex);
    if (type == T_QR && HAS(p, P_TEXT)) {
        ex->size = p->text_len + 1;
        ex->ptr = extra_alloc(L, a, ex->size);
        memcpy(ex->ptr, p->text, p->text_len + 1);
    }
    if (type == T_LINE && HAS(p, P_POINTS)) {
        luaL_checkstack(L, 4, NULL);
        lua_getfield(L, p->tidx, "points");  // 已校验，下面只读不抛
        int t = lua_gettop(L);
        ex->n = p->npoints;
        ex->size = sizeof(lv_point_precise_t) * ex->n;
        ex->ptr = extra_alloc(L, a, ex->size);
        lv_point_precise_t *pts = ex->ptr;
        for (uint32_t i = 0; i < ex->n; i++) {
            lua_rawgeti(L, t, (lua_Integer)i + 1);
            lua_rawgeti(L, -1, 1);
            lua_rawgeti(L, -2, 2);
            pts[i].x = (lv_value_precise_t)lua_tointeger(L, -2);
            pts[i].y = (lv_value_precise_t)lua_tointeger(L, -1);
            lua_pop(L, 3);
        }
        lua_pop(L, 1);
    }
}

// 以下在锁内调用
static void extra_drop(uiobj_t *u)
{
    if (!u->extra) return;
    if (u->type == T_IMAGE) lv_image_cache_drop(u->extra);
    heap_caps_free(u->extra);
    u->app->mem -= u->extra_size;
    u->extra = NULL;
    u->extra_size = 0;
}

static void extra_take(uiobj_t *u, extra_t *ex)
{
    extra_drop(u);
    u->extra = ex->ptr;
    u->extra_size = ex->size;
    u->app->mem += ex->size;
    ex->ptr = NULL;
}

static void on_delete(lv_event_t *e)
{
    uiobj_t *u = lv_event_get_user_data(e);
    if (!u) return;
    extra_drop(u);
    u->obj = NULL;
    u->dead = true;
    u->app->ui_dead++;
}

// ---------- 应用属性（锁内，不抛错） ----------
static int32_t size_val(uint8_t kind, int32_t v)
{
    return kind == 1 ? LV_SIZE_CONTENT : kind == 2 ? lv_pct(v) : v;
}

static void apply(uiobj_t *u, const props_t *p, extra_t *ex)
{
    lv_obj_t *o = u->obj;
    const int32_t *v = p->v;
    if (HAS(p, P_LONG)) lv_label_set_long_mode(o, LONG_VAL[v[P_LONG]]);
    if (HAS(p, P_W)) lv_obj_set_width(o, size_val(p->wk, v[P_W]));
    if (HAS(p, P_H)) lv_obj_set_height(o, size_val(p->hk, v[P_H]));
    if (HAS(p, P_ALIGN)) lv_obj_set_align(o, ALIGN_VAL[v[P_ALIGN]]);
    if (HAS(p, P_X)) lv_obj_set_x(o, v[P_X]);
    if (HAS(p, P_Y)) lv_obj_set_y(o, v[P_Y]);
    if (HAS(p, P_HIDDEN)) lv_obj_set_hidden(o, v[P_HIDDEN] != 0);
    if (HAS(p, P_OPA)) lv_obj_set_style_opa(o, (lv_opa_t)v[P_OPA], 0);
    if (HAS(p, P_BG) && u->type != T_QR) {
        lv_obj_set_style_bg_color(o, lv_color_hex((uint32_t)v[P_BG]), 0);
        if (!HAS(p, P_BG_OPA) && lv_obj_get_style_bg_opa(o, 0) == LV_OPA_TRANSP) lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    }
    if (HAS(p, P_BG_OPA)) lv_obj_set_style_bg_opa(o, (lv_opa_t)v[P_BG_OPA], 0);
    if (HAS(p, P_BORDER)) lv_obj_set_style_border_width(o, v[P_BORDER], 0);
    if (HAS(p, P_BORDER_COLOR)) lv_obj_set_style_border_color(o, lv_color_hex((uint32_t)v[P_BORDER_COLOR]), 0);
    if (HAS(p, P_RADIUS)) lv_obj_set_style_radius(o, v[P_RADIUS], 0);
    if (HAS(p, P_PAD)) lv_obj_set_style_pad_all(o, v[P_PAD], 0);
    lv_color_t c = lv_color_hex((uint32_t)v[P_COLOR]);

    switch (u->type) {
    case T_LABEL:
        if (HAS(p, P_COLOR)) lv_obj_set_style_text_color(o, c, 0);
        if (HAS(p, P_FONT)) lv_obj_set_style_text_font(o, ui_font(v[P_FONT]), 0);
        if (HAS(p, P_TEXT_ALIGN)) lv_obj_set_style_text_align(o, TALIGN_VAL[v[P_TEXT_ALIGN]], 0);
        if (HAS(p, P_TEXT)) lv_label_set_text(o, p->text);
        break;
    case T_BAR:
        if (HAS(p, P_MIN) || HAS(p, P_MAX))
            lv_bar_set_range(o, HAS(p, P_MIN) ? v[P_MIN] : lv_bar_get_min_value(o), HAS(p, P_MAX) ? v[P_MAX] : lv_bar_get_max_value(o));
        if (HAS(p, P_COLOR)) lv_obj_set_style_bg_color(o, c, LV_PART_INDICATOR);
        if (HAS(p, P_VALUE)) lv_bar_set_value(o, v[P_VALUE], LV_ANIM_OFF);
        break;
    case T_ARC:
        if (HAS(p, P_MIN) || HAS(p, P_MAX))
            lv_arc_set_range(o, HAS(p, P_MIN) ? v[P_MIN] : lv_arc_get_min_value(o), HAS(p, P_MAX) ? v[P_MAX] : lv_arc_get_max_value(o));
        if (HAS(p, P_START) || HAS(p, P_END))
            lv_arc_set_bg_angles(o, HAS(p, P_START) ? v[P_START] : lv_arc_get_bg_angle_start(o),
                                 HAS(p, P_END) ? v[P_END] : lv_arc_get_bg_angle_end(o));
        if (HAS(p, P_WIDTH)) {
            lv_obj_set_style_arc_width(o, v[P_WIDTH], LV_PART_MAIN);
            lv_obj_set_style_arc_width(o, v[P_WIDTH], LV_PART_INDICATOR);
        }
        if (HAS(p, P_COLOR)) lv_obj_set_style_arc_color(o, c, LV_PART_INDICATOR);
        if (HAS(p, P_VALUE)) lv_arc_set_value(o, v[P_VALUE]);
        break;
    case T_LINE:
        if (HAS(p, P_COLOR)) lv_obj_set_style_line_color(o, c, 0);
        if (HAS(p, P_WIDTH)) lv_obj_set_style_line_width(o, v[P_WIDTH], 0);
        if (ex->ptr) {
            lv_line_set_points(o, ex->ptr, ex->n);
            extra_take(u, ex);
        }
        break;
    case T_QR:
        if (HAS(p, P_SIZE)) lv_qrcode_set_size(o, v[P_SIZE]);
        if (HAS(p, P_COLOR)) lv_qrcode_set_dark_color(o, c);
        if (HAS(p, P_BG)) lv_qrcode_set_light_color(o, lv_color_hex((uint32_t)v[P_BG]));
        if (ex->ptr) extra_take(u, ex);
        if (u->extra && (HAS(p, P_TEXT) || HAS(p, P_SIZE) || HAS(p, P_COLOR) || HAS(p, P_BG)))
            lv_qrcode_update(o, u->extra, (uint32_t)strlen(u->extra));
        break;
    case T_IMAGE:
        if (ex->ptr) {
            lv_image_set_src(o, ex->ptr);
            extra_take(u, ex);
        }
        break;
    default: break;
    }
}

static lv_obj_t *create_obj(lv_obj_t *parent, int type)
{
    lv_obj_t *o = NULL;
    switch (type) {
    case T_BOX:
        o = lv_obj_create(parent);
        if (o) lv_obj_remove_style_all(o);
        break;
    case T_LABEL:
        o = lv_label_create(parent);
        if (o) {
            lv_obj_set_style_text_font(o, ui_font(UI_FONT_BODY), 0);
            lv_obj_set_style_text_color(o, lv_color_hex(0xFFFFFF), 0);
            lv_label_set_text(o, "");
        }
        break;
    case T_BAR:
        o = lv_bar_create(parent);
        if (o) {
            lv_obj_set_style_bg_color(o, lv_color_hex(0x303030), LV_PART_MAIN);
            lv_obj_set_style_bg_opa(o, LV_OPA_COVER, LV_PART_MAIN);
            lv_obj_set_style_bg_color(o, lv_color_hex(0x4A90E2), LV_PART_INDICATOR);
            lv_obj_set_style_bg_opa(o, LV_OPA_COVER, LV_PART_INDICATOR);
        }
        break;
    case T_ARC:
        o = lv_arc_create(parent);
        if (o) {
            lv_obj_remove_style(o, NULL, LV_PART_KNOB);
            lv_obj_set_style_arc_color(o, lv_color_hex(0x303030), LV_PART_MAIN);
            lv_obj_set_style_arc_color(o, lv_color_hex(0x4A90E2), LV_PART_INDICATOR);
            lv_obj_set_style_arc_width(o, 8, LV_PART_MAIN);
            lv_obj_set_style_arc_width(o, 8, LV_PART_INDICATOR);
        }
        break;
    case T_LINE:
        o = lv_line_create(parent);
        if (o) {
            lv_obj_set_style_line_color(o, lv_color_hex(0xFFFFFF), 0);
            lv_obj_set_style_line_width(o, 2, 0);
        }
        break;
    case T_QR:
        o = lv_qrcode_create(parent);
        if (o) {
            lv_qrcode_set_size(o, 100);
            lv_qrcode_set_dark_color(o, lv_color_hex(0x000000));
            lv_qrcode_set_light_color(o, lv_color_hex(0xFFFFFF));
        }
        break;
    case T_IMAGE: o = lv_image_create(parent); break;
    default: break;
    }
    if (o) {
        lv_obj_set_scrollable(o, false);
        lv_obj_set_clickable(o, false);
    }
    return o;
}

// ---------- 对象表与检查 ----------
static void push_objs(lua_State *L, lrt_app_t *a) { lua_rawgeti(L, LUA_REGISTRYINDEX, a->ui_objs_ref); }

// 删掉对象表里失效的 userdata（只赋 nil，不分配）
static void sweep(lua_State *L, lrt_app_t *a)
{
    if (!a->ui_dead) return;
    a->ui_dead = 0;
    push_objs(L, a);
    int t = lua_gettop(L);
    lua_pushnil(L);
    while (lua_next(L, t)) {
        uiobj_t *u = lua_touserdata(L, -1);
        lua_pop(L, 1);
        if (u && u->dead) {
            lua_pushvalue(L, -1);
            lua_pushnil(L);
            lua_rawset(L, t);
        }
    }
    lua_pop(L, 1);
}

static uiobj_t *check_obj(lua_State *L, int idx)
{
    uiobj_t *u = luaL_checkudata(L, idx, UI_MT);
    if (u->dead || !u->obj) luaL_error(L, "deleted object");
    return u;
}

static void lock(lua_State *L)
{
    if (!display_lock(LOCK_MS)) luaL_error(L, "display busy");
}

// ---------- 创建 ----------
static int ui_create(lua_State *L, int type)
{
    lrt_app_t *a = lrt_app(L);
    sweep(L, a);
    // 父对象可省：ui.label(nil, props) 或 ui.label(props) 都挂在应用区根上
    if (lua_type(L, 1) == LUA_TTABLE) {
        lua_settop(L, 1);
        lua_pushnil(L);
        lua_insert(L, 1);
    }
    if (lua_gettop(L) < 1) lua_settop(L, 1);
    if (lua_isnil(L, 1)) {
        lua_rawgeti(L, LUA_REGISTRYINDEX, a->ui_root_ref);
        lua_replace(L, 1);
    }
    uiobj_t *parent = check_obj(L, 1);
    props_t p;
    parse_props(L, 2, type, &p);
    luaL_checkstack(L, 8, NULL);

    uiobj_t *u = lua_newuserdatauv(L, sizeof(*u), 0);
    memset(u, 0, sizeof(*u));
    u->app = a;
    u->type = (uint8_t)type;
    u->dead = true;  // 建好 LVGL 对象前算失效
    luaL_setmetatable(L, UI_MT);
    int uidx = lua_gettop(L);
    push_objs(L, a);
    lua_pushvalue(L, uidx);
    lua_rawsetp(L, -2, u);
    lua_pop(L, 1);

    a->ui_dead++;  // 下面抛错时这个 userdata 留在表里，下次清掉
    extra_t ex;
    prepare_extra(L, a, type, &p, &ex);
    if (!display_lock(LOCK_MS)) {
        extra_discard(&ex);
        return luaL_error(L, "display busy");
    }
    lv_obj_t *o = create_obj(parent->obj, type);
    if (o) {
        u->obj = o;
        u->dead = false;
        lv_obj_set_user_data(o, u);
        lv_obj_add_event_cb(o, on_delete, LV_EVENT_DELETE, u);
        apply(u, &p, &ex);
    }
    display_unlock();
    if (!o) {
        extra_discard(&ex);
        return luaL_error(L, "ui.%s: LVGL out of memory", TYPE_NAME[type]);
    }
    a->ui_dead--;
    extra_discard(&ex);  // 正常情况下已被 apply 接管（ptr 为 NULL）
    lua_settop(L, uidx);
    return 1;
}

static int u_box(lua_State *L) { return ui_create(L, T_BOX); }
static int u_label(lua_State *L) { return ui_create(L, T_LABEL); }
static int u_bar(lua_State *L) { return ui_create(L, T_BAR); }
static int u_arc(lua_State *L) { return ui_create(L, T_ARC); }
static int u_line(lua_State *L) { return ui_create(L, T_LINE); }
static int u_qr(lua_State *L) { return ui_create(L, T_QR); }
static int u_image(lua_State *L) { return ui_create(L, T_IMAGE); }

static int u_root(lua_State *L)
{
    lua_rawgeti(L, LUA_REGISTRYINDEX, lrt_app(L)->ui_root_ref);
    return 1;
}

static int u_clear(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    lock(L);
    lv_obj_clean(ui_app_root());
    display_unlock();
    sweep(L, a);
    return 0;
}

// ---------- 方法 ----------
static int m_set(lua_State *L)
{
    uiobj_t *u = check_obj(L, 1);
    props_t p;
    parse_props(L, 2, u->type, &p);
    extra_t ex;
    prepare_extra(L, u->app, u->type, &p, &ex);
    if (!display_lock(LOCK_MS)) {
        extra_discard(&ex);
        return luaL_error(L, "display busy");
    }
    if (u->obj) apply(u, &p, &ex);
    display_unlock();
    extra_discard(&ex);
    lua_settop(L, 1);
    return 1;  // 返回自己，便于链式调用
}

enum { G_X, G_Y, G_W, G_H, G_HIDDEN, G_OPA, G_TEXT, G_VALUE, G_MIN, G_MAX, G_TYPE };
static const char *const GET_NAME[] = {"x", "y", "w", "h", "hidden", "opa", "text", "value", "min", "max", "type", NULL};

static int m_get(lua_State *L)
{
    uiobj_t *u = check_obj(L, 1);
    const char *name = luaL_checkstring(L, 2);
    int g = find_name(GET_NAME, name);
    if (g < 0) return luaL_error(L, "ui.%s: cannot get '%s'", TYPE_NAME[u->type], name);
    if (g == G_TYPE) {
        lua_pushstring(L, TYPE_NAME[u->type]);
        return 1;
    }
    bool is_val = u->type == T_BAR || u->type == T_ARC;
    if ((g == G_TEXT && u->type != T_LABEL && u->type != T_QR) || (g >= G_VALUE && g <= G_MAX && !is_val))
        return luaL_error(L, "ui.%s: cannot get '%s'", TYPE_NAME[u->type], name);
    lock(L);
    lv_obj_t *o = u->obj;
    int32_t v = 0;
    const char *txt = NULL;
    switch (g) {
    case G_X: lv_obj_update_layout(o); v = lv_obj_get_x(o); break;
    case G_Y: lv_obj_update_layout(o); v = lv_obj_get_y(o); break;
    case G_W: lv_obj_update_layout(o); v = lv_obj_get_width(o); break;
    case G_H: lv_obj_update_layout(o); v = lv_obj_get_height(o); break;
    case G_HIDDEN: v = lv_obj_is_hidden(o); break;
    case G_OPA: v = lv_obj_get_style_opa(o, 0); break;
    case G_VALUE: v = u->type == T_BAR ? lv_bar_get_value(o) : lv_arc_get_value(o); break;
    case G_MIN: v = u->type == T_BAR ? lv_bar_get_min_value(o) : lv_arc_get_min_value(o); break;
    case G_MAX: v = u->type == T_BAR ? lv_bar_get_max_value(o) : lv_arc_get_max_value(o); break;
    case G_TEXT: {
        const char *s = u->type == T_LABEL ? lv_label_get_text(o) : (const char *)u->extra;
        if (!s) s = "";
        size_t n = strlen(s) + 1;
        char *b = tmp_buf(n);
        if (b) {
            memcpy(b, s, n);
            txt = b;
        }
        break;
    }
    default: break;
    }
    display_unlock();
    if (g == G_HIDDEN) lua_pushboolean(L, v);
    else if (g == G_TEXT) {
        if (!txt) return luaL_error(L, "not enough memory");
        lua_pushstring(L, txt);
    } else lua_pushinteger(L, v);
    return 1;
}

static int m_delete(lua_State *L)
{
    uiobj_t *u = check_obj(L, 1);
    if (u->type == T_ROOT) return luaL_error(L, "cannot delete ui.root()");
    lock(L);
    if (u->obj) lv_obj_delete(u->obj);
    display_unlock();
    sweep(L, u->app);
    return 0;
}

static int m_children(lua_State *L)
{
    uiobj_t *u = check_obj(L, 1);
    lrt_app_t *a = u->app;
    sweep(L, a);
    lua_settop(L, 1);
    lock(L);
    uint32_t n = lv_obj_get_child_count(u->obj);
    display_unlock();
    // 指针先收进 Lua 管的缓冲（栈上锚住），再在锁外查表
    void **ptrs = lua_newuserdatauv(L, (n ? n : 1) * sizeof(void *), 0);  // 2
    lock(L);
    uint32_t m = u->obj ? lv_obj_get_child_count(u->obj) : 0;
    if (m > n) m = n;
    for (uint32_t i = 0; i < m; i++) ptrs[i] = lv_obj_get_user_data(lv_obj_get_child(u->obj, (int32_t)i));
    display_unlock();
    lua_createtable(L, (int)m, 0);
    int t = lua_gettop(L);
    push_objs(L, a);
    lua_Integer k = 1;
    for (uint32_t i = 0; i < m; i++) {
        void *p = ptrs[i];
        if (!p) continue;
        if (lua_rawgetp(L, t + 1, p) == LUA_TUSERDATA) lua_rawseti(L, t, k++);
        else lua_pop(L, 1);
    }
    lua_settop(L, t);
    return 1;
}

static void anim_x(void *o, int32_t v) { lv_obj_set_x(o, v); }
static void anim_y(void *o, int32_t v) { lv_obj_set_y(o, v); }
static void anim_w(void *o, int32_t v) { lv_obj_set_width(o, v); }
static void anim_h(void *o, int32_t v) { lv_obj_set_height(o, v); }
static void anim_opa(void *o, int32_t v) { lv_obj_set_style_opa(o, (lv_opa_t)(v < 0 ? 0 : v > 255 ? 255 : v), 0); }
static void anim_bar(void *o, int32_t v) { lv_bar_set_value(o, v, LV_ANIM_OFF); }
static void anim_arc(void *o, int32_t v) { lv_arc_set_value(o, v); }

static int m_anim(lua_State *L)
{
    uiobj_t *u = check_obj(L, 1);
    if (u->type == T_ROOT) return luaL_error(L, "ui.root() is read-only");
    static const char *const NAMES[] = {"x", "y", "w", "h", "opa", "value", NULL};
    static const char *const EASE[] = {"linear", "out", "in_out", NULL};
    static const lv_anim_path_cb_t PATH[] = {lv_anim_path_linear, lv_anim_path_ease_out, lv_anim_path_ease_in_out};
    const char *name = luaL_checkstring(L, 2);
    int g = find_name(NAMES, name);
    if (g < 0) return luaL_error(L, "obj:anim: unknown property '%s' (x y w h opa value)", name);
    if (g == 5 && u->type != T_BAR && u->type != T_ARC) return luaL_error(L, "obj:anim: 'value' needs a bar or arc");
    lua_Integer to = luaL_checkinteger(L, 3);
    lua_Integer ms = luaL_checkinteger(L, 4);
    if (to < -1000000000 || to > 1000000000) return luaL_error(L, "obj:anim: target out of range");
    if (ms < 0 || ms > 60000) return luaL_error(L, "obj:anim: ms must be 0..60000");
    const char *ease = luaL_optstring(L, 5, "out");
    int e = find_name(EASE, ease);
    if (e < 0) return luaL_error(L, "obj:anim: ease must be linear|out|in_out");

    lock(L);
    lv_obj_t *o = u->obj;
    lv_anim_exec_xcb_t exec = NULL;
    int32_t from = 0;
    switch (g) {
    case 0: exec = anim_x; from = lv_obj_get_style_x(o, 0); break;
    case 1: exec = anim_y; from = lv_obj_get_style_y(o, 0); break;
    case 2: exec = anim_w; lv_obj_update_layout(o); from = lv_obj_get_width(o); break;
    case 3: exec = anim_h; lv_obj_update_layout(o); from = lv_obj_get_height(o); break;
    case 4: exec = anim_opa; from = lv_obj_get_style_opa(o, 0); break;
    default:
        exec = u->type == T_BAR ? anim_bar : anim_arc;
        from = u->type == T_BAR ? lv_bar_get_value(o) : lv_arc_get_value(o);
        break;
    }
    lv_anim_delete(o, exec);
    if (ms == 0) {
        exec(o, (int32_t)to);
    } else {
        lv_anim_t an;
        lv_anim_init(&an);
        lv_anim_set_var(&an, o);
        lv_anim_set_exec_cb(&an, exec);
        lv_anim_set_values(&an, from, (int32_t)to);
        lv_anim_set_duration(&an, (uint32_t)ms);
        lv_anim_set_path_cb(&an, PATH[e]);
        lv_anim_start(&an);
    }
    display_unlock();
    return 0;
}

static int m_tostring(lua_State *L)
{
    uiobj_t *u = luaL_checkudata(L, 1, UI_MT);
    if (u->dead || !u->obj) lua_pushfstring(L, "ui.%s (deleted)", TYPE_NAME[u->type]);
    else lua_pushfstring(L, "ui.%s: %p", TYPE_NAME[u->type], (void *)u->obj);
    return 1;
}

void lrt_open_ui(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    luaL_newmetatable(L, UI_MT);
    static const luaL_Reg methods[] = {
        {"set", m_set},           {"get", m_get},   {"delete", m_delete},
        {"children", m_children}, {"anim", m_anim}, {NULL, NULL},
    };
    luaL_newlib(L, methods);
    lua_setfield(L, -2, "__index");
    lua_pushcfunction(L, m_tostring);
    lua_setfield(L, -2, "__tostring");
    lua_pushliteral(L, "ui");
    lua_setfield(L, -2, "__name");
    lua_pop(L, 1);

    lua_newtable(L);
    a->ui_objs_ref = luaL_ref(L, LUA_REGISTRYINDEX);
    uiobj_t *root = lua_newuserdatauv(L, sizeof(*root), 0);
    memset(root, 0, sizeof(*root));
    root->obj = ui_app_root();
    root->app = a;
    root->type = T_ROOT;
    luaL_setmetatable(L, UI_MT);
    a->ui_root_ref = luaL_ref(L, LUA_REGISTRYINDEX);

    static const luaL_Reg fns[] = {
        {"root", u_root}, {"clear", u_clear}, {"box", u_box}, {"label", u_label}, {"bar", u_bar},
        {"arc", u_arc},   {"line", u_line},   {"qr", u_qr},   {"image", u_image}, {NULL, NULL},
    };
    luaL_newlib(L, fns);
    lua_setglobal(L, "ui");
}

void lrt_ui_teardown(lrt_app_t *a)
{
    if (!a->L || a->ui_root_ref == LUA_NOREF) return;
    if (display_lock(0)) {
        lv_obj_clean(ui_app_root());
        display_unlock();
    }
}
