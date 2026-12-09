// 卡上的时间线播放：整文件校验后边读边送进 HID 队列（docs/interfaces.md 第 9 节「卡上的时间线与应用素材」）。
// 播放任务栈在 PSRAM（只读卡、不写 flash）；读卡每次只短暂持卡锁，黑匣子与 /v1/sd 可以插进来。
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include "esp_heap_caps.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "stick_board.h"
#include "stick_hid.h"
#include "stick_net.h"
#include "stick_sd.h"
#include "sd_priv.h"

static const char *TAG = "sdplay";

#define REC          HID_TL_REC_SIZE
#define READ_RECS    4096                 // 一次读这么多条（24 KB）
#define BUF_RECS     (2 * READ_RECS)      // 缓冲（PSRAM 48 KB）
#define BATCH_RECS   512                  // 一次交给 HID 的上限
#define TICK_MS      20
#define BATCH_RING   32
#define DEFAULT_TAG  "sdplay"
#define CHECK_RECS   10922                // 校验一次读这么多条（64 KB 内，临时借 PSRAM；借不到用播放缓冲）
#define HTTP_WAIT_MS 1000                 // 经 HTTP 开播最多等校验这么久，过了先回 checking（HTTP 只有一个任务）

typedef enum { P_IDLE, P_CHECKING, P_PLAYING, P_DONE, P_STOPPED } pstate_t;
static const char *const STATE_NAME[] = {"idle", "checking", "playing", "done", "stopped"};

static SemaphoreHandle_t s_mx;            // 保护下面的状态
static SemaphoreHandle_t s_checked;       // 校验完成（给等结果的开播方）
static TaskHandle_t s_task;
static uint8_t *s_buf;

static pstate_t s_state = P_IDLE;
static char s_path[SD_PATH_MAX + 1];
static bool s_app;
static char s_tag[HID_TAG_MAX + 1];
// sent：已交给 HID 队列的条数（入队，不等于已执行）；done：本次实际执行完的条数
// （stick_hid 带 mark 的执行计数 − 开播时的基数 s_exec0，不超过 records；被清掉、没执行的不算，同来源别处发的也不算）
static uint32_t s_records, s_sent, s_done, s_duration;
static uint32_t s_exec0;
static uint32_t s_size;
static int64_t s_start_us, s_end_us;
static const char *s_why;
static char s_msg[96];
static volatile bool s_stop_req;

static struct { uint32_t seq, cum; } s_batches[BATCH_RING];
static int s_nb;

#define MX_LOCK()   xSemaphoreTake(s_mx, portMAX_DELAY)
#define MX_UNLOCK() xSemaphoreGive(s_mx)

static hid_src_t src_of(bool app) { return app ? HID_SRC_APP : HID_SRC_NET; }

static void full_path(char *out, size_t len) { snprintf(out, len, "%s%s", BOARD_SD_ROOT, s_path); }

static bool is_frame_op(uint8_t op) { return op != 0 && op != 9; }   // NOP、ABS_X 不发帧

// 持 s_mx 调用
static void finish_locked(pstate_t st, const char *why, const char *msg)
{
    s_state = st;
    s_why = why;
    snprintf(s_msg, sizeof(s_msg), "%s", msg ? msg : "");
    s_end_us = esp_timer_get_time();
}

static void set_err(sd_err_t *e, int status, const char *code, const char *msg)
{
    if (!e) return;
    e->status = status;
    e->code = code;
    snprintf(e->message, sizeof(e->message), "%s", msg);
}

// ---------------- 校验（播放任务里） ----------------

// 播放 / 校验期间开着的文件（只在持卡锁时碰）：每块都重开再 seek 时，16 MB 读卡只有约 1.9 MB/s。
// 卡层卸载前调 play_drop_file 关掉它；一次播放结束（done_file）也关。
static FILE *s_f;
static uint32_t s_f_pos;                  // s_f 当前在第几条

void play_drop_file(void)
{
    if (s_f) fclose(s_f);
    s_f = NULL;
}

static void done_file(void)
{
    if (sd_acquire_wait(UINT32_MAX) == SD_OK) {
        play_drop_file();
        sd_release();
    } else {
        s_f = NULL;    // 没挂着：卸载时已经关过
    }
}

