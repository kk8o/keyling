// Lua 运行时：单任务事件环、状态生命周期、沙盒、超时、内存上限、事件环、eval。
// 规则见 docs/interfaces.md 第 9 节；API 说明见 docs/lua.md。
#include "stick_lua.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "lualib.h"
#include "stick_board.h"
#include "stick_button.h"
#include "stick_display.h"
#include "stick_hid.h"
#include "stick_sd.h"
#include "stick_status.h"
#include "stick_ui.h"
#include "lua_priv.h"

static const char *TAG = "lua";

#define TASK_STACK   (32 * 1024)
// 和 LVGL 任务同级（esp_lvgl_port 默认 4），两边按节拍轮流；低于 HID 输出任务与 TinyUSB（5）。
// 原来是 3（低于界面任务）：界面风格 b 重画一次占核 1 约 50–60 ms，HID 持续输出时描边一直在动，Lua 就一直排着——
// 手柄宏运行中回调最长隔 2.7 秒，经播放器停下要 54–602 ms；同级后 38–50 ms（站长 12-09 定，docs/pad-actions.md 第 13 节）。
// 代价：Lua 回调忙的时候界面动画跟着慢（回调有 200 ms 时限）
#define TASK_PRIO    4
#define TASK_CORE    1
#define QUEUE_LEN    16
#define HOOK_COUNT   1000        // 每 1000 条指令看一次时间
#define EVT_RING     64
#define PRINTS_MAX   64
#define EVAL_DEF_MS  2000
#define EVAL_MAX_MS  10000
// 别的任务（HTTP、开机自启）等 Lua 任务办完一件事的上限。时限钩子只管 Lua 指令，卡在 C 函数里
// （如 string.find 的病态回溯）时它停不下来；等不到就回 ESP_ERR_TIMEOUT，HTTP 服务照常（重启、OTA 都能进来）
// 都要短于主机客户端的超时（默认 10 秒，eval 是时限加 5 秒），lua_busy 才回得到主机
#define REQ_WAIT_MS  8000         // start / stop（顶层 1 秒、on_stop 200 ms，留足余量）
#define REQ_WAIT_EVAL_EXTRA_MS 3000

typedef enum { ST_STOPPED, ST_RUNNING, ST_ERROR } app_state_t;
typedef enum { REQ_START, REQ_STOP, REQ_EVAL } req_kind_t;
typedef enum { EV_BUTTON, EV_MSG, EV_REQ } ev_kind_t;

// 请求放堆上、引用计数（调用方 + Lua 任务各一份）：调用方等超时先走，Lua 任务晚些办完也不会写已经退出的栈
typedef struct {
    req_kind_t kind;
    const char *id;
    const char *code;
    uint32_t timeout_ms;
    esp_err_t ret;
    cJSON *out;
    SemaphoreHandle_t done;     // 只给这一个请求用：超时作废的请求晚到的完成信号不会被下一个请求误收
    uint8_t refs;
    bool abandoned;             // 调用方等超时走了：还没开始办就不办
} req_t;

typedef struct {
    uint8_t kind;
    uint8_t btn;
    bool stop;          // EV_BUTTON：这一按是急停
    char *json;
    req_t *req;
} ev_t;

typedef struct {
    uint32_t seq, ms;
    char app[LRT_ID_MAX + 1];
    char *json;
} evt_t;

static QueueHandle_t s_q;
static TaskHandle_t s_task;
// 栈静态分配在内部 RAM：开机后堆已碎片化，动态要 32 KB 连续块会失败；栈也不能放 PSRAM（任务会写闪存）
static StackType_t s_stack[TASK_STACK / sizeof(StackType_t)];
static StaticTask_t s_tcb;
static SemaphoreHandle_t s_req_mux, s_info_mux, s_evt_mux;
static portMUX_TYPE s_req_spin = portMUX_INITIALIZER_UNLOCKED;

// 以下只在 Lua 任务里改；s_state / s_run_id / s_err / s_started_ms 改时持 s_info_mux
static lrt_app_t s_app;          // 当前应用（s_app.L 非 NULL 时有效）
static lrt_app_t s_tmp;          // eval 的临时状态
static app_state_t s_state;
static char s_run_id[LRT_ID_MAX + 1];
static char s_err[256];
static uint32_t s_started_ms;

static char s_errmsg[256];       // 最近一次错误（不带 traceback）
static char s_errfull[1536];     // 带 traceback
static int64_t s_deadline_us;
static bool s_timed_out;
static cJSON *s_prints;          // eval 期间收集 print / log

static evt_t s_evt[EVT_RING];
static uint32_t s_evt_next;

static char s_warn[256];
static size_t s_warn_len;

// 当前应用注册了 app.on_message：Lua 任务登记时写，HTTP 线程（lua_app_message）只读
static volatile bool s_has_msg;
// 状态「应用按键已暂停」与 stick_hid 的暂停标记对齐：读标记与置位 / 清除要成对，几个任务都会调
static SemaphoreHandle_t s_pause_mux;

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static void info_set(app_state_t st, const char *id, const char *err)
{
    xSemaphoreTake(s_info_mux, portMAX_DELAY);
    s_state = st;
    if (id) strlcpy(s_run_id, id, sizeof(s_run_id));
    if (err) strlcpy(s_err, err, sizeof(s_err));
    xSemaphoreGive(s_info_mux);
}

