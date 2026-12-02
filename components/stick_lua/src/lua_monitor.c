// 绑定：monitor（监视页右边的状态，docs/lua.md 5.11）。不需要权限；应用停止时自动清掉自己设的状态。
#include <stddef.h>
#include <string.h>
#include "stick_ui.h"
#include "lua_priv.h"

static const struct {
    const char *key;
    size_t off, max;
} s_fields[] = {
    {"name", offsetof(ui_mon_status_t, name), UI_MON_NAME_MAX},
    {"mode", offsetof(ui_mon_status_t, mode), UI_MON_MODE_MAX},
    {"source", offsetof(ui_mon_status_t, source), UI_MON_SOURCE_MAX},
    {"title", offsetof(ui_mon_status_t, title), UI_MON_TITLE_MAX},
    {"line1", offsetof(ui_mon_status_t, line1), UI_MON_LINE_MAX},
    {"line2", offsetof(ui_mon_status_t, line2), UI_MON_LINE_MAX},
};
#define NFIELDS (sizeof(s_fields) / sizeof(s_fields[0]))

// monitor.set{name=, mode=, source=, state=, title=, line1=, line2=, progress=}：整体替换
static int l_set(lua_State *L)
{
    luaL_checktype(L, 1, LUA_TTABLE);
    ui_mon_status_t st = {.state = UI_MON_READY, .progress = -1};
    lua_pushnil(L);
    while (lua_next(L, 1)) {
        if (lua_type(L, -2) != LUA_TSTRING) return luaL_error(L, "monitor.set: keys must be strings");
        const char *k = lua_tostring(L, -2);
        size_t i = 0;
        while (i < NFIELDS && strcmp(k, s_fields[i].key) != 0) i++;
        if (i < NFIELDS) {
            if (lua_type(L, -1) != LUA_TSTRING && lua_type(L, -1) != LUA_TNUMBER)
                return luaL_error(L, "monitor.set: '%s' expects a string", k);
            size_t n;
            lua_pushvalue(L, -1);   // tolstring 会改栈上的数字，复制一份再转，别动 lua_next 的键
            const char *v = lua_tolstring(L, -1, &n);
            if (n > s_fields[i].max) return luaL_error(L, "monitor.set: '%s' longer than %d bytes", k, (int)s_fields[i].max);
            memcpy((char *)&st + s_fields[i].off, v, n + 1);
            lua_pop(L, 1);
        } else if (!strcmp(k, "state")) {
            if (!ui_mon_state_parse(lua_tostring(L, -1), &st.state))
                return luaL_error(L, "monitor.set: 'state' expects ready, running, done, stopped or error");
        } else if (!strcmp(k, "progress")) {
            if (!lua_isnumber(L, -1)) return luaL_error(L, "monitor.set: 'progress' expects 0..100");
            const lua_Number p = lua_tonumber(L, -1);
            if (p < 0 || p > 100) return luaL_error(L, "monitor.set: 'progress' expects 0..100");
            st.progress = (int8_t)(p + 0.5);
        } else {
            return luaL_error(L, "monitor.set: unknown field '%s'", k);
        }
        lua_pop(L, 1);
    }
    ui_monitor_set(&st, UI_MON_APP, 0);
    return 0;
}

static int l_clear(lua_State *L)
{
    (void)L;
    ui_monitor_clear(UI_MON_APP);
    return 0;
}

static int l_visible(lua_State *L)
{
    lua_pushboolean(L, ui_monitor_visible());
    return 1;
}

void lrt_open_monitor(lua_State *L)
{
    static const luaL_Reg f[] = {{"set", l_set}, {"clear", l_clear}, {"visible", l_visible}, {NULL, NULL}};
    luaL_newlib(L, f);
    lua_setglobal(L, "monitor");
}

void lrt_monitor_teardown(void) { ui_monitor_clear(UI_MON_APP); }
