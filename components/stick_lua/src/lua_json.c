// Lua 值 ⇄ JSON（cJSON），以及 json 模块。
// 表：键是 1..n 连续整数 → 数组，否则 → 对象（整数键转成十进制字符串）；空表 → {}。
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "lua_priv.h"

#define JSON_DEPTH 32
#define NULL_KEY "stick.json.null"
#define OBJ_KEY  "stick.json.object"   // 解析出的空对象挂的元表（json.object），空数组没有：两者在 Lua 里都是空表   // json.null 是 NULL 轻量 userdata

static void seterr(char *err, size_t len, const char *msg)
{
    if (err && len && !err[0]) strlcpy(err, msg, len);
}

// 是数组时返回元素个数（≥ 1），否则 0
static size_t array_len(lua_State *L, int idx)
{
    size_t count = 0;
    lua_Integer max = 0;
    lua_pushnil(L);
    while (lua_next(L, idx)) {
        lua_pop(L, 1);
        if (!lua_isinteger(L, -1)) {
            lua_pop(L, 1);
            return 0;
        }
        lua_Integer k = lua_tointeger(L, -1);
        if (k < 1) {
            lua_pop(L, 1);
            return 0;
        }
        if (k > max) max = k;
        count++;
    }
    return (lua_Integer)count == max ? count : 0;
}

static cJSON *describe(lua_State *L, int idx)
{
    char buf[48];
    snprintf(buf, sizeof(buf), "%s: %p", luaL_typename(L, idx), lua_topointer(L, idx));
    return cJSON_CreateString(buf);
}

static cJSON *to_json(lua_State *L, int idx, bool desc, int depth, char *err, size_t errlen)
{
    switch (lua_type(L, idx)) {
    case LUA_TNIL: return cJSON_CreateNull();
    case LUA_TBOOLEAN: return cJSON_CreateBool(lua_toboolean(L, idx));
    case LUA_TNUMBER:
        if (lua_isinteger(L, idx)) return cJSON_CreateNumber((double)lua_tointeger(L, idx));
        else {
            double d = lua_tonumber(L, idx);
            if (!isfinite(d)) return cJSON_CreateNull();
            return cJSON_CreateNumber(d);
        }
    case LUA_TSTRING: {
        size_t n;
        const char *s = lua_tolstring(L, idx, &n);
        if (strlen(s) != n) {  // 带 \0 的字符串 JSON 表示不了
            if (desc) return cJSON_CreateString("(binary string)");
            seterr(err, errlen, "cannot encode string containing \\0");
            return NULL;
        }
        return cJSON_CreateString(s);
    }
    case LUA_TLIGHTUSERDATA:
        if (lua_touserdata(L, idx) == NULL) return cJSON_CreateNull();  // json.null
        break;
    case LUA_TTABLE: {
        if (depth >= JSON_DEPTH) {
            if (desc) return cJSON_CreateString("(nested too deep)");
            seterr(err, errlen, "nesting too deep (cycle?)");
            return NULL;
        }
        if (!lua_checkstack(L, 4)) {
            seterr(err, errlen, "stack overflow");
            return NULL;
        }
        idx = lua_absindex(L, idx);
        size_t n = array_len(L, idx);
        if (n) {
            cJSON *arr = cJSON_CreateArray();
            if (!arr) return NULL;
            for (size_t i = 1; i <= n; i++) {
                lua_rawgeti(L, idx, (lua_Integer)i);
                cJSON *v = to_json(L, -1, desc, depth + 1, err, errlen);
                lua_pop(L, 1);
                if (!v) {
                    cJSON_Delete(arr);
                    return NULL;
                }
                cJSON_AddItemToArray(arr, v);
            }
            return arr;
        }
        cJSON *obj = cJSON_CreateObject();
        if (!obj) return NULL;
        lua_pushnil(L);
        while (lua_next(L, idx)) {
            char kbuf[48];
            const char *key = NULL;
            int kt = lua_type(L, -2);
            if (kt == LUA_TSTRING) key = lua_tostring(L, -2);
            else if (kt == LUA_TNUMBER) {
                if (lua_isinteger(L, -2)) snprintf(kbuf, sizeof(kbuf), "%lld", (long long)lua_tointeger(L, -2));
                else snprintf(kbuf, sizeof(kbuf), "%.14g", lua_tonumber(L, -2));
                key = kbuf;
            } else if (desc) {
                snprintf(kbuf, sizeof(kbuf), "%s: %p", luaL_typename(L, -2), lua_topointer(L, -2));
                key = kbuf;
            } else {
                seterr(err, errlen, "table key must be a string or number");
                lua_pop(L, 2);
                cJSON_Delete(obj);
                return NULL;
            }
            cJSON *v = to_json(L, -1, desc, depth + 1, err, errlen);
            lua_pop(L, 1);
            if (!v) {
                lua_pop(L, 1);
                cJSON_Delete(obj);
                return NULL;
            }
            cJSON_AddItemToObject(obj, key, v);
        }
        return obj;
    }
    default: break;
    }
    if (desc) return describe(L, idx);
    char m[64];
    snprintf(m, sizeof(m), "cannot encode %s", luaL_typename(L, idx));
    seterr(err, errlen, m);
    return NULL;
}