// 按 stick_hid 的暂停标记置上或清掉 HID_APP_PAUSED（detail 应用编号）。
// 暂停只在急停（hid_stop）时发生，恢复与清除经本组件（hid_app_resume、hid_app_allow），所以这几处之后各调一次就够
static void paused_sync(void)
{
    if (!s_pause_mux) return;
    xSemaphoreTake(s_pause_mux, portMAX_DELAY);
    if (hid_app_paused()) {
        char id[LRT_ID_MAX + 1];
        xSemaphoreTake(s_info_mux, portMAX_DELAY);
        strlcpy(id, s_run_id, sizeof(id));
        xSemaphoreGive(s_info_mux);
        status_set(STATUS_HID_APP_PAUSED, -1, id);
    } else {
        status_clear(STATUS_HID_APP_PAUSED);
    }
    xSemaphoreGive(s_pause_mux);
}

// 急停（BOOT 或主机）都发 HID_STOPPED：发的时候 stick_hid 已经记下暂停，这里跟着置状态
static void on_status(const status_msg_t *m, void *ctx)
{
    (void)ctx;
    if (m->id == STATUS_HID_STOPPED && m->op == STATUS_OP_EVENT) paused_sync();
}

void lrt_msg_handler_note(lrt_app_t *a)
{
    if (a == &s_app) s_has_msg = a->ref_msg != LUA_NOREF;
}

// ---------- 日志 ----------
void lrt_log(lrt_app_t *a, char level, const char *msg)
{
    const char *tag = a ? a->tag : "app";
    switch (level) {
    case 'E': ESP_LOGE(tag, "%s", msg); break;
    case 'W': ESP_LOGW(tag, "%s", msg); break;
    default:  ESP_LOGI(tag, "%s", msg); break;
    }
    if (s_prints && cJSON_GetArraySize(s_prints) < PRINTS_MAX) cJSON_AddItemToArray(s_prints, cJSON_CreateString(msg));
}

static void l_warn(void *ud, const char *msg, int tocont)
{
    if (s_warn_len == 0 && !tocont && msg[0] == '@') return;  // "@on" "@off" 控制消息
    size_t n = strlen(msg);
    if (s_warn_len + n >= sizeof(s_warn)) n = sizeof(s_warn) - 1 - s_warn_len;
    memcpy(s_warn + s_warn_len, msg, n);
    s_warn_len += n;
    s_warn[s_warn_len] = 0;
    if (!tocont) {
        lrt_log(ud, 'W', s_warn);
        s_warn_len = 0;
        s_warn[0] = 0;
    }
}

static int l_panic(lua_State *L)
{
    const char *m = lua_tostring(L, -1);
    ESP_LOGE(TAG, "Lua panic: %s", m ? m : "?");
    return 0;  // 随后 abort
}

// ---------- 内存：PSRAM，按应用计数 ----------
static void *l_alloc(void *ud, void *ptr, size_t osize, size_t nsize)
{
    lrt_app_t *a = ud;
    size_t old = ptr ? osize : 0;
    if (nsize == 0) {
        if (ptr) {
            heap_caps_free(ptr);
            a->mem -= old;
        }
        return NULL;
    }
    if (nsize > old && a->mem + (nsize - old) > a->mem_max) return NULL;
    void *n = heap_caps_realloc(ptr, nsize, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!n) {
        if (ptr && nsize <= old) {  // 缩小不许失败：留着原块
            a->mem = a->mem - old + nsize;
            return ptr;
        }
        return NULL;
    }
    a->mem = a->mem - old + nsize;
    return n;
}

// ---------- 超时 ----------
static void hook(lua_State *L, lua_Debug *ar)
{
    (void)ar;
    if (s_deadline_us && esp_timer_get_time() > s_deadline_us) {
        s_timed_out = true;
        // 超时后每条指令都检查，用户的 pcall 接住了也会马上再抛
        if (lua_gethookcount(L) != 1) lua_sethook(L, hook, LUA_MASKCOUNT, 1);
        luaL_error(L, "timeout");
    } else if (lua_gethookcount(L) == 1) {
        lua_sethook(L, hook, LUA_MASKCOUNT, HOOK_COUNT);
    }
}

static void arm(lua_State *L, uint32_t ms)
{
    s_timed_out = false;
    s_deadline_us = esp_timer_get_time() + (int64_t)ms * 1000;
    lua_sethook(L, hook, LUA_MASKCOUNT, HOOK_COUNT);
}

// ---------- 保护调用 ----------
static int msgh(lua_State *L)
{
    const char *msg = lua_tostring(L, 1);
    if (!msg) {
        if (luaL_callmeta(L, 1, "__tostring") && lua_type(L, -1) == LUA_TSTRING) msg = lua_tostring(L, -1);
        else msg = lua_pushfstring(L, "(error object is a %s value)", luaL_typename(L, 1));
    }
    strlcpy(s_errmsg, msg, sizeof(s_errmsg));
    luaL_traceback(L, L, msg, 1);
    return 1;
}

