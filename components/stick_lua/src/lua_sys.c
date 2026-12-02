// 绑定：sys log print timer button app kv fs require。
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "stick_board.h"
#include "stick_net.h"
#include "stick_ota.h"
#include "stick_ui.h"
#include "lua_priv.h"

#define TIME_VALID   1704067200   // 2024-01-01：早于这个就算没校时
#define LOG_MAX      1024
#define TIMER_MT     "stick.timer"
#define DIRBOX_MT    "stick.dirbox"
#define LOADED_KEY   "stick.loaded"

// ---------- sys ----------
static bool time_synced(time_t *t)
{
    time_t now = time(NULL);
    if (t) *t = now;
    return now >= TIME_VALID;
}

static int s_id(lua_State *L) { lua_pushstring(L, net_device_id()); return 1; }
static int s_version(lua_State *L) { lua_pushstring(L, ota_version()); return 1; }
static int s_build(lua_State *L) { lua_pushstring(L, ota_build_id()); return 1; }
static int s_uptime(lua_State *L) { lua_pushinteger(L, (lua_Integer)(esp_timer_get_time() / 1000)); return 1; }
// 系统界面语言 "zh" / "en"（stick lang 切换后立即变）：应用的界面文字照它选中文或英文
static int s_lang(lua_State *L) { lua_pushstring(L, ui_lang_code()); return 1; }

static int s_time(lua_State *L)
{
    time_t t;
    if (!time_synced(&t)) lua_pushnil(L);
    else lua_pushinteger(L, (lua_Integer)t);
    return 1;
}

static int s_date(lua_State *L)
{
    const char *fmt = luaL_optstring(L, 1, "%Y-%m-%d %H:%M:%S");
    time_t t;
    if (lua_isnoneornil(L, 2)) {
        if (!time_synced(&t)) {
            lua_pushnil(L);
            return 1;
        }
    } else {
        t = (time_t)luaL_checkinteger(L, 2);
    }
    struct tm tm;
    localtime_r(&t, &tm);
    char buf[128];
    size_t n = strftime(buf, sizeof(buf), fmt, &tm);
    if (n == 0 && fmt[0]) return luaL_error(L, "sys.date: result too long or bad format");
    lua_pushlstring(L, buf, n);
    return 1;
}

