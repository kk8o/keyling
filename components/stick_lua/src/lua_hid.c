// 绑定：hid（键盘、鼠标、多媒体键），映射到 stick_hid 的动作与时间线（hid.play），来源 HID_SRC_APP。
// 需要清单 perms 里有 "hid"；动作入队即返回，被拒抛 locked / not_mounted / queue_full / bad_action。
#include <string.h>
#include <stdio.h>
#include <strings.h>
#include "stick_board.h"
#include "stick_hid.h"
#include "stick_sd.h"
#include "lua_priv.h"

#define LHID_WAIT_MAX 5000   // = HID_WAIT_MAX（stick_hid 内部 hid_priv.h；docs/interfaces.md 第 8 节）

// hid_submit / hid_submit_timeline 的返回值 → Lua 错误（ESP_OK 返回 0）
static int submit_err(lua_State *L, esp_err_t err)
{
    lrt_app_t *a = lrt_app(L);
    switch (err) {
    case ESP_OK: return 0;
    case ESP_ERR_INVALID_STATE:
        return a->perm_hid ? luaL_error(L, "locked") : luaL_error(L, "locked (清单 perms 里没有 \"hid\")");
    case ESP_ERR_NOT_FINISHED: return luaL_error(L, "not_mounted");
    case ESP_ERR_NOT_SUPPORTED: return luaL_error(L, "wrong_usb_mode");   // xinput 模式没有键盘鼠标，hid 模式没有手柄
    case ESP_ERR_NO_MEM: return luaL_error(L, "queue_full");
    case ESP_ERR_INVALID_ARG: return luaL_error(L, "bad_action");
    default: return luaL_error(L, "hid: %s", esp_err_to_name(err));
    }
}

static int submit(lua_State *L, const hid_action_t *act, size_t n)
{
    return submit_err(L, hid_submit(act, n, HID_SRC_APP, NULL));
}

static uint16_t key_arg(lua_State *L, int idx)
{
    const char *name = luaL_checkstring(L, idx);
    int c = hid_key_code(name);
    if (c < 0) luaL_error(L, "bad_action: unknown key '%s'", name);
    return (uint16_t)c;
}

static uint8_t mod_one(lua_State *L, int idx)
{
    const char *name = lua_tostring(L, idx);
    int b = name ? hid_mod_bit(name) : -1;
    if (b < 0) luaL_error(L, "bad_action: unknown modifier '%s'", name ? name : "?");
    return (uint8_t)b;
}

// mods：nil、一个名字，或名字数组
static uint8_t mods_arg(lua_State *L, int idx)
{
    if (lua_isnoneornil(L, idx)) return 0;
    if (lua_type(L, idx) == LUA_TSTRING) return mod_one(L, idx);
    luaL_checktype(L, idx, LUA_TTABLE);
    uint8_t m = 0;
    lua_Integer n = (lua_Integer)lua_rawlen(L, idx);
    for (lua_Integer i = 1; i <= n; i++) {
        lua_rawgeti(L, idx, i);
        if (lua_type(L, -1) != LUA_TSTRING) luaL_error(L, "bad_action: modifier #%d is not a string", (int)i);
        m |= mod_one(L, -1);
        lua_pop(L, 1);
    }
    return m;
}

static uint16_t btn_arg(lua_State *L, int idx, bool opt)
{
    const char *name = opt ? luaL_optstring(L, idx, "left") : luaL_checkstring(L, idx);
    int b = hid_button_bit(name);
    if (b < 0) luaL_error(L, "bad_action: unknown mouse button '%s'", name);
    return (uint16_t)b;
}

static int16_t range_arg(lua_State *L, int idx, int lim, const char *what)
{
    lua_Integer v = luaL_checkinteger(L, idx);
    if (v < -lim || v > lim) luaL_error(L, "bad_action: %s out of range (±%d)", what, lim);
    return (int16_t)v;
}

static int h_tap(lua_State *L)
{
    hid_action_t a = {.type = HID_A_TAP, .code = key_arg(L, 1), .mods = mods_arg(L, 2)};
    return submit(L, &a, 1);
}

static int h_down(lua_State *L)
{
    hid_action_t a = {.type = HID_A_DOWN, .code = key_arg(L, 1), .mods = mods_arg(L, 2)};
    return submit(L, &a, 1);
}