// 在保护模式下跑 fn(arg)，限时 limit_ms。失败时错误在 s_errmsg / s_errfull。
static int pcall_c(lrt_app_t *a, lua_CFunction fn, void *arg, uint32_t limit_ms)
{
    lua_State *L = a->L;
    int base = lua_gettop(L);
    lua_pushcfunction(L, msgh);
    lua_pushcfunction(L, fn);
    lua_pushlightuserdata(L, arg);
    s_errmsg[0] = 0;
    s_errfull[0] = 0;
    arm(L, limit_ms);
    int st = lua_pcall(L, 1, 0, base + 1);
    s_deadline_us = 0;
    if (st == LUA_ERRMEM) {
        strlcpy(s_errmsg, "not enough memory", sizeof(s_errmsg));
        strlcpy(s_errfull, s_errmsg, sizeof(s_errfull));
    } else if (st != LUA_OK) {
        const char *m = lua_tostring(L, -1);
        strlcpy(s_errfull, m ? m : s_errmsg, sizeof(s_errfull));
        if (!s_errmsg[0]) strlcpy(s_errmsg, s_errfull, sizeof(s_errmsg));
    }
    lua_settop(L, base);
    return st;
}

static void close_state(lrt_app_t *a)
{
    if (!a->L) return;
    arm(a->L, LRT_LIMIT_CB_MS);  // __gc 元方法也限时
    lua_close(a->L);
    s_deadline_us = 0;
    a->L = NULL;
    cJSON_Delete(a->kv);
    a->kv = NULL;
}

// ---------- 沙盒 ----------
static int sb_load(lua_State *L)
{
    // load(chunk, chunkname, mode, env)：mode 一律 "t"；env 没给就保持没给
    int n = lua_gettop(L);
    if (n < 3) lua_settop(L, 3);
    lua_pushliteral(L, "t");
    lua_replace(L, 3);
    int nargs = n >= 4 ? lua_gettop(L) : 3;
    lua_pushvalue(L, lua_upvalueindex(1));
    lua_insert(L, 1);
    lua_call(L, nargs, LUA_MULTRET);
    return lua_gettop(L);
}

static int sb_collectgarbage(lua_State *L)
{
    const char *opt = luaL_optstring(L, 1, "collect");
    if (strcmp(opt, "count") != 0) return luaL_error(L, "collectgarbage: only \"count\" is allowed");
    int k = lua_gc(L, LUA_GCCOUNT, 0);
    int b = lua_gc(L, LUA_GCCOUNTB, 0);
    lua_pushnumber(L, (lua_Number)k + ((lua_Number)b / 1024));
    return 1;
}

static int setup_tramp(lua_State *L)
{
    lrt_app_t *a = lrt_app(L);
    static const luaL_Reg libs[] = {
        {LUA_GNAME, luaopen_base},       {LUA_STRLIBNAME, luaopen_string}, {LUA_TABLIBNAME, luaopen_table},
        {LUA_MATHLIBNAME, luaopen_math}, {LUA_UTF8LIBNAME, luaopen_utf8},  {LUA_COLIBNAME, luaopen_coroutine},
    };
    for (size_t i = 0; i < sizeof(libs) / sizeof(libs[0]); i++) {
        luaL_requiref(L, libs[i].name, libs[i].func, 1);
        lua_pop(L, 1);
    }
    lua_pushnil(L);
    lua_setglobal(L, "dofile");
    lua_pushnil(L);
    lua_setglobal(L, "loadfile");
    lua_getglobal(L, "load");
    lua_pushcclosure(L, sb_load, 1);
    lua_setglobal(L, "load");
    lua_pushcfunction(L, sb_collectgarbage);
    lua_setglobal(L, "collectgarbage");

    lrt_open_json(L);
    lrt_open_sys(L);
    if (!a->temp) {
        lrt_open_app(L);
        lrt_open_hid(L);
        lrt_open_sd(L);
        lrt_open_ui(L);
        lrt_open_monitor(L);
    }
    return 0;
}

static void app_init(lrt_app_t *a, const char *id, bool temp)
{
    memset(a, 0, sizeof(*a));
    a->temp = temp;
    strlcpy(a->id, id, sizeof(a->id));
    snprintf(a->tag, sizeof(a->tag), "app:%s", id);
    a->mem_max = LRT_MEM_MAX;
    a->ref_button = a->ref_msg = a->ref_stop = LUA_NOREF;
    a->ui_objs_ref = a->ui_root_ref = LUA_NOREF;
    for (int i = 0; i < LRT_MAX_TIMERS; i++) a->timers[i].ref = LUA_NOREF;
}

// 新建状态并装好沙盒与绑定；失败返回 Lua 状态码（错误在 s_errmsg），状态已建好时保留 a->L
static int new_state(lrt_app_t *a)
{
    a->L = lua_newstate(l_alloc, a);
    if (!a->L) {
        strlcpy(s_errmsg, "not enough memory", sizeof(s_errmsg));
        strlcpy(s_errfull, s_errmsg, sizeof(s_errfull));
        return LUA_ERRMEM;
    }
    *(lrt_app_t **)lua_getextraspace(a->L) = a;
    lua_atpanic(a->L, l_panic);
    lua_setwarnf(a->L, l_warn, a);
    return pcall_c(a, setup_tramp, NULL, LRT_LIMIT_TOP_MS);
}

// ---------- 文件 ----------
bool lrt_name_ok(const char *name)
{
    size_t n = name ? strlen(name) : 0;
    if (n == 0 || n > 64 || name[0] == '.') return false;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)name[i];
        if (c == '/' || c == '\\' || c < 0x20) return false;
    }
    return true;
}

static bool id_ok(const char *id)
{
    size_t n = id ? strlen(id) : 0;
    if (n == 0 || n > LRT_ID_MAX) return false;
    for (size_t i = 0; i < n; i++) {
        char c = id[i];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-')) return false;
    }
    return true;
}