cJSON *lrt_to_json(lua_State *L, int idx, bool describe_mode, char *err, size_t errlen)
{
    if (err && errlen) err[0] = 0;
    cJSON *j = to_json(L, lua_absindex(L, idx), describe_mode, 0, err, errlen);
    if (!j) seterr(err, errlen, "not enough memory");
    return j;
}

static void push_json(lua_State *L, const cJSON *j, int depth)
{
    luaL_checkstack(L, 3, "json nesting");
    if (depth > JSON_DEPTH) luaL_error(L, "json nesting too deep");
    if (cJSON_IsNull(j) || !j) lua_pushlightuserdata(L, NULL);
    else if (cJSON_IsFalse(j)) lua_pushboolean(L, 0);
    else if (cJSON_IsTrue(j)) lua_pushboolean(L, 1);
    else if (cJSON_IsNumber(j)) {
        double d = j->valuedouble;
        if (d == floor(d) && fabs(d) < 9007199254740992.0) lua_pushinteger(L, (lua_Integer)d);
        else lua_pushnumber(L, d);
    } else if (cJSON_IsString(j)) lua_pushstring(L, j->valuestring);
    else if (cJSON_IsArray(j)) {
        lua_createtable(L, cJSON_GetArraySize(j), 0);
        lua_Integer i = 1;
        const cJSON *c;
        cJSON_ArrayForEach(c, j) {
            push_json(L, c, depth + 1);
            lua_rawseti(L, -2, i++);
        }
    } else if (cJSON_IsObject(j)) {
        const int n = cJSON_GetArraySize(j);
        lua_createtable(L, 0, n);
        if (n == 0) {   // 空对象：挂 json.object 元表（没开 json 模块的状态里取到 nil，就不挂）
            if (lua_getfield(L, LUA_REGISTRYINDEX, OBJ_KEY) == LUA_TTABLE) lua_setmetatable(L, -2);
            else lua_pop(L, 1);
        }
        const cJSON *c;
        cJSON_ArrayForEach(c, j) {
            lua_pushstring(L, c->string ? c->string : "");
            push_json(L, c, depth + 1);
            lua_rawset(L, -3);
        }
    } else if (cJSON_IsRaw(j)) {
        lua_pushstring(L, j->valuestring);
    } else {
        lua_pushnil(L);
    }
}

void lrt_push_json(lua_State *L, const cJSON *j) { push_json(L, j, 0); }

// ---------- json 模块 ----------
// 解析结果挂在一个带 __gc 的盒子上：转成 Lua 值时抛内存错误也不会漏
static int box_gc(lua_State *L)
{
    cJSON **p = lua_touserdata(L, 1);
    cJSON_Delete(*p);
    *p = NULL;
    return 0;
}

static int sbox_gc(lua_State *L)
{
    char **p = lua_touserdata(L, 1);
    cJSON_free(*p);
    *p = NULL;
    return 0;
}

static int j_encode(lua_State *L)
{
    luaL_checkany(L, 1);
    lua_settop(L, 1);
    // 输出文本先挂到盒子上，防止 pushstring 抛错时漏掉
    char **box = lua_newuserdatauv(L, sizeof(char *), 0);
    *box = NULL;
    luaL_setmetatable(L, "stick.json.sbox");
    char err[96];
    cJSON *j = lrt_to_json(L, 1, false, err, sizeof(err));
    if (!j) return luaL_error(L, "json.encode: %s", err);
    *box = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    if (!*box) return luaL_error(L, "not enough memory");
    lua_pushstring(L, *box);
    cJSON_free(*box);
    *box = NULL;
    return 1;
}

static int j_decode(lua_State *L)
{
    size_t n;
    const char *s = luaL_checklstring(L, 1, &n);
    cJSON **box = lua_newuserdatauv(L, sizeof(cJSON *), 0);
    *box = NULL;
    luaL_setmetatable(L, "stick.json.box");
    *box = cJSON_ParseWithLength(s, n);
    if (!*box) {
        const char *at = cJSON_GetErrorPtr();
        long pos = at && at >= s && at <= s + n ? (long)(at - s) : -1;
        return luaL_error(L, "json.decode: bad json at byte %d", (int)pos);
    }
    lrt_push_json(L, *box);
    cJSON_Delete(*box);
    *box = NULL;
    return 1;
}

void lrt_open_json(lua_State *L)
{
    luaL_newmetatable(L, "stick.json.box");
    lua_pushcfunction(L, box_gc);
    lua_setfield(L, -2, "__gc");
    lua_pop(L, 1);
    luaL_newmetatable(L, "stick.json.sbox");
    lua_pushcfunction(L, sbox_gc);
    lua_setfield(L, -2, "__gc");
    lua_pop(L, 1);

    static const luaL_Reg fns[] = {{"encode", j_encode}, {"decode", j_decode}, {NULL, NULL}};
    luaL_newlib(L, fns);
    lua_pushlightuserdata(L, NULL);
    lua_setfield(L, -2, "null");
    lua_newtable(L);                                  // json.object：空对象的元表（只作标记）
    lua_pushvalue(L, -1);
    lua_setfield(L, LUA_REGISTRYINDEX, OBJ_KEY);
    lua_setfield(L, -2, "object");
    lua_setglobal(L, "json");
}