static int s_heap(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    lua_createtable(L, 0, 4);
    lua_pushinteger(L, (lua_Integer)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    lua_setfield(L, -2, "internal");
    lua_pushinteger(L, (lua_Integer)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    lua_setfield(L, -2, "psram");
    lua_pushinteger(L, (lua_Integer)a->mem);
    lua_setfield(L, -2, "app");
    lua_pushinteger(L, (lua_Integer)a->mem_max);
    lua_setfield(L, -2, "app_max");
    return 1;
}

// ---------- log ----------
static int do_log(lua_State *L, char level)
{
    int n = lua_gettop(L);
    luaL_Buffer b;
    luaL_buffinit(L, &b);
    for (int i = 1; i <= n; i++) {
        if (i > 1) luaL_addchar(&b, ' ');
        luaL_tolstring(L, i, NULL);
        luaL_addvalue(&b);
    }
    luaL_pushresult(&b);
    size_t len;
    const char *s = lua_tolstring(L, -1, &len);
    if (len > LOG_MAX) {
        lua_pushlstring(L, s, LOG_MAX);
        lua_pushliteral(L, "…");
        lua_concat(L, 2);
        s = lua_tostring(L, -1);
    }
    lrt_log(lrt_app(L), level, s);
    return 0;
}

static int l_i(lua_State *L) { return do_log(L, 'I'); }
static int l_w(lua_State *L) { return do_log(L, 'W'); }
static int l_e(lua_State *L) { return do_log(L, 'E'); }

void lrt_open_sys(lua_State *L)
{
    static const luaL_Reg sys[] = {
        {"id", s_id},     {"version", s_version}, {"build", s_build}, {"uptime_ms", s_uptime},
        {"time", s_time}, {"date", s_date},       {"heap", s_heap},   {"lang", s_lang},
        {NULL, NULL},
    };
    luaL_newlib(L, sys);
    lua_setglobal(L, "sys");
    static const luaL_Reg log[] = {{"i", l_i}, {"w", l_w}, {"e", l_e}, {NULL, NULL}};
    luaL_newlib(L, log);
    lua_setglobal(L, "log");
    lua_pushcfunction(L, l_i);
    lua_setglobal(L, "print");
}

// ---------- timer ----------
typedef struct {
    uint32_t id;
} timer_ud_t;

static lrt_timer_t *timer_find(lrt_app_t *a, uint32_t id)
{
    for (int i = 0; i < LRT_MAX_TIMERS; i++)
        if (a->timers[i].used && a->timers[i].id == id) return &a->timers[i];
    return NULL;
}

static void timer_free(lrt_app_t *a, lrt_timer_t *t)
{
    if (t->ref != LUA_NOREF) luaL_unref(a->L, LUA_REGISTRYINDEX, t->ref);
    t->ref = LUA_NOREF;
    t->used = false;
}

void lrt_timers_cancel(lrt_app_t *a)
{
    if (!a->L) return;
    for (int i = 0; i < LRT_MAX_TIMERS; i++)
        if (a->timers[i].used) timer_free(a, &a->timers[i]);
}

int64_t lrt_timers_next_us(lrt_app_t *a, int64_t now)
{
    int64_t best = -1;
    for (int i = 0; i < LRT_MAX_TIMERS; i++) {
        const lrt_timer_t *t = &a->timers[i];
        if (!t->used) continue;
        int64_t d = t->due_us - now;
        if (d < 0) d = 0;
        if (best < 0 || d < best) best = d;
    }
    return best;
}

static int t_new(lua_State *L, bool every)
{
    lrt_app_t *a = lrt_app(L);
    lua_Integer ms = luaL_checkinteger(L, 1);
    luaL_checktype(L, 2, LUA_TFUNCTION);
    if (every && ms < 10) return luaL_error(L, "timer.every: ms must be >= 10");
    if (ms < 0 || ms > 0x7fffffff) return luaL_error(L, "timer: ms out of range");
    lrt_timer_t *slot = NULL;
    for (int i = 0; i < LRT_MAX_TIMERS && !slot; i++)
        if (!a->timers[i].used) slot = &a->timers[i];
    if (!slot) return luaL_error(L, "too many timers (max %d)", LRT_MAX_TIMERS);
    timer_ud_t *u = lua_newuserdatauv(L, sizeof(*u), 0);
    u->id = 0;
    luaL_setmetatable(L, TIMER_MT);
    lua_pushvalue(L, 2);
    int ref = luaL_ref(L, LUA_REGISTRYINDEX);
    slot->used = true;
    slot->id = ++a->timer_seq;
    slot->due_us = esp_timer_get_time() + (int64_t)ms * 1000;
    slot->period_ms = every ? (uint32_t)ms : 0;
    slot->ref = ref;
    u->id = slot->id;
    return 1;
}

static int t_after(lua_State *L) { return t_new(L, false); }
static int t_every(lua_State *L) { return t_new(L, true); }

static int t_cancel(lua_State *L)
{
    timer_ud_t *u = luaL_checkudata(L, 1, TIMER_MT);
    lrt_app_t *a = lrt_app(L);
    lrt_timer_t *t = timer_find(a, u->id);
    if (t) timer_free(a, t);
    lua_pushboolean(L, t != NULL);
    return 1;
}

static int t_tostring(lua_State *L)
{
    timer_ud_t *u = luaL_checkudata(L, 1, TIMER_MT);
    lua_pushfstring(L, "timer %d%s", (int)u->id, timer_find(lrt_app(L), u->id) ? "" : " (done)");
    return 1;
}

// ---------- button / app ----------
static int set_ref(lua_State *L, int *ref, const char *what)
{
    if (!lua_isnoneornil(L, 1) && !lua_isfunction(L, 1)) return luaL_error(L, "%s: expects a function or nil", what);
    if (*ref != LUA_NOREF) luaL_unref(L, LUA_REGISTRYINDEX, *ref);
    *ref = LUA_NOREF;
    if (lua_isfunction(L, 1)) {
        lua_pushvalue(L, 1);
        *ref = luaL_ref(L, LUA_REGISTRYINDEX);
    }
    return 0;
}

static int b_on(lua_State *L) { return set_ref(L, &lrt_app(L)->ref_button, "button.on"); }
static int a_on_message(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    set_ref(L, &a->ref_msg, "app.on_message");
    lrt_msg_handler_note(a);
    return 0;
}
static int a_on_stop(lua_State *L) { return set_ref(L, &lrt_app(L)->ref_stop, "app.on_stop"); }
static int a_id(lua_State *L) { lua_pushstring(L, lrt_app(L)->id); return 1; }

static int a_data_dir(lua_State *L)
{
    lua_pushfstring(L, "%s/data/%s", BOARD_FS_ROOT, lrt_app(L)->id);
    return 1;
}

static int a_emit(lua_State *L)
{
    luaL_checkany(L, 1);
    char err[96];
    cJSON *j = lrt_to_json(L, 1, false, err, sizeof(err));
    if (!j) return luaL_error(L, "app.emit: %s", err);
    char *s = cJSON_PrintUnformatted(j);
    cJSON_Delete(j);
    if (!s) return luaL_error(L, "not enough memory");
    size_t n = strlen(s);
    if (n > LRT_EMIT_MAX) {
        cJSON_free(s);
        return luaL_error(L, "app.emit: event too large (%d > %d bytes)", (int)n, LRT_EMIT_MAX);
    }
    lrt_emit(lrt_app(L), s);
    return 0;
}

// ---------- 文件小工具 ----------
static void data_dir(lrt_app_t *a, char *buf, size_t len)
{
    snprintf(buf, len, "%s/data/%s", BOARD_FS_ROOT, a->id);
}

static bool ensure_data_dir(lrt_app_t *a)
{
    char p[64];
    snprintf(p, sizeof(p), "%s/data", BOARD_FS_ROOT);
    if (mkdir(p, 0775) != 0 && errno != EEXIST) return false;
    data_dir(a, p, sizeof(p));
    if (mkdir(p, 0775) != 0 && errno != EEXIST) return false;
    return true;
}

static const char *check_name(lua_State *L, int idx)
{
    const char *name = luaL_checkstring(L, idx);
    if (!lrt_name_ok(name)) luaL_error(L, "bad file name '%s' (1-64 bytes, no / \\, not starting with .)", name);
    return name;
}

// 写临时文件再改名
static bool write_atomic(lrt_app_t *a, const char *name, const char *data, size_t len)
{
    if (!ensure_data_dir(a)) return false;
    char dir[64], tmp[160], path[160];
    data_dir(a, dir, sizeof(dir));
    snprintf(tmp, sizeof(tmp), "%s/.tmp-%s", dir, name);
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    FILE *f = fopen(tmp, "wb");
    if (!f) return false;
    bool ok = fwrite(data, 1, len, f) == len;
    ok = (fclose(f) == 0) && ok;
    if (!ok) {
        unlink(tmp);
        return false;
    }
    if (rename(tmp, path) != 0) {
        unlink(path);
        if (rename(tmp, path) != 0) {
            unlink(tmp);
            return false;
        }
    }
    return true;
}

// ---------- kv ----------
static cJSON *kv_load(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    if (a->kv) return a->kv;
    char path[96];
    data_dir(a, path, sizeof(path));
    strlcat(path, "/kv.json", sizeof(path));
    char *buf;
    size_t len;
    if (lrt_read_file(path, LRT_FILE_MAX, &buf, &len) == 0) {
        a->kv = cJSON_ParseWithLength(buf, len);
        free(buf);
        if (a->kv && !cJSON_IsObject(a->kv)) {
            cJSON_Delete(a->kv);
            a->kv = NULL;
        }
        if (!a->kv) lrt_log(a, 'W', "kv.json 损坏，按空表处理");
    }
    if (!a->kv) a->kv = cJSON_CreateObject();
    if (!a->kv) luaL_error(L, "not enough memory");
    return a->kv;
}

static const char *kv_key(lua_State *L)
{
    size_t n;
    const char *k = luaL_checklstring(L, 1, &n);
    if (n == 0 || n > 64) luaL_error(L, "kv: key must be 1-64 bytes");
    return k;
}

static int kv_get(lua_State *L)
{
    const char *k = kv_key(L);
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(kv_load(L), k);
    if (!v) lua_pushnil(L);
    else lrt_push_json(L, v);
    return 1;
}

static int kv_put(lua_State *L, const char *k, bool del)
{
    lrt_app_t *a = lrt_app(L);
    cJSON *kv = kv_load(L);
    cJSON *nv = NULL;
    if (!del) {
        char err[96];
        nv = lrt_to_json(L, 2, false, err, sizeof(err));
        if (!nv) return luaL_error(L, "kv.set: %s", err);
    }
    cJSON *old = cJSON_DetachItemFromObjectCaseSensitive(kv, k);
    if (del && !old) return 0;
    if (nv) cJSON_AddItemToObject(kv, k, nv);
    char *s = cJSON_PrintUnformatted(kv);
    size_t n = s ? strlen(s) : 0;
    const char *why = !s ? "not enough memory" : n > LRT_FILE_MAX ? "kv full (kv.json > 64 KB)" : NULL;
    if (!why && !write_atomic(a, "kv.json", s, n)) why = "kv write failed";
    cJSON_free(s);
    if (why) {  // 恢复原值
        if (nv) cJSON_DeleteItemFromObjectCaseSensitive(kv, k);
        if (old) cJSON_AddItemToObject(kv, k, old);
        return luaL_error(L, "%s", why);
    }
    cJSON_Delete(old);
    return 0;
}

static int kv_set(lua_State *L)
{
    const char *k = kv_key(L);
    luaL_checkany(L, 2);
    return kv_put(L, k, lua_isnil(L, 2));
}

static int kv_del(lua_State *L) { return kv_put(L, kv_key(L), true); }

// ---------- fs ----------
static void fs_path(lua_State *L, const char *name, char *buf, size_t len)
{
    data_dir(lrt_app(L), buf, len);
    strlcat(buf, "/", len);
    strlcat(buf, name, len);
}

static int fs_read(lua_State *L)
{
    char path[160];
    const char *name = check_name(L, 1);
    fs_path(L, name, path, sizeof(path));
    struct stat st;
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode)) {
        lua_pushnil(L);
        lua_pushliteral(L, "not_found");
        return 2;
    }
    if (st.st_size > LRT_FILE_MAX) return luaL_error(L, "fs.read: file too large (> 64 KB)");
    luaL_Buffer b;
    char *p = luaL_buffinitsize(L, &b, (size_t)st.st_size);  // 先在 Lua 里分好，打开文件之后不再抛错
    FILE *f = fopen(path, "rb");
    size_t n = f ? fread(p, 1, (size_t)st.st_size, f) : 0;
    if (f) fclose(f);
    if (!f || n != (size_t)st.st_size) return luaL_error(L, "fs.read: read failed");
    luaL_pushresultsize(&b, n);
    return 1;
}