int lrt_read_file(const char *path, size_t max, char **out, size_t *len)
{
    struct stat st;
    *out = NULL;
    *len = 0;
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode)) return -1;
    if ((size_t)st.st_size > max) return -2;
    char *buf = malloc((size_t)st.st_size + 1);
    if (!buf) return -3;
    FILE *f = fopen(path, "rb");
    if (!f) {
        free(buf);
        return -1;
    }
    size_t n = fread(buf, 1, (size_t)st.st_size, f);
    fclose(f);
    if (n != (size_t)st.st_size) {
        free(buf);
        return -3;
    }
    buf[n] = 0;
    *out = buf;
    *len = n;
    return 0;
}

int lrt_load_script(lua_State *L, const char *path, const char *chunkname)
{
    char *buf;
    size_t len;
    int rc = lrt_read_file(path, LRT_SCRIPT_MAX, &buf, &len);
    if (rc != 0) {
        lua_pushfstring(L, "cannot read %s (%s)", chunkname + 1,
                        rc == -1 ? "not found" : rc == -2 ? "too large" : "read error");
        return LUA_ERRFILE;
    }
    int st = luaL_loadbufferx(L, buf, len, chunkname, "t");
    free(buf);
    return st;
}

// ---------- 事件环 ----------
void lrt_emit(lrt_app_t *a, char *json)
{
    xSemaphoreTake(s_evt_mux, portMAX_DELAY);
    evt_t *e = &s_evt[s_evt_next % EVT_RING];
    free(e->json);
    e->seq = s_evt_next++;
    e->ms = now_ms();
    strlcpy(e->app, a->id, sizeof(e->app));
    e->json = json;
    xSemaphoreGive(s_evt_mux);
}

void lua_events_json(uint32_t since, uint32_t max, cJSON *o)
{
    if (max == 0 || max > EVT_RING) max = EVT_RING;
    cJSON *arr = cJSON_CreateArray();
    if (!s_evt_mux) {
        cJSON_AddNumberToObject(o, "next", 0);
        cJSON_AddItemToObject(o, "events", arr);
        return;
    }
    xSemaphoreTake(s_evt_mux, portMAX_DELAY);
    uint32_t oldest = s_evt_next > EVT_RING ? s_evt_next - EVT_RING : 0;
    uint32_t seq = since < oldest ? oldest : since;
    if (seq > s_evt_next) seq = s_evt_next;
    for (uint32_t n = 0; seq < s_evt_next && n < max; seq++, n++) {
        evt_t *e = &s_evt[seq % EVT_RING];
        cJSON *it = cJSON_CreateObject();
        cJSON_AddNumberToObject(it, "seq", e->seq);
        cJSON_AddNumberToObject(it, "ms", e->ms);
        cJSON_AddStringToObject(it, "app", e->app);
        cJSON_AddRawToObject(it, "data", e->json ? e->json : "null");
        cJSON_AddItemToArray(arr, it);
    }
    cJSON_AddNumberToObject(o, "next", seq);
    xSemaphoreGive(s_evt_mux);
    cJSON_AddItemToObject(o, "events", arr);
}

// ---------- 回调入口 ----------
typedef struct {
    int ref;
    bool unref;
    const char *str;
    const cJSON *json;
    int flag;           // str 之后再推一个布尔（-1 = 不推）；只在 str 非空时用
} cb_arg_t;

static int cb_tramp(lua_State *L)
{
    cb_arg_t *c = lua_touserdata(L, 1);
    lua_rawgeti(L, LUA_REGISTRYINDEX, c->ref);
    if (c->unref) luaL_unref(L, LUA_REGISTRYINDEX, c->ref);
    int n = 0;
    if (c->str) {
        lua_pushstring(L, c->str);
        n = 1;
        if (c->flag >= 0) {
            lua_pushboolean(L, c->flag);
            n = 2;
        }
    } else if (c->json) {
        lrt_push_json(L, c->json);
        n = 1;
    }
    lua_call(L, n, 0);
    return 0;
}

static void app_fail(lrt_app_t *a)
{
    ESP_LOGE(a->tag, "%s", s_errfull);
    lrt_timers_cancel(a);
    // 出错（含超时）当场关应用来源：清队列、松开全部、停卡上播放（docs/lua.md「出错时松开」）。
    // 超时后钩子每条指令都抛，应用自己的松键代码跑不到，只能在这里兜底。perm_hid 留着，重启应用时再打开
    if (a->perm_hid) {
        hid_app_allow(false);
        sd_play_stop(true);
        paused_sync();   // 关应用来源同时清掉暂停标记
    }
    info_set(ST_ERROR, NULL, s_errmsg);
    status_event(STATUS_APP_ERROR, -1, a->id);
}

static void app_call_flag(int ref, const char *str, const cJSON *json, bool unref, int flag)
{
    cb_arg_t c = {.ref = ref, .unref = unref, .str = str, .json = json, .flag = flag};
    if (pcall_c(&s_app, cb_tramp, &c, LRT_LIMIT_CB_MS) != LUA_OK) app_fail(&s_app);
}

static void app_call(int ref, const char *str, const cJSON *json, bool unref)
{
    app_call_flag(ref, str, json, unref, -1);
}