// 读 [off, off + n) 条；返回读到的条数，-1 = 读卡出错或卡不在，-2 = 卡被占着（稍后再试），
// -3 = 文件被删或大小变了（开着的旧句柄读被删的文件会报错，这时不当读卡出错、不卸载卡）。
// check_size：读满后在同一次持锁里再 stat 一次，大小变了或文件没了回 -3（播放时用：旧句柄读被删 / 改过的
// 文件不一定报错）；stat 本身出别的错算「这次没查到」，数据照用，下一块再查。卡被占着整体回 -2，不当文件变了。
// 只有 errno 是真 I/O 错（sd_is_io_errno）才卸载卡；内存不够、打开的文件太多等只停这次播放。
static int read_recs(uint32_t off_rec, uint8_t *dst, int n, bool check_size)
{
    const sd_state_t st = sd_acquire_wait(200);
    if (st == SD_BUSY) return -2;
    if (st != SD_OK) return -4;
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    full_path(full, sizeof(full));
    if (!s_f) {
        s_f = fopen(full, "rb");
        s_f_pos = 0;
        if (!s_f) {
            const int e = errno;
            const int got = e == ENOENT ? -3 : -1;   // 文件没了
            if (sd_is_io_errno(e)) sd_io_failed();
            sd_release();
            return got;
        }
    }
    int got = -1, rerr = 0;
    errno = 0;
    if (s_f_pos == off_rec || fseek(s_f, (long)off_rec * REC, SEEK_SET) == 0) {
        size_t r = fread(dst, REC, (size_t)n, s_f);
        got = ferror(s_f) ? -1 : (int)r;
        s_f_pos = off_rec + (uint32_t)(got > 0 ? got : 0);
    }
    if (got != n) rerr = errno;
    struct stat fst;
    if (got != n) {   // 读不满或出错：先看文件是不是被删 / 改了
        errno = 0;
        const int sr = stat(full, &fst);
        const int serr = sr != 0 ? errno : 0;
        play_drop_file();
        if ((sr != 0 && serr == ENOENT) || (sr == 0 && (uint32_t)fst.st_size != s_size)) got = -3;
        else got = -1;   // 文件没变却读不满：按读卡出错（停播）；真 I/O 错才卸载
        if (got == -1 && (sd_is_io_errno(rerr) || sd_is_io_errno(serr))) sd_io_failed();
    } else if (check_size) {
        errno = 0;
        if (stat(full, &fst) == 0) {
            if ((uint32_t)fst.st_size != s_size) got = -3;
        } else if (errno == ENOENT) {
            got = -3;
        }
        if (got == -3) play_drop_file();
    }
    sd_release();
    return got;
}

#define READ_FAILED(g) ((g) == -1 || (g) == -3 || (g) == -4)

static void do_check(void)
{
    const uint32_t total = s_records;
    uint64_t dur = 0;
    const char *why = NULL;
    char msg[96] = "";
    int chunk = CHECK_RECS;
    uint8_t *buf = total > READ_RECS ? heap_caps_malloc(CHECK_RECS * REC, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) : NULL;
    if (!buf) {
        buf = s_buf;
        chunk = READ_RECS;
    }
    int64_t t_read = 0, t_chk = 0;
    for (uint32_t off = 0; off < total && !why;) {
        int want = (int)(total - off < (uint32_t)chunk ? total - off : (uint32_t)chunk);
        const int64_t t0 = esp_timer_get_time();
        int got = read_recs(off, buf, want, false);
        const int64_t t1 = esp_timer_get_time();
        t_read += t1 - t0;
        if (got == -2) {   // 卡被占着：稍后再读
            vTaskDelay(pdMS_TO_TICKS(TICK_MS));
            if (s_stop_req) why = "stop";
            continue;
        }
        if (got != want) {
            why = got == -3 ? "file_changed" : "sd_read";
            snprintf(msg, sizeof(msg), got == -3 ? "文件被删或大小变了" : "读卡出错");
            break;
        }
        for (int i = 0; i < got; i++) {
            const uint8_t *r = buf + i * REC;
            if (r[2] == 0 && (r[3] | r[4] | r[5]) == 0) {   // NOP 快路径（dt 仍要查）
                const uint32_t ndt = r[0] | (r[1] << 8);
                if (ndt <= HID_TL_DT_MAX) {
                    dur += ndt;
                    continue;
                }
            }
            const char *bad = hid_timeline_check(r);
            if (bad) {
                why = "bad_action";
                snprintf(msg, sizeof(msg), "第 %lu 条记录：%s", (unsigned long)(off + i + 1), bad);
                break;
            }
            uint32_t dt = r[0] | (r[1] << 8);
            if (is_frame_op(r[2]) && dt < 4) dt = 4;
            if (r[2] == 7) dt += 8;
            dur += dt;
        }
        off += (uint32_t)got;
        t_chk += esp_timer_get_time() - t1;
        if (s_stop_req) why = "stop";
    }
    if (buf != s_buf) heap_caps_free(buf);
    ESP_LOGI(TAG, "%s 校验 %lu 条：读卡 %lld ms，校验 %lld ms", s_path, (unsigned long)total,
             t_read / 1000, t_chk / 1000);
    MX_LOCK();
    if (why) {
        finish_locked(P_STOPPED, why, msg);
    } else {
        s_duration = dur > UINT32_MAX ? UINT32_MAX : (uint32_t)dur;
        s_state = P_PLAYING;
        s_start_us = esp_timer_get_time();
    }
    MX_UNLOCK();
    xSemaphoreGive(s_checked);
    if (why) ESP_LOGW(TAG, "%s 不播：%s %s", s_path, why, msg);
}