static int fs_write(lua_State *L)
{
    const char *name = check_name(L, 1);
    size_t n;
    const char *s = luaL_checklstring(L, 2, &n);
    if (n > LRT_FILE_MAX) return luaL_error(L, "fs.write: data too large (> 64 KB)");
    if (!write_atomic(lrt_app(L), name, s, n)) return luaL_error(L, "fs.write: write failed");
    lua_pushboolean(L, 1);
    return 1;
}

static int fs_remove(lua_State *L)
{
    char path[160];
    fs_path(L, check_name(L, 1), path, sizeof(path));
    lua_pushboolean(L, unlink(path) == 0);
    return 1;
}

static int dirbox_gc(lua_State *L)
{
    DIR **d = lua_touserdata(L, 1);
    if (*d) closedir(*d);
    *d = NULL;
    return 0;
}

static int fs_list(lua_State *L)
{
    char dir[64];
    data_dir(lrt_app(L), dir, sizeof(dir));
    lua_newtable(L);
    DIR **box = lua_newuserdatauv(L, sizeof(DIR *), 0);  // 抛错时由 __gc 关目录
    *box = NULL;
    luaL_setmetatable(L, DIRBOX_MT);
    *box = opendir(dir);
    if (!*box) {
        lua_pop(L, 1);
        return 1;
    }
    lua_Integer i = 1;
    struct dirent *e;
    while ((e = readdir(*box)) != NULL) {
        if (e->d_name[0] == '.' || e->d_type == DT_DIR) continue;
        lua_pushstring(L, e->d_name);
        lua_rawseti(L, -3, i++);
    }
    closedir(*box);
    *box = NULL;
    lua_pop(L, 1);
    return 1;
}

