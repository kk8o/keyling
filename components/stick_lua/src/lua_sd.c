// 绑定：sd（应用在 TF 卡上的目录 /sd/stick/data/<id>/），docs/interfaces.md 第 9 节「卡上的时间线与应用素材」。
// 卡锁最多等 100 毫秒（受回调时限）；持锁期间不抛 Lua 错误：先放锁再抛。
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "stick_board.h"
#include "stick_sd.h"
#include "lua_priv.h"

#define LSD_WAIT_MS   100
#define LSD_NAME_MAX  96
#define LSD_LIST_MAX  256
#define LSD_DIR       "/stick/data/"

bool lrt_sd_path(const lrt_app_t *a, const char *name, bool allow_empty, char *out, size_t len)
{
    size_t n = name ? strlen(name) : 0;
    if ((!n && !allow_empty) || n > LSD_NAME_MAX || (n && name[0] == '/')) return false;
    char rel[SD_PATH_MAX + 1];
    if (snprintf(rel, sizeof(rel), LSD_DIR "%s%s%s", a->id, n ? "/" : "", n ? name : "") >= (int)sizeof(rel))
        return false;
    if (!sd_path_ok(rel)) return false;
    return snprintf(out, len, "%s%s", BOARD_SD_ROOT, rel) < (int)len;
}

// 拿卡锁；拿不到返回错误码（不抛）
static const char *acquire(void)
{
    switch (sd_acquire_wait(LSD_WAIT_MS)) {
    case SD_OK:   return NULL;
    case SD_BUSY: return "sd_busy";
    default:      return "no_card";
    }
}

static const char *io_code(int e)
{
    if (e == ENOSPC) return "no_space";
    if (e == EIO || e == ENODEV || e == ETIMEDOUT || e == ENXIO) {
        sd_io_failed();
        return "io_error";
    }
    return "io_error";
}

static const char *path_arg(lua_State *L, int idx, bool allow_empty, char *out, size_t len)
{
    const char *name = allow_empty ? luaL_optstring(L, idx, "") : luaL_checkstring(L, idx);
    if (!lrt_sd_path(lrt_app(L), name, allow_empty, out, len)) luaL_error(L, "bad_path: '%s'", name);
    return name;
}

static int lsd_raise(lua_State *L, const char *fn, const char *code)
{
    return luaL_error(L, "%s: sd.%s", code, fn);
}