// ---------------- 送料（播放任务里） ----------------

// 本次播放实际执行了几条：带 mark 的执行计数 − 开播基数。播放交的批次都带 mark（hid_submit_timeline_mark），
// 同来源别处发的不带，不算进来；同一时刻只有一个播放，封顶 records 只是保险
static uint32_t exec_done(void)
{
    const uint32_t n = hid_exec_mark_count() - s_exec0;
    return n < s_records ? n : s_records;
}

static void play(void)
{
    const hid_src_t src = src_of(s_app);
    const uint32_t flush0 = hid_flush_count(src);
    s_exec0 = hid_exec_mark_count();   // 第一批入队之前取
    uint32_t next_read = 0;   // 下一条要从卡上读的
    uint32_t processed = 0;   // 已执行完或已丢弃的条数（按 done_seq 算，只用来判断播完）
    int buf_n = 0, buf_pos = 0;
    s_nb = 0;
    ESP_LOGI(TAG, "开播 %s：%lu 条，约 %lu 秒（%s 来源）", s_path, (unsigned long)s_records,
             (unsigned long)(s_duration / 1000), s_app ? "应用" : "网络");
    const char *why = NULL;
    const char *msg = "";
    for (;;) {
        if (s_stop_req) {
            hid_cancel(src);
            why = "stop";
            break;
        }
        if (hid_flush_count(src) != flush0) {
            why = "flushed";
            msg = "HID 清了这个来源的队列（急停、租约到期、应用停止或 USB 断开）";
            break;
        }
        // 缓冲剩一半就预读
        if (buf_n - buf_pos < READ_RECS && next_read < s_records) {
            if (buf_pos) {
                memmove(s_buf, s_buf + buf_pos * REC, (size_t)(buf_n - buf_pos) * REC);
                buf_n -= buf_pos;
                buf_pos = 0;
            }
            int room = BUF_RECS - buf_n;
            int want = (int)(s_records - next_read < (uint32_t)room ? s_records - next_read : (uint32_t)room);
            if (want > READ_RECS) want = READ_RECS;
            // 读与查大小在同一次持锁里；卡被占着（-2）就下个 tick 再读，手上的约 8 千条照常送
            int got = read_recs(next_read, s_buf + buf_n * REC, want, true);
            if (got >= 0 && got != want) got = -1;
            if (READ_FAILED(got)) {
                hid_cancel(src);
                why = got == -3 ? "file_changed" : "sd_read";
                msg = got == -3 ? "文件被删或大小变了" : "读卡出错";
                break;
            }
            if (got > 0) {
                buf_n += got;
                next_read += (uint32_t)got;
            }
        }
        // 队列有空就交
        while (buf_pos < buf_n) {
            int n = buf_n - buf_pos;
            if (n > BATCH_RECS) n = BATCH_RECS;
            if (hid_queue_free() < (size_t)n) break;
            uint32_t seq = 0;
            size_t bad = 0;
            esp_err_t err = hid_submit_timeline_mark(s_buf + buf_pos * REC, (size_t)n, src, s_tag, &seq, &bad);
            if (err == ESP_ERR_NO_MEM) break;   // 别的来源刚塞进来，下次再交
            if (err != ESP_OK) {
                hid_cancel(src);
                why = err == ESP_ERR_INVALID_ARG ? "file_changed"
                      : err == ESP_ERR_NOT_FINISHED ? "not_mounted"
                      : err == ESP_ERR_NOT_SUPPORTED ? "wrong_usb_mode" : "locked";
                msg = err == ESP_ERR_INVALID_ARG ? "播放中文件内容变了"
                      : err == ESP_ERR_NOT_SUPPORTED ? "文件里的记录和 USB 模式不符（xinput 只放手柄，hid 只放键盘鼠标）" : "";
                break;
            }
            buf_pos += n;
            MX_LOCK();
            s_sent += (uint32_t)n;
            if (s_nb == BATCH_RING) {   // 最老的一批早执行完了，挪掉
                memmove(s_batches, s_batches + 1, sizeof(s_batches[0]) * (BATCH_RING - 1));
                s_nb--;
            }
            s_batches[s_nb].seq = seq;
            s_batches[s_nb].cum = s_sent;
            s_nb++;
            MX_UNLOCK();
        }
        if (why) break;
        // 执行进度。done_seq 先取：执行计数与 done_seq 在 stick_hid 同一次持锁里更新，后取的计数不会落后
        const uint32_t done_seq = hid_done_seq();
        const uint32_t done = exec_done();
        MX_LOCK();
        for (int i = 0; i < s_nb; i++)
            if (s_batches[i].seq <= done_seq) processed = s_batches[i].cum;
        s_done = done;
        const bool all = processed >= s_records;
        MX_UNLOCK();
        if (all) break;
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(TICK_MS));
    }
    // 停播时上面已 hid_cancel（或别处清过队列），被中止的项不会再计入；正常播完时全部已处理
    const uint32_t done = exec_done();
    MX_LOCK();
    s_done = done;
    if (why) finish_locked(P_STOPPED, why, msg);
    else finish_locked(P_DONE, NULL, NULL);
    const uint32_t sent = s_sent;
    MX_UNLOCK();
    if (why)
        ESP_LOGW(TAG, "停播 %s：%s（已执行 %lu / 入队 %lu / 共 %lu 条）", s_path, why, (unsigned long)done,
                 (unsigned long)sent, (unsigned long)s_records);
    else if (done < s_records)   // 有项执行失败（帧没发出去）
        ESP_LOGW(TAG, "播完 %s，但只执行了 %lu / %lu 条", s_path, (unsigned long)done, (unsigned long)s_records);
    else
        ESP_LOGI(TAG, "播完 %s（%lu 条）", s_path, (unsigned long)s_records);
}