static void run_timers(void)
{
    if (!s_app.L || s_state != ST_RUNNING) return;
    int64_t now = esp_timer_get_time();
    for (int i = 0; i < LRT_MAX_TIMERS && s_state == ST_RUNNING; i++) {
        lrt_timer_t *t = &s_app.timers[i];
        if (!t->used || t->due_us > now) continue;
        int ref = t->ref;
        bool once = t->period_ms == 0;
        if (once) {
            t->used = false;
            t->ref = LUA_NOREF;
        } else {
            t->due_us += (int64_t)t->period_ms * 1000;
            if (t->due_us <= now) t->due_us = now + (int64_t)t->period_ms * 1000;
        }
        app_call(ref, NULL, NULL, once);
    }
}

// ---------- 启动 / 停止 ----------
static void clean_app_area(void)
{
    if (display_lock(0)) {
        lv_obj_clean(ui_app_root());
        display_unlock();
    }
}

static void do_stop(bool show_home)
{
    if (s_app.L) {
        if (s_state == ST_RUNNING && s_app.ref_stop != LUA_NOREF) {
            cb_arg_t c = {.ref = s_app.ref_stop};
            if (pcall_c(&s_app, cb_tramp, &c, LRT_LIMIT_CB_MS) != LUA_OK)
                ESP_LOGW(s_app.tag, "on_stop: %s", s_errfull);
        }
        lrt_timers_cancel(&s_app);
        lrt_ui_teardown(&s_app);
        lrt_monitor_teardown();
        close_state(&s_app);
        ESP_LOGI(TAG, "应用 %s 已停止", s_app.id);
    }
    s_has_msg = false;
    if (s_app.perm_hid) {
        hid_app_allow(false);
        s_app.perm_hid = false;
        paused_sync();
    }
    info_set(ST_STOPPED, "", "");
    if (show_home) ui_home_show(true);
}

static esp_err_t bad_manifest(const char *why)
{
    char m[128];
    snprintf(m, sizeof(m), "bad_manifest: %s", why);
    ESP_LOGW(TAG, "%s", m);
    info_set(ST_STOPPED, "", m);
    return ESP_ERR_INVALID_ARG;
}

static esp_err_t read_manifest(const char *id, bool *perm_hid, char *main, size_t mainlen)
{
    char path[96];
    snprintf(path, sizeof(path), "%s/apps/%s/manifest.json", BOARD_FS_ROOT, id);
    char *buf;
    size_t len;
    int rc = lrt_read_file(path, 4096, &buf, &len);
    if (rc != 0) return bad_manifest(rc == -1 ? "没有 manifest.json" : "manifest.json 读不出");
    cJSON *m = cJSON_Parse(buf);
    free(buf);
    if (!cJSON_IsObject(m)) {
        cJSON_Delete(m);
        return bad_manifest("不是 JSON 对象");
    }
    const char *why = NULL;
    const cJSON *jid = cJSON_GetObjectItemCaseSensitive(m, "id");
    const cJSON *jmain = cJSON_GetObjectItemCaseSensitive(m, "main");
    const cJSON *jname = cJSON_GetObjectItemCaseSensitive(m, "name");
    const cJSON *jver = cJSON_GetObjectItemCaseSensitive(m, "version");
    const cJSON *jperms = cJSON_GetObjectItemCaseSensitive(m, "perms");
    *perm_hid = false;
    if (!cJSON_IsString(jid) || strcmp(jid->valuestring, id) != 0) why = "id 与目录名不符";
    else if (jname && !cJSON_IsString(jname)) why = "name 不是字符串";
    else if (jver && !cJSON_IsString(jver)) why = "version 不是字符串";
    else if (jmain && (!cJSON_IsString(jmain) || !lrt_name_ok(jmain->valuestring))) why = "main 不是合法文件名";
    else if (jperms && !cJSON_IsArray(jperms)) why = "perms 不是数组";
    if (!why && jperms) {
        const cJSON *p;
        cJSON_ArrayForEach(p, jperms) {
            if (cJSON_IsString(p) && strcmp(p->valuestring, "hid") == 0) *perm_hid = true;
            else {
                why = "perms 里有不认识的权限";
                break;
            }
        }
    }
    if (!why) strlcpy(main, jmain ? jmain->valuestring : "main.lua", mainlen);
    cJSON_Delete(m);
    if (why) return bad_manifest(why);

    struct stat st;
    snprintf(path, sizeof(path), "%s/apps/%s/%s", BOARD_FS_ROOT, id, main);
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode)) return bad_manifest("入口文件不存在");
    return ESP_OK;
}

typedef struct {
    char path[96];
    char chunk[80];
} top_arg_t;

static int top_tramp(lua_State *L)
{
    top_arg_t *t = lua_touserdata(L, 1);
    if (lrt_load_script(L, t->path, t->chunk) != LUA_OK) return lua_error(L);
    lua_call(L, 0, 0);
    return 0;
}