// 建 full 的各级上级目录（持锁调用）
static bool mkdirs(const char *full)
{
    char p[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    snprintf(p, sizeof(p), "%s", full);
    for (char *s = p + strlen(BOARD_SD_ROOT) + 1; *s; s++) {
        if (*s != '/') continue;
        *s = 0;
        struct stat st;
        if (stat(p, &st) != 0 && mkdir(p, 0775) != 0) return false;
        *s = '/';
    }
    return true;
}

static int l_ready(lua_State *L)
{
    const char *e = acquire();
    if (!e) sd_release();
    lua_pushboolean(L, e == NULL);
    return 1;
}

static int l_size(lua_State *L)
{
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    path_arg(L, 1, false, full, sizeof(full));
    const char *e = acquire();
    if (e) return lsd_raise(L, "size", e);
    struct stat st;
    const bool ok = stat(full, &st) == 0 && S_ISREG(st.st_mode);
    sd_release();
    if (ok) lua_pushinteger(L, (lua_Integer)st.st_size);
    else lua_pushnil(L);
    return 1;
}

static int l_read(lua_State *L)
{
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    path_arg(L, 1, false, full, sizeof(full));
    const lua_Integer off = luaL_optinteger(L, 2, 0);
    const lua_Integer want = luaL_optinteger(L, 3, -1);
    if (off < 0 || off > 0x7fffffff) return luaL_error(L, "bad_args: sd.read offset");
    if (want < -1 || want > LRT_FILE_MAX) return luaL_error(L, "too_large: sd.read len ≤ 64 KB");
    const char *e = acquire();
    if (e) return lsd_raise(L, "read", e);
    struct stat st;
    const bool ok = stat(full, &st) == 0 && S_ISREG(st.st_mode);
    sd_release();
    if (!ok) {
        lua_pushnil(L);
        lua_pushliteral(L, "not_found");
        return 2;
    }
    lua_Integer n = off >= st.st_size ? 0 : st.st_size - off;
    if (want >= 0 && n > want) n = want;
    if (want < 0 && n > LRT_FILE_MAX) return luaL_error(L, "too_large: sd.read file > 64 KB (give offset, len)");
    luaL_Buffer b;
    char *p = luaL_buffinitsize(L, &b, (size_t)n);   // 先分好，拿锁之后不再抛
    if ((e = acquire()) != NULL) return lsd_raise(L, "read", e);
    FILE *f = fopen(full, "rb");
    size_t got = 0;
    int err = 0;
    if (!f) err = errno ? errno : EIO;
    else {
        if (n && fseek(f, (long)off, SEEK_SET) != 0) err = errno ? errno : EIO;
        else got = fread(p, 1, (size_t)n, f);
        if (!err && ferror(f)) err = EIO;
        fclose(f);
    }
    const char *code = err ? io_code(err) : NULL;
    sd_release();
    if (code) return lsd_raise(L, "read", code);
    luaL_pushresultsize(&b, got);
    return 1;
}

static int do_write(lua_State *L, const char *fn, bool append)
{
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    path_arg(L, 1, false, full, sizeof(full));
    size_t n;
    const char *s = luaL_checklstring(L, 2, &n);
    if (n > LRT_FILE_MAX) return luaL_error(L, "too_large: sd.%s data > 64 KB", fn);
    char tmp[sizeof(full) + 1];
    snprintf(tmp, sizeof(tmp), "%s~", full);
    const char *e = acquire();
    if (e) return lsd_raise(L, fn, e);
    const char *code = NULL;
    struct stat st;
    if (stat(full, &st) == 0 && S_ISDIR(st.st_mode)) code = "is_dir";
    else if (!mkdirs(full)) code = "bad_parent";
    if (!code) {
        errno = 0;
        FILE *f = fopen(append ? full : tmp, append ? "ab" : "wb");
        if (!f) code = io_code(errno ? errno : EIO);
        else {
            const bool short_w = fwrite(s, 1, n, f) != n;
            const int we = errno;
            const bool close_bad = fclose(f) != 0;
            if (short_w || close_bad) code = short_w && !we ? "no_space" : io_code(we ? we : EIO);
            if (code && !append) unlink(tmp);
        }
        if (!code && !append) {   // FAT 的 rename 不覆盖：先删旧的
            unlink(full);
            if (rename(tmp, full) != 0) {
                code = io_code(errno);
                unlink(tmp);
            }
        }
    }
    sd_release();
    if (code) return lsd_raise(L, fn, code);
    lua_pushboolean(L, 1);
    return 1;
}

static int l_write(lua_State *L) { return do_write(L, "write", false); }
static int l_append(lua_State *L) { return do_write(L, "append", true); }

static int l_remove(lua_State *L)
{
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    path_arg(L, 1, false, full, sizeof(full));
    const char *e = acquire();
    if (e) return lsd_raise(L, "remove", e);
    struct stat st;
    const bool ok = stat(full, &st) == 0 && S_ISREG(st.st_mode) && unlink(full) == 0;
    sd_release();
    lua_pushboolean(L, ok);
    return 1;
}

typedef struct {
    char name[64];
    bool dir;
    uint32_t size;
} lsd_ent_t;

static int l_list(lua_State *L)
{
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    path_arg(L, 1, true, full, sizeof(full));
    // 先在 Lua 里分好结果缓冲（userdata），拿锁之后不再抛
    lsd_ent_t *ents = lua_newuserdatauv(L, sizeof(lsd_ent_t) * LSD_LIST_MAX, 0);
    const char *e = acquire();
    if (e) return lsd_raise(L, "list", e);
    int n = 0;
    DIR *d = opendir(full);
    if (d) {
        struct dirent *de;
        char p[sizeof(full) + 70];
        while (n < LSD_LIST_MAX && (de = readdir(d)) != NULL) {
            if (de->d_name[0] == '.' || strlen(de->d_name) >= sizeof(ents[n].name)) continue;
            if (de->d_name[strlen(de->d_name) - 1] == '~') continue;   // 写到一半的临时文件
            strlcpy(ents[n].name, de->d_name, sizeof(ents[n].name));   // 上面已确认放得下
            ents[n].dir = de->d_type == DT_DIR;
            ents[n].size = 0;
            if (!ents[n].dir) {
                snprintf(p, sizeof(p), "%s/%s", full, ents[n].name);
                struct stat st;
                if (stat(p, &st) == 0) ents[n].size = (uint32_t)st.st_size;
            }
            n++;
        }
        closedir(d);
    }
    sd_release();
    lua_createtable(L, n, 0);
    for (int i = 0; i < n; i++) {
        lua_createtable(L, 0, 3);
        lua_pushstring(L, ents[i].name);
        lua_setfield(L, -2, "name");
        lua_pushboolean(L, ents[i].dir);
        lua_setfield(L, -2, "dir");
        lua_pushinteger(L, ents[i].size);
        lua_setfield(L, -2, "size");
        lua_rawseti(L, -2, i + 1);
    }
    return 1;
}

void lrt_open_sd(lua_State *L)
{
    static const luaL_Reg fns[] = {
        {"ready", l_ready}, {"read", l_read},     {"size", l_size},     {"list", l_list},
        {"write", l_write}, {"append", l_append}, {"remove", l_remove}, {NULL, NULL},
    };
    luaL_newlib(L, fns);
    lua_setglobal(L, "sd");
}