static void task(void *arg)
{
    (void)arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        if (s_state != P_CHECKING) continue;
        do_check();
        if (s_state == P_PLAYING) play();
        done_file();
    }
}

// ---------------- 对外 ----------------

bool sd_play_start(const char *path, bool app, const char *tag, uint32_t wait_ms, uint32_t *records,
                   uint32_t *duration_ms, sd_err_t *err)
{
    if (records) *records = 0;
    if (duration_ms) *duration_ms = 0;
    if (!s_mx || !s_buf) {
        set_err(err, 503, "no_mem", "播放任务没起来");
        return false;
    }
    if (!sd_path_ok(path)) {
        set_err(err, 400, "bad_path", "路径不合规矩");
        return false;
    }
    if (tag && !hid_tag_valid(tag)) {
        set_err(err, 400, "bad_args", "tag 只许 1–32 个 [A-Za-z0-9_.:-]");
        return false;
    }
    const hid_src_t src = src_of(app);
    MX_LOCK();
    if (s_state == P_CHECKING || s_state == P_PLAYING) {
        MX_UNLOCK();
        char m[sizeof(s_path) + 16];
        snprintf(m, sizeof(m), "正在播 %s", s_path);
        set_err(err, 409, "busy", m);   // message 放不下时截断
        return false;
    }
    if (!hid_src_open(src)) {
        MX_UNLOCK();
        set_err(err, 403, "hid_locked", app ? "应用来源没开（要 hid 权限，或急停后按 BOOT 恢复）" : "网络来源没解锁或租约已到期：先解锁（命令行 stick hid-arm，MCP stick_hid_arm，接口 POST /v1/hid/arm）");
        return false;
    }
    if (!hid_mounted()) {
        MX_UNLOCK();
        set_err(err, 503, "not_mounted", "电脑没枚举（没插、挂起或 serial 模式）");
        return false;
    }
    sd_state_t st = app ? sd_acquire_wait(100) : sd_acquire();
    if (st != SD_OK) {
        MX_UNLOCK();
        set_err(err, 503, st == SD_BUSY ? "sd_busy" : "no_card", sd_state_text(st));
        return false;
    }
    char full[sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 1];
    snprintf(full, sizeof(full), "%s%s", BOARD_SD_ROOT, path);
    struct stat sst;
    const int sr = stat(full, &sst);
    sd_release();
    if (sr != 0) {
        MX_UNLOCK();
        set_err(err, 404, "not_found", "卡上没有这个文件");
        return false;
    }
    if (S_ISDIR(sst.st_mode)) {
        MX_UNLOCK();
        set_err(err, 409, "is_dir", "这是目录");
        return false;
    }
    const uint32_t size = (uint32_t)sst.st_size;
    if (size == 0 || size % REC || size > SD_PLAY_FILE_MAX) {
        MX_UNLOCK();
        char m[96];
        snprintf(m, sizeof(m), size > SD_PLAY_FILE_MAX ? "文件 %lu 字节，超过 16 MB"
                               : "文件 %lu 字节，要是 6 的倍数且不为 0", (unsigned long)size);
        set_err(err, 400, "bad_action", m);
        return false;
    }
    snprintf(s_path, sizeof(s_path), "%s", path);
    snprintf(s_tag, sizeof(s_tag), "%s", tag ? tag : DEFAULT_TAG);
    s_app = app;
    s_size = size;
    s_records = size / REC;
    s_sent = s_done = s_duration = 0;
    s_why = NULL;
    s_msg[0] = 0;
    s_start_us = s_end_us = esp_timer_get_time();
    s_stop_req = false;
    s_state = P_CHECKING;
    xSemaphoreTake(s_checked, 0);   // 清掉上一次没人取的结果
    MX_UNLOCK();
    xTaskNotifyGive(s_task);

    if (!wait_ms || xSemaphoreTake(s_checked, wait_ms == UINT32_MAX ? portMAX_DELAY : pdMS_TO_TICKS(wait_ms)) != pdTRUE)
        return true;   // 还在校验
    MX_LOCK();
    bool ok = s_state != P_STOPPED || s_why == NULL;
    if (!ok) {
        const bool bad = s_why && strcmp(s_why, "bad_action") == 0;
        set_err(err, bad ? 400 : 503, bad ? "bad_action" : s_why, s_msg[0] ? s_msg : s_why);
    } else {
        if (records) *records = s_records;
        if (duration_ms) *duration_ms = s_duration;
    }
    MX_UNLOCK();
    return ok;
}