// ---------- require ----------
static bool mod_name_ok(const char *s)
{
    size_t n = strlen(s);
    if (n == 0 || n > 32) return false;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-'))
            return false;
    }
    return true;
}

static int l_require(lua_State *L)
{
    const char *name = luaL_checkstring(L, 1);
    if (!mod_name_ok(name)) return luaL_error(L, "require: bad module name '%s'", name);
    lua_settop(L, 1);
    lua_getfield(L, LUA_REGISTRYINDEX, LOADED_KEY);  // 2
    lua_getfield(L, 2, name);
    if (lua_toboolean(L, -1)) return 1;
    if (lua_type(L, -1) == LUA_TBOOLEAN) return luaL_error(L, "require: loop while loading '%s'", name);
    lua_pop(L, 1);

    char path[128], chunk[48];
    snprintf(path, sizeof(path), "%s/apps/%s/%s.lua", BOARD_FS_ROOT, lrt_app(L)->id, name);
    snprintf(chunk, sizeof(chunk), "@%s.lua", name);
    if (lrt_load_script(L, path, chunk) != LUA_OK) return luaL_error(L, "require '%s': %s", name, lua_tostring(L, -1));
    lua_pushboolean(L, 0);  // 加载中
    lua_setfield(L, 2, name);
    lua_pushvalue(L, 1);
    int st = lua_pcall(L, 1, 1, 0);
    if (st != LUA_OK) {
        lua_pushnil(L);
        lua_setfield(L, 2, name);
        return lua_error(L);
    }
    if (lua_isnil(L, -1)) {
        lua_pop(L, 1);
        lua_pushboolean(L, 1);
    }
    lua_pushvalue(L, -1);
    lua_setfield(L, 2, name);
    return 1;
}