static esp_err_t do_start(const char *id)
{
    do_stop(false);
    struct stat st;
    char dir[64];
    if (!id_ok(id)) {
        ui_home_show(true);
        return ESP_ERR_NOT_FOUND;
    }
    snprintf(dir, sizeof(dir), "%s/apps/%s", BOARD_FS_ROOT, id);
    if (stat(dir, &st) != 0 || !S_ISDIR(st.st_mode)) {
        ui_home_show(true);
        return ESP_ERR_NOT_FOUND;
    }
    bool perm_hid;
    static top_arg_t top;
    char main[72];
    esp_err_t err = read_manifest(id, &perm_hid, main, sizeof(main));
    if (err != ESP_OK) {
        ui_home_show(true);
        return err;
    }

    clean_app_area();
    app_init(&s_app, id, false);
    s_app.perm_hid = perm_hid;
    xSemaphoreTake(s_info_mux, portMAX_DELAY);
    s_started_ms = now_ms();
    xSemaphoreGive(s_info_mux);
    info_set(ST_RUNNING, id, "");
    ui_home_show(false);
    if (perm_hid) {
        hid_app_allow(true);   // 新开的应用来源不带暂停
        paused_sync();
    }
    ESP_LOGI(TAG, "启动应用 %s%s", id, perm_hid ? "（hid）" : "");

    int rc = new_state(&s_app);
    if (rc == LUA_OK) {
        snprintf(top.path, sizeof(top.path), "%s/apps/%s/%s", BOARD_FS_ROOT, id, main);
        snprintf(top.chunk, sizeof(top.chunk), "@%s", main);
        rc = pcall_c(&s_app, top_tramp, &top, LRT_LIMIT_TOP_MS);
    }
    if (rc != LUA_OK) {
        if (!s_app.L) {  // 连状态都建不起来
            ESP_LOGE(s_app.tag, "%s", s_errmsg);
            info_set(ST_ERROR, NULL, s_errmsg);
            status_event(STATUS_APP_ERROR, -1, id);
        } else {
            app_fail(&s_app);
        }
        return ESP_FAIL;
    }
    return ESP_OK;
}

// ---------- eval ----------
typedef struct {
    const char *code;
    cJSON *result;
} eval_arg_t;

static int eval_tramp(lua_State *L)
{
    eval_arg_t *e = lua_touserdata(L, 1);
    size_t n = strlen(e->code);
    // 先按表达式试（"return " .. code），不行再按语句
    const char *expr = lua_pushfstring(L, "return %s", e->code);
    if (luaL_loadbufferx(L, expr, strlen(expr), "=eval", "t") != LUA_OK) {
        lua_pop(L, 1);
        if (luaL_loadbufferx(L, e->code, n, "=eval", "t") != LUA_OK) return lua_error(L);
    }
    int base = lua_gettop(L) - 1;  // 函数下面一格
    lua_call(L, 0, LUA_MULTRET);
    int nres = lua_gettop(L) - base;
    if (nres == 0) e->result = cJSON_CreateNull();
    else if (nres == 1) e->result = lrt_to_json(L, -1, true, NULL, 0);
    else {
        e->result = cJSON_CreateArray();
        for (int i = base + 1; i <= lua_gettop(L); i++)
            cJSON_AddItemToArray(e->result, lrt_to_json(L, i, true, NULL, 0));
    }
    return 0;
}

static cJSON *eval_error(const char *code, const char *msg)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", false);
    cJSON_AddStringToObject(o, "error", code);
    cJSON_AddStringToObject(o, "message", msg);
    return o;
}

static cJSON *do_eval(const char *code, uint32_t timeout_ms)
{
    if (timeout_ms == 0) timeout_ms = EVAL_DEF_MS;
    if (timeout_ms > EVAL_MAX_MS) timeout_ms = EVAL_MAX_MS;
    lrt_app_t *a = &s_app;
    cJSON *prints = cJSON_CreateArray();
    s_prints = prints;
    if (!s_app.L) {
        a = &s_tmp;
        app_init(a, "_eval", true);
        if (new_state(a) != LUA_OK) {
            close_state(a);
            s_prints = NULL;
            cJSON *o = eval_error("no_mem", s_errmsg);
            cJSON_AddItemToObject(o, "prints", prints);
            return o;
        }
    }
    eval_arg_t e = {.code = code};
    int st = pcall_c(a, eval_tramp, &e, timeout_ms);
    bool timed_out = s_timed_out;
    s_prints = NULL;
    cJSON *o;
    if (st == LUA_OK) {
        o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddItemToObject(o, "result", e.result ? e.result : cJSON_CreateNull());
    } else {
        cJSON_Delete(e.result);
        o = eval_error(timed_out ? "timeout" : st == LUA_ERRMEM ? "no_mem" : "lua_error", s_errmsg);
    }
    cJSON_AddItemToObject(o, "prints", prints);
    if (a == &s_tmp) close_state(a);
    return o;
}

// ---------- 任务 ----------
static void exec_req(req_t *r)
{
    switch (r->kind) {
    case REQ_START: r->ret = do_start(r->id); break;
    case REQ_STOP: do_stop(true); r->ret = ESP_OK; break;
    case REQ_EVAL: r->out = do_eval(r->code, r->timeout_ms); r->ret = ESP_OK; break;
    }
}

// 放掉一份引用；最后一份连同没人取走的结果一起释放
static void req_put(req_t *r)
{
    taskENTER_CRITICAL(&s_req_spin);
    const uint8_t left = --r->refs;
    taskEXIT_CRITICAL(&s_req_spin);
    if (left) return;
    cJSON_Delete(r->out);
    if (r->done) vSemaphoreDelete(r->done);
    free((void *)r->id);
    free((void *)r->code);
    free(r);
}