void sd_play_stop(bool app_only)
{
    if (!s_mx) return;
    MX_LOCK();
    const bool active = s_state == P_CHECKING || s_state == P_PLAYING;
    if (active && (!app_only || s_app)) s_stop_req = true;
    MX_UNLOCK();
    if (s_task) xTaskNotifyGive(s_task);
}

void sd_play_get(sd_play_info_t *o)
{
    memset(o, 0, sizeof(*o));
    o->state = STATE_NAME[P_IDLE];
    if (!s_mx) return;
    MX_LOCK();
    o->state = STATE_NAME[s_state];
    if (s_state != P_IDLE) {
        snprintf(o->path, sizeof(o->path), "%s", s_path);
        snprintf(o->tag, sizeof(o->tag), "%s", s_tag);
        o->app = s_app;
        o->records = s_records;
        o->sent = s_sent;
        o->done = s_done;
        o->duration_ms = s_duration;
        const int64_t end = (s_state == P_DONE || s_state == P_STOPPED) ? s_end_us : esp_timer_get_time();
        o->elapsed_ms = s_state == P_CHECKING ? 0 : (uint32_t)((end - s_start_us) / 1000);
        o->why = s_why;
        snprintf(o->message, sizeof(o->message), "%s", s_msg);
    }
    MX_UNLOCK();
}

// ---------------- HTTP ----------------

