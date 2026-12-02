// stick_lua 内部：应用上下文、各绑定模块的入口。只在本组件里用。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "lua.h"
#include "lauxlib.h"
#include "cJSON.h"

#define LRT_MEM_MAX      (2 * 1024 * 1024)  // 每个应用的 Lua 内存上限
#define LRT_MAX_TIMERS   32
#define LRT_ID_MAX       24
#define LRT_FILE_MAX     (64 * 1024)        // fs / kv 单个文件上限
#define LRT_SCRIPT_MAX   (256 * 1024)       // 单个 .lua 文件上限
#define LRT_IMAGE_MAX    (1024 * 1024)      // 单张图片上限
#define LRT_EMIT_MAX     4096               // app.emit 单条 JSON 上限

#define LRT_LIMIT_TOP_MS 1000
#define LRT_LIMIT_CB_MS  200

typedef struct {
    bool     used;
    uint32_t id;
    int64_t  due_us;
    uint32_t period_ms;   // 0 = 一次性
    int      ref;
} lrt_timer_t;

typedef struct lrt_app {
    lua_State *L;
    bool   temp;                    // eval 用的临时状态：只有 sys log json
    char   id[LRT_ID_MAX + 1];
    char   tag[LRT_ID_MAX + 8];     // "app:<id>"
    bool   perm_hid;
    size_t mem, mem_max;            // 已用 / 上限（含图片缓冲）
    int    ref_button, ref_msg, ref_stop;
    lrt_timer_t timers[LRT_MAX_TIMERS];
    uint32_t timer_seq;
    int    ui_objs_ref, ui_root_ref;
    volatile uint32_t ui_dead;      // 删除回调计数，>0 时要清对象表
    cJSON *kv;                      // kv.json 缓存（懒加载）
} lrt_app_t;

static inline lrt_app_t *lrt_app(lua_State *L) { return *(lrt_app_t **)lua_getextraspace(L); }

// ---- lua_rt.c ----
// 写应用日志（level 'I' 'W' 'E'）；eval 期间同时收进 prints
void lrt_log(lrt_app_t *a, char level, const char *msg);
// app.emit：data 的所有权交给事件环
void lrt_emit(lrt_app_t *a, char *json);
// 读整个文件到 malloc 的缓冲（末尾补 \0）；不抛错。返回 0 成功，-1 不存在，-2 太大，-3 读失败
int lrt_read_file(const char *path, size_t max, char **out, size_t *len);
// 加载 Lua 文件（只认文本块）为函数压栈；失败压错误信息，返回 Lua 状态码
int lrt_load_script(lua_State *L, const char *path, const char *chunkname);
// 文件名检查：1–64 字节，不含 / \，不以 . 开头
bool lrt_name_ok(const char *name);
// app.on_message 登记或撤掉之后调：记下当前应用有没有消息处理函数（HTTP 线程据此回 no_handler）
void lrt_msg_handler_note(lrt_app_t *a);

// ---- lua_json.c ----
// Lua 值 → cJSON。describe=false：遇到函数等抛不出的值返回 NULL 并把原因写进 err；
// describe=true：函数、userdata 等转成描述字符串，不会失败（只在内存不够时 NULL）。不抛 Lua 错误。
cJSON *lrt_to_json(lua_State *L, int idx, bool describe, char *err, size_t errlen);
// cJSON → Lua 值压栈（null → json.null）；可能抛内存错误
void lrt_push_json(lua_State *L, const cJSON *j);
void lrt_open_json(lua_State *L);

// ---- lua_sys.c ----
void lrt_open_sys(lua_State *L);       // sys log print
void lrt_open_app(lua_State *L);       // timer button app kv fs require
void lrt_timers_cancel(lrt_app_t *a);
// 下一个到期定时器距今的微秒数；没有返回 -1
int64_t lrt_timers_next_us(lrt_app_t *a, int64_t now);

// ---- lua_hid.c ----
void lrt_open_hid(lua_State *L);

// ---- lua_sd.c ----
void lrt_open_sd(lua_State *L);
// 应用卡目录里的名字（可带子目录，不以 / 开头，≤ 96 字节）→ 完整路径 /sd/stick/data/<id>/<name>；
// allow_empty 时空名字 = 目录本身。不合规矩返回 false
bool lrt_sd_path(const lrt_app_t *a, const char *name, bool allow_empty, char *out, size_t len);

// ---- lua_ui.c ----
void lrt_open_ui(lua_State *L);
void lrt_open_monitor(lua_State *L);   // monitor（监视页状态）
void lrt_monitor_teardown(void);        // 应用停止：清掉它设的监视页状态
// 停应用前：删掉应用区全部对象（持 display_lock），对象 userdata 全部失效
void lrt_ui_teardown(lrt_app_t *a);