static void handle(ev_t *ev)
{
    static const char *const BTN[] = {"down", "up", "click", "double", "long"};
    switch (ev->kind) {
    case EV_BUTTON:
        if (s_app.L && s_state == ST_RUNNING && s_app.ref_button != LUA_NOREF)
            app_call_flag(s_app.ref_button, BTN[ev->btn], NULL, false, ev->stop);
        break;
    case EV_MSG:
        if (s_app.L && s_state == ST_RUNNING && s_app.ref_msg != LUA_NOREF) {
            cJSON *j = cJSON_Parse(ev->json);
            if (j) app_call(s_app.ref_msg, NULL, j, false);
            else ESP_LOGW(s_app.tag, "消息不是合法 JSON，已丢弃");
            cJSON_Delete(j);
        } else if (s_app.L) {
            ESP_LOGW(s_app.tag, "%s，消息已丢弃", s_state == ST_ERROR ? "应用处于 error 态" : "没有 app.on_message");
        }
        free(ev->json);
        break;
    case EV_REQ: {
        req_t *r = ev->req;
        taskENTER_CRITICAL(&s_req_spin);
        const bool skip = r->abandoned;
        taskEXIT_CRITICAL(&s_req_spin);
        if (skip) ESP_LOGW(TAG, "跳过调用方已放弃的请求（%d）", r->kind);
        else exec_req(r);
        xSemaphoreGive(r->done);
        req_put(r);
        break;
    }
    }
}

static void lua_task(void *arg)
{
    (void)arg;
    ev_t ev;
    for (;;) {
        TickType_t wait = portMAX_DELAY;
        if (s_app.L && s_state == ST_RUNNING) {
            int64_t d = lrt_timers_next_us(&s_app, esp_timer_get_time());
            if (d >= 0) wait = pdMS_TO_TICKS((uint32_t)((d + 999) / 1000));
        }
        if (xQueueReceive(s_q, &ev, wait) == pdTRUE) handle(&ev);
        run_timers();
    }
}

static void on_button(button_event_t e, void *ctx)
{
    (void)ctx;
    uint8_t b;
    switch (e) {
    case BUTTON_DOWN: b = 0; break;
    case BUTTON_UP: b = 1; break;
    case BUTTON_CLICK: b = 2; break;
    case BUTTON_DOUBLE: b = 3; break;
    case BUTTON_LONG: b = 4; break;
    default: return;  // 按住 5 秒归系统（配网）
    }
    if (s_state != ST_RUNNING) return;
    // stick_hid 先于本订阅处理同一个按下（急停），所以这里读到的是这一按的结论
    const bool stop = hid_press_was_stop();
    // 急停暂停了本应用的 HID：人再按一下（不是急停的那一按）的手势就恢复，应用回调里马上能发
    if (b >= 2 && !stop && s_app.perm_hid && hid_app_resume()) paused_sync();
    ev_t ev = {.kind = EV_BUTTON, .btn = b, .stop = stop};
    xQueueSend(s_q, &ev, 0);
}