void lrt_open_app(lua_State *L)
{
    luaL_newmetatable(L, TIMER_MT);
    static const luaL_Reg tm[] = {{"cancel", t_cancel}, {NULL, NULL}};
    luaL_newlib(L, tm);
    lua_setfield(L, -2, "__index");
    lua_pushcfunction(L, t_tostring);
    lua_setfield(L, -2, "__tostring");
    lua_pop(L, 1);
    luaL_newmetatable(L, DIRBOX_MT);
    lua_pushcfunction(L, dirbox_gc);
    lua_setfield(L, -2, "__gc");
    lua_pop(L, 1);
    lua_newtable(L);
    lua_setfield(L, LUA_REGISTRYINDEX, LOADED_KEY);

    static const luaL_Reg timer[] = {{"after", t_after}, {"every", t_every}, {NULL, NULL}};
    luaL_newlib(L, timer);
    lua_setglobal(L, "timer");
    static const luaL_Reg button[] = {{"on", b_on}, {NULL, NULL}};
    luaL_newlib(L, button);
    lua_setglobal(L, "button");
    static const luaL_Reg app[] = {
        {"id", a_id},     {"on_message", a_on_message}, {"on_stop", a_on_stop},
        {"emit", a_emit}, {"data_dir", a_data_dir},     {NULL, NULL},
    };
    luaL_newlib(L, app);
    lua_setglobal(L, "app");
    static const luaL_Reg kv[] = {{"get", kv_get}, {"set", kv_set}, {"del", kv_del}, {NULL, NULL}};
    luaL_newlib(L, kv);
    lua_setglobal(L, "kv");
    static const luaL_Reg fs[] = {
        {"read", fs_read}, {"write", fs_write}, {"list", fs_list}, {"remove", fs_remove}, {NULL, NULL},
    };
    luaL_newlib(L, fs);
    lua_setglobal(L, "fs");
    lua_pushcfunction(L, l_require);
    lua_setglobal(L, "require");
}