static int h_up(lua_State *L)
{
    uint16_t code = 0;
    if (!lua_isnoneornil(L, 1)) {
        const char *k = luaL_checkstring(L, 1);
        if (strcasecmp(k, "all") != 0) code = key_arg(L, 1);
    }
    hid_action_t a = {.type = HID_A_UP, .code = code};
    return submit(L, &a, 1);
}

static int h_text(lua_State *L)
{
    size_t n;
    const char *s = luaL_checklstring(L, 1, &n);
    if (n == 0) return 0;
    if (n > 256) return luaL_error(L, "bad_action: text longer than 256");
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        if (!(c == '\n' || c == '\t' || (c >= 0x20 && c < 0x7f)))
            return luaL_error(L, "bad_action: text has a non-ASCII or control character at byte %d", (int)(i + 1));
    }
    hid_action_t a = {.type = HID_A_TEXT, .text = s};
    return submit(L, &a, 1);
}

static int h_move(lua_State *L)
{
    hid_action_t a = {.type = HID_A_MOVE, .dx = range_arg(L, 1, 2000, "dx"), .dy = range_arg(L, 2, 2000, "dy")};
    return submit(L, &a, 1);
}

static int h_click(lua_State *L)
{
    hid_action_t a = {.type = HID_A_CLICK, .code = btn_arg(L, 1, true)};
    return submit(L, &a, 1);
}

static int h_press(lua_State *L)
{
    hid_action_t a = {.type = HID_A_BTN_DOWN, .code = btn_arg(L, 1, false)};
    return submit(L, &a, 1);
}

static int h_release(lua_State *L)
{
    hid_action_t a = {.type = HID_A_BTN_UP, .code = btn_arg(L, 1, false)};
    return submit(L, &a, 1);
}

static int h_wheel(lua_State *L)
{
    hid_action_t a = {.type = HID_A_WHEEL, .dy = range_arg(L, 1, 127, "wheel")};
    return submit(L, &a, 1);
}

static int h_media(lua_State *L)
{
    const char *name = luaL_checkstring(L, 1);
    int c = hid_media_code(name);
    if (c < 0) return luaL_error(L, "bad_action: unknown media key '%s'", name);
    hid_action_t a = {.type = HID_A_MEDIA, .code = (uint16_t)c};
    return submit(L, &a, 1);
}

static int h_wait(lua_State *L)
{
    lua_Integer ms = luaL_checkinteger(L, 1);
    if (ms < 0 || ms > LHID_WAIT_MAX) return luaL_error(L, "bad_action: wait out of range (0–%d)", LHID_WAIT_MAX);
    hid_action_t a = {.type = HID_A_WAIT, .ms = (uint16_t)ms};
    return submit(L, &a, 1);
}

// 时间线：s 是 n 条 HID_TL_REC_SIZE 字节的记录（string.pack("<I2BBbb", dt, op, a, b, c)），整批入队，返回条数
static int h_play(lua_State *L)
{
    size_t len;
    const char *s = luaL_checklstring(L, 1, &len);
    if (len % HID_TL_REC_SIZE != 0)
        return luaL_error(L, "bad_action: timeline length %d is not a multiple of %d", (int)len, HID_TL_REC_SIZE);
    size_t n = len / HID_TL_REC_SIZE;
    if (n == 0 || n > (size_t)HID_TL_MAX)
        return luaL_error(L, "bad_action: timeline must have 1–%d records, got %d", HID_TL_MAX, (int)n);
    const uint8_t *rec = (const uint8_t *)s;
    size_t bad = n;
    esp_err_t err = hid_submit_timeline(rec, n, HID_SRC_APP, NULL, &bad);
    if (err == ESP_ERR_INVALID_ARG && bad < n) {
        const char *why = hid_timeline_scan(rec, n, &bad);
        return luaL_error(L, "bad_action: record %d: %s", (int)(bad + 1), why ? why : "invalid");
    }
    if (err != ESP_OK) return submit_err(L, err);
    lua_pushinteger(L, (lua_Integer)n);
    return 1;
}

// 卡上的时间线文件（应用卡目录里），应用来源；校验在后台，结果看 hid.play_status()
static int h_play_file(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    const char *name = luaL_checkstring(L, 1);
    const char *tag = luaL_optstring(L, 2, NULL);
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    if (!lrt_sd_path(a, name, false, full, sizeof(full))) return luaL_error(L, "bad_path: '%s'", name);
    if (!a->perm_hid) return luaL_error(L, "locked (清单 perms 里没有 \"hid\")");
    sd_err_t e;
    if (!sd_play_start(full + strlen(BOARD_SD_ROOT), true, tag, 0, NULL, NULL, &e))
        return luaL_error(L, "%s: %s", e.code, e.message);
    lua_pushboolean(L, 1);
    return 1;
}