static void info_json(cJSON *o, bool full)
{
    sd_play_info_t p;
    sd_play_get(&p);
    cJSON_AddStringToObject(o, "state", p.state);
    if (p.path[0]) cJSON_AddStringToObject(o, "path", p.path);
    else cJSON_AddNullToObject(o, "path");
    cJSON_AddNumberToObject(o, "done", p.done);
    cJSON_AddNumberToObject(o, "records", p.records);
    if (!full) return;
    if (p.path[0]) cJSON_AddStringToObject(o, "src", p.app ? "app" : "net");
    else cJSON_AddNullToObject(o, "src");
    if (p.path[0]) cJSON_AddStringToObject(o, "tag", p.tag);
    else cJSON_AddNullToObject(o, "tag");
    cJSON_AddNumberToObject(o, "sent", p.sent);
    cJSON_AddNumberToObject(o, "duration_ms", p.duration_ms);
    cJSON_AddNumberToObject(o, "elapsed_ms", p.elapsed_ms);
    if (p.why) cJSON_AddStringToObject(o, "why", p.why);
    else cJSON_AddNullToObject(o, "why");
    if (p.message[0]) cJSON_AddStringToObject(o, "message", p.message);
    else cJSON_AddNullToObject(o, "message");
}

void play_info(cJSON *root)
{
    cJSON *hid = cJSON_GetObjectItem(root, "hid");
    if (!cJSON_IsObject(hid)) return;
    cJSON *o = cJSON_AddObjectToObject(hid, "play");
    if (o) info_json(o, false);
}

static esp_err_t h_status(httpd_req_t *req)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    info_json(o, true);
    return net_reply_cjson(req, 200, o);
}

static esp_err_t h_start(httpd_req_t *req)
{
    char *body = NULL;
    size_t len = 0;
    if (net_body_read_all(req, 1024, &body, &len) != ESP_OK) return ESP_OK;   // 已回复
    cJSON *j = cJSON_ParseWithLength(body, len);
    free(body);
    const cJSON *jp = cJSON_GetObjectItem(j, "path");
    const cJSON *jt = cJSON_GetObjectItem(j, "tag");
    if (!cJSON_IsString(jp) || (jt && !cJSON_IsNull(jt) && !cJSON_IsString(jt))) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_args", "请求体要写 {\"path\":\"/卡上路径\",\"tag\":\"可省\"}");
    }
    char path[SD_PATH_MAX + 1], tag[HID_TAG_MAX + 2];
    snprintf(path, sizeof(path), "%s", jp->valuestring);
    const bool has_tag = cJSON_IsString(jt);
    if (has_tag) snprintf(tag, sizeof(tag), "%s", jt->valuestring);
    const bool path_long = strlen(jp->valuestring) > SD_PATH_MAX;
    cJSON_Delete(j);
    if (path_long) return net_reply_error(req, 400, "bad_path", "路径太长");
    uint32_t records = 0, dur = 0;
    sd_err_t e;
    if (!sd_play_start(path, false, has_tag ? tag : NULL, HTTP_WAIT_MS, &records, &dur, &e))
        return net_reply_error(req, e.status, e.code, e.message);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    sd_play_info_t pi;
    sd_play_get(&pi);
    if (strcmp(pi.state, "checking") == 0) {   // 大文件还没校验完：先回，主机查 GET 等它变成 playing / stopped
        cJSON_AddStringToObject(o, "state", "checking");
        cJSON_AddNumberToObject(o, "records", pi.records);
        return net_reply_cjson(req, 200, o);
    }
    cJSON_AddNumberToObject(o, "records", records);
    cJSON_AddNumberToObject(o, "duration_ms", dur);
    return net_reply_cjson(req, 200, o);
}

static esp_err_t h_stop(httpd_req_t *req)
{
    sd_play_stop(false);
    return net_reply_ok(req);
}

esp_err_t play_start(void)
{
    s_mx = xSemaphoreCreateMutex();
    s_checked = xSemaphoreCreateBinary();
    s_buf = heap_caps_malloc(BUF_RECS * REC, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_mx || !s_checked || !s_buf) return ESP_ERR_NO_MEM;
    if (xTaskCreatePinnedToCoreWithCaps(task, "sdplay", 4096, NULL, 3, &s_task, 0, MALLOC_CAP_SPIRAM) != pdPASS)
        return ESP_ERR_NO_MEM;
    esp_err_t err = net_route(HTTP_POST, "/v1/hid/play_file", NET_AUTH_HMAC, h_start);
    if (err == ESP_OK) err = net_route(HTTP_GET, "/v1/hid/play_file", NET_AUTH_HMAC, h_status);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid/play_file/stop", NET_AUTH_HMAC, h_stop);
    return err;
}