// 让 Lua 任务办一件事并等它办完，最多等 wait_ms。办完返回 ESP_OK，*ret / *out 是结果（*out 归调用方）；
// 等不到返回 ESP_ERR_TIMEOUT（Lua 任务卡在不受时限管的 C 代码里），请求留给 Lua 任务，它办完或跳过后自己释放
static esp_err_t run_req(req_kind_t kind, const char *id, const char *code, uint32_t timeout_ms, uint32_t wait_ms,
                         esp_err_t *ret, cJSON **out)
{
    if (out) *out = NULL;
    if (xTaskGetCurrentTaskHandle() == s_task) {   // Lua 任务自己调：直接办
        req_t r = {.kind = kind, .id = id, .code = code, .timeout_ms = timeout_ms};
        exec_req(&r);
        if (ret) *ret = r.ret;
        if (out) *out = r.out;
        else cJSON_Delete(r.out);
        return ESP_OK;
    }
    req_t *r = heap_caps_calloc(1, sizeof(req_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!r) r = calloc(1, sizeof(req_t));
    char *idc = id ? strdup(id) : NULL, *codec = code ? strdup(code) : NULL;
    SemaphoreHandle_t done = xSemaphoreCreateBinary();
    if (!r || !done || (id && !idc) || (code && !codec)) {
        free(r);
        free(idc);
        free(codec);
        if (done) vSemaphoreDelete(done);
        return ESP_ERR_NO_MEM;
    }
    *r = (req_t){.kind = kind, .id = idc, .code = codec, .timeout_ms = timeout_ms, .done = done, .refs = 2};
    const TickType_t wait = pdMS_TO_TICKS(wait_ms);
    if (xSemaphoreTake(s_req_mux, wait) != pdTRUE) {   // 上一个请求还没办完（Lua 任务卡住）
        r->refs = 1;
        req_put(r);
        ESP_LOGW(TAG, "Lua 任务 %u ms 没空接新请求", (unsigned)wait_ms);
        return ESP_ERR_TIMEOUT;
    }
    ev_t ev = {.kind = EV_REQ, .req = r};
    if (xQueueSend(s_q, &ev, wait) != pdTRUE) {
        xSemaphoreGive(s_req_mux);
        r->refs = 1;
        req_put(r);
        return ESP_ERR_TIMEOUT;
    }
    const bool ok = xSemaphoreTake(r->done, wait) == pdTRUE;
    xSemaphoreGive(s_req_mux);
    if (!ok) {
        taskENTER_CRITICAL(&s_req_spin);
        r->abandoned = true;
        taskEXIT_CRITICAL(&s_req_spin);
        req_put(r);
        ESP_LOGW(TAG, "Lua 任务 %u ms 没办完请求（卡在不受时限管的 C 代码里？）：先回复，请求留给它", (unsigned)wait_ms);
        return ESP_ERR_TIMEOUT;
    }
    if (ret) *ret = r->ret;
    if (out) {
        *out = r->out;
        r->out = NULL;
    }
    req_put(r);
    return ESP_OK;
}

// ---------- 对外接口 ----------
esp_err_t lua_rt_init(void)
{
    if (s_q) return ESP_OK;
    if (!getenv("TZ")) {
        setenv("TZ", "CST-8", 1);
        tzset();
    }
    s_req_mux = xSemaphoreCreateMutex();
    s_info_mux = xSemaphoreCreateMutex();
    s_evt_mux = xSemaphoreCreateMutex();
    s_pause_mux = xSemaphoreCreateMutex();
    s_q = xQueueCreate(QUEUE_LEN, sizeof(ev_t));
    if (!s_req_mux || !s_info_mux || !s_evt_mux || !s_pause_mux || !s_q) return ESP_ERR_NO_MEM;
    s_task = xTaskCreateStaticPinnedToCore(lua_task, "lua", TASK_STACK,  // IDF 的栈深度以字节计
                                           NULL, TASK_PRIO, s_stack, &s_tcb, TASK_CORE);
    if (!s_task) return ESP_ERR_NO_MEM;
    esp_err_t err = button_subscribe(on_button, NULL);
    if (err != ESP_OK) ESP_LOGW(TAG, "按键订阅失败：%s", esp_err_to_name(err));
    err = status_subscribe(on_status, NULL);   // 急停后置「应用按键已暂停」
    if (err != ESP_OK) ESP_LOGW(TAG, "状态订阅失败：%s", esp_err_to_name(err));
    ESP_LOGI(TAG, "%s 运行时就绪", LUA_RELEASE);
    return ESP_OK;
}

esp_err_t lua_app_start(const char *id)
{
    if (!s_q) return ESP_ERR_INVALID_STATE;
    esp_err_t ret = ESP_FAIL;
    const esp_err_t err = run_req(REQ_START, id, NULL, 0, REQ_WAIT_MS, &ret, NULL);
    return err != ESP_OK ? err : ret;
}

esp_err_t lua_app_stop(void)
{
    if (!s_q) return ESP_OK;
    return run_req(REQ_STOP, NULL, NULL, 0, REQ_WAIT_MS, NULL, NULL);
}

const char *lua_app_running(void)
{
    return s_state != ST_STOPPED && s_run_id[0] ? s_run_id : NULL;
}

void lua_app_state_json(cJSON *o)
{
    static const char *const ST[] = {"stopped", "running", "error"};
    if (!s_info_mux) {
        cJSON_AddNullToObject(o, "running");
        cJSON_AddStringToObject(o, "state", "stopped");
        cJSON_AddNullToObject(o, "error");
        cJSON_AddNumberToObject(o, "mem", 0);
        cJSON_AddNumberToObject(o, "mem_max", LRT_MEM_MAX);
        cJSON_AddNumberToObject(o, "started_ms", 0);
        return;
    }
    xSemaphoreTake(s_info_mux, portMAX_DELAY);
    if (s_state != ST_STOPPED && s_run_id[0]) cJSON_AddStringToObject(o, "running", s_run_id);
    else cJSON_AddNullToObject(o, "running");
    cJSON_AddStringToObject(o, "state", ST[s_state]);
    if (s_err[0]) cJSON_AddStringToObject(o, "error", s_err);
    else cJSON_AddNullToObject(o, "error");
    cJSON_AddNumberToObject(o, "mem", s_state != ST_STOPPED ? (double)s_app.mem : 0);
    cJSON_AddNumberToObject(o, "mem_max", LRT_MEM_MAX);
    cJSON_AddNumberToObject(o, "started_ms", s_state != ST_STOPPED ? s_started_ms : 0);
    xSemaphoreGive(s_info_mux);
}

esp_err_t lua_eval(const char *code, uint32_t timeout_ms, cJSON **out)
{
    if (!out) return ESP_ERR_INVALID_ARG;
    *out = NULL;
    if (!code) return ESP_ERR_INVALID_ARG;
    if (!s_q) return ESP_ERR_INVALID_STATE;
    const uint32_t lim = timeout_ms == 0 ? EVAL_DEF_MS : timeout_ms > EVAL_MAX_MS ? EVAL_MAX_MS : timeout_ms;
    const esp_err_t err = run_req(REQ_EVAL, NULL, code, timeout_ms, lim + REQ_WAIT_EVAL_EXTRA_MS, NULL, out);
    if (err != ESP_OK) return err;
    return *out ? ESP_OK : ESP_ERR_NO_MEM;
}

esp_err_t lua_app_message(const char *json)
{
    if (!s_q || s_state == ST_STOPPED) return ESP_ERR_INVALID_STATE;
    if (!json) return ESP_ERR_INVALID_ARG;
    // 送不到的消息不入队，直接报：error 态的应用不跑回调；没注册 app.on_message 的收不了
    if (s_state == ST_ERROR) return ESP_FAIL;
    if (!s_has_msg) return ESP_ERR_NOT_SUPPORTED;
    char *copy = strdup(json);
    if (!copy) return ESP_ERR_NO_MEM;
    ev_t ev = {.kind = EV_MSG, .json = copy};
    if (xQueueSend(s_q, &ev, pdMS_TO_TICKS(100)) != pdTRUE) {
        free(copy);
        return ESP_ERR_TIMEOUT;
    }
    return ESP_OK;
}