static int h_play_status(lua_State *L)
{
    sd_play_info_t p;
    sd_play_get(&p);
    char prefix[48];
    snprintf(prefix, sizeof(prefix), "/stick/data/%s/", lrt_app(L)->id);
    const bool mine = p.app && strncmp(p.path, prefix, strlen(prefix)) == 0;
    lua_createtable(L, 0, 9);
    lua_pushstring(L, p.state);
    lua_setfield(L, -2, "state");
    if (p.path[0]) {   // 自己的文件给相对名，别的来源给卡上路径
        lua_pushstring(L, mine ? p.path + strlen(prefix) : p.path);
        lua_setfield(L, -2, "path");
        lua_pushstring(L, p.app ? "app" : "net");
        lua_setfield(L, -2, "src");
    }
    lua_pushinteger(L, p.records);
    lua_setfield(L, -2, "records");
    lua_pushinteger(L, p.sent);
    lua_setfield(L, -2, "sent");
    lua_pushinteger(L, p.done);
    lua_setfield(L, -2, "done");
    lua_pushinteger(L, p.duration_ms);
    lua_setfield(L, -2, "duration_ms");
    lua_pushinteger(L, p.elapsed_ms);
    lua_setfield(L, -2, "elapsed_ms");
    if (p.why) {
        lua_pushstring(L, p.why);
        lua_setfield(L, -2, "why");
    }
    if (p.message[0]) {
        lua_pushstring(L, p.message);
        lua_setfield(L, -2, "message");
    }
    return 1;
}

static int h_play_stop(lua_State *L)
{
    (void)L;
    sd_play_stop(true);
    return 0;
}

static int h_busy(lua_State *L)
{
    lua_pushboolean(L, lrt_app(L)->perm_hid && hid_busy());
    return 1;
}

// 应用来源是不是被急停暂停着（等人按 BOOT 恢复，或重启应用）：暂停时 hid.* 抛 locked、hid.ready() 为 false
static int h_paused(lua_State *L)
{
    lua_pushboolean(L, lrt_app(L)->perm_hid && hid_app_paused());
    return 1;
}

// 这次开机的 USB 模式："hid"（键盘鼠标）/ "xinput"（手柄）/ "serial"。不要 hid 权限：只是读（12-09，宏播放器按它只轮换同模式的宏）
static int h_usb(lua_State *L)
{
    lua_pushstring(L, hid_usb_mode_name(hid_usb_mode_now()));
    return 1;
}

// 清掉本应用排着还没执行的 HID 项，把它正在变化的手柄片段停在当前值；不松开、不上锁、不算急停。返回清掉几项。
// 宏播放器停下手柄宏时用：记录是提前入队的，不清的话停下之后还会接着做（docs/pad-actions.md 第 8.4 节）
static int h_clear(lua_State *L)
{
    lua_pushinteger(L, lrt_app(L)->perm_hid ? (lua_Integer)hid_clear(HID_SRC_APP) : 0);
    return 1;
}

static int h_ready(lua_State *L)
{
    bool ok = false;
    if (lrt_app(L)->perm_hid && hid_mounted()) {
        cJSON *o = cJSON_CreateObject();
        if (o) {
            hid_state_json(o);
            ok = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(o, "app_allowed"));
            cJSON_Delete(o);
        }
    }
    lua_pushboolean(L, ok);
    return 1;
}

void lrt_open_hid(lua_State *L)
{
    static const luaL_Reg fns[] = {
        {"tap", h_tap},     {"down", h_down},   {"up", h_up},       {"text", h_text},
        {"move", h_move},   {"click", h_click}, {"press", h_press}, {"release", h_release},
        {"wheel", h_wheel}, {"media", h_media}, {"ready", h_ready}, {"wait", h_wait},
        {"play", h_play},   {"busy", h_busy},   {"play_file", h_play_file},
        {"play_status", h_play_status},         {"play_stop", h_play_stop},           {"paused", h_paused},
        {"usb", h_usb},     {"clear", h_clear},
        {NULL, NULL},
    };
    luaL_newlib(L, fns);
    lua_setglobal(L, "hid");
}
