// 日志环形缓冲（PSRAM）与崩溃转储（docs/interfaces.md 第 4 节 /v1/logs、/v1/crash）
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "esp_heap_caps.h"
#include "esp_flash.h"
#include "esp_core_dump.h"
#include "stick_net.h"
#include "stick_log.h"

#define LINE_MAX_LEN 240

static char s_boot_id[9];  // 每次开机随机，主机靠它认出重启
#define DEFAULT_RING (64 * 1024)

// 记录：头 + 正文，按字节环形存放（可跨环尾）
typedef struct __attribute__((packed)) {
    uint32_t seq;
    uint32_t ms;
    uint16_t len;
} rec_t;

static uint8_t *s_ring;
static size_t s_size, s_head, s_tail, s_used;  // head 写位置，tail 最老一条，used 已用字节
static uint32_t s_next_seq, s_oldest_seq;
static SemaphoreHandle_t s_lock;
static vprintf_like_t s_orig;
static char s_partial[LINE_MAX_LEN + 1];
static size_t s_partial_len;
static bool s_partial_cut;  // 本行超长、丢了字节
static volatile TaskHandle_t s_in_hook;  // 防递归

static volatile log_line_fn s_on_line;

uint32_t log_next_seq(void) { return s_next_seq; }
const char *log_boot_id(void) { return s_boot_id; }
void log_set_on_line(log_line_fn fn) { s_on_line = fn; }

static void ring_write(size_t off, const void *src, size_t n)
{
    size_t first = s_size - off < n ? s_size - off : n;
    memcpy(s_ring + off, src, first);
    if (n > first) memcpy(s_ring, (const uint8_t *)src + first, n - first);
}

static void ring_read(size_t off, void *dst, size_t n)
{
    size_t first = s_size - off < n ? s_size - off : n;
    memcpy(dst, s_ring + off, first);
    if (n > first) memcpy((uint8_t *)dst + first, s_ring, n - first);
}

static void drop_oldest(void)
{
    rec_t r;
    ring_read(s_tail, &r, sizeof(r));
    size_t sz = sizeof(r) + r.len;
    s_tail = (s_tail + sz) % s_size;
    s_used -= sz;
    s_oldest_seq++;
}

static void ring_push(const char *text, size_t len)
{
    if (len > LINE_MAX_LEN) len = LINE_MAX_LEN;
    size_t need = sizeof(rec_t) + len;
    while (s_size - s_used < need) drop_oldest();
    rec_t r = {.seq = s_next_seq, .ms = (uint32_t)(esp_timer_get_time() / 1000), .len = (uint16_t)len};
    if (s_used == 0) s_oldest_seq = s_next_seq;
    ring_write(s_head, &r, sizeof(r));
    ring_write((s_head + sizeof(r)) % s_size, text, len);
    s_head = (s_head + need) % s_size;
    s_used += need;
    s_next_seq++;
}

// 去掉末尾不完整的 UTF-8 字符，返回新长度（截断落在多字节字符中间，/v1/logs 就不是合法 UTF-8）
static size_t utf8_trim(const char *s, size_t len)
{
    size_t i = len, k = 0;
    while (i > 0 && k < 3 && ((unsigned char)s[i - 1] & 0xC0) == 0x80) { i--; k++; }
    if (i == 0) return 0;
    unsigned char lead = (unsigned char)s[i - 1];
    if (lead < 0x80) return i;                    // 前面是 ASCII：多出来的续字节去掉
    if ((lead & 0xC0) == 0x80) return i - 1;      // 续字节太多：去掉
    size_t need = lead >= 0xF0 ? 4 : lead >= 0xE0 ? 3 : 2;
    return k + 1 == need ? len : i - 1;           // 不完整：整个字符去掉
}

// 提交一行：超长的截到字符边界并加「…」
static void commit_line(void)
{
    size_t n = s_partial_len;
    if (s_partial_cut) {
        n = utf8_trim(s_partial, n > LINE_MAX_LEN - 3 ? LINE_MAX_LEN - 3 : n);
        memcpy(s_partial + n, "\xE2\x80\xA6", 3);  // ...
        n += 3;
    } else {
        n = utf8_trim(s_partial, n);
    }
    if (n) {
        ring_push(s_partial, n);
        log_line_fn fn = s_on_line;
        if (fn) fn(s_partial, n);
    }
    s_partial_len = 0;
    s_partial_cut = false;
}

// 去颜色码（ESC [ ... 字母）并按行提交
static void feed(const char *s)
{
    for (; *s; s++) {
        char c = *s;
        if (c == '\x1b') {
            if (s[1] == '[') {
                s += 2;
                while (*s && !((*s >= 'A' && *s <= 'Z') || (*s >= 'a' && *s <= 'z'))) s++;
                if (!*s) return;
            }
            continue;
        }
        if (c == '\r') continue;
        if (c == '\n') {
            if (s_partial_len) commit_line();
            continue;
        }
        if (s_partial_len < LINE_MAX_LEN) s_partial[s_partial_len++] = c;
        else s_partial_cut = true;
    }
}

static int hook(const char *fmt, va_list ap)
{
    va_list ap2;
    va_copy(ap2, ap);
    int ret = s_orig ? s_orig(fmt, ap) : vprintf(fmt, ap);
    TaskHandle_t me = xTaskGetCurrentTaskHandle();
    if (s_ring && s_in_hook != me && !xPortInIsrContext() && xPortCanYield()) {
        char buf[LINE_MAX_LEN + 8];
        int full = vsnprintf(buf, sizeof(buf), fmt, ap2);
        bool cut = full >= (int)sizeof(buf);
        // 截断时格式末尾的换行也丢了，补上，免得和下一行粘在一起
        size_t fl = strlen(fmt);
        bool lost_nl = cut && fl && fmt[fl - 1] == '\n';
        if (xSemaphoreTake(s_lock, pdMS_TO_TICKS(20)) == pdTRUE) {
            s_in_hook = me;
            feed(buf);
            if (cut) s_partial_cut = true;
            if (lost_nl) feed("\n");
            s_in_hook = NULL;
            xSemaphoreGive(s_lock);
        }
    }
    va_end(ap2);
    return ret;
}

esp_err_t log_init(size_t ring_bytes)
{
    if (s_ring) return ESP_OK;
    s_size = ring_bytes ? ring_bytes : DEFAULT_RING;
    s_ring = heap_caps_malloc(s_size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_ring) s_ring = malloc(s_size);
    s_lock = xSemaphoreCreateMutex();
    if (!s_ring || !s_lock) return ESP_ERR_NO_MEM;
    snprintf(s_boot_id, sizeof(s_boot_id), "%08lx", (unsigned long)esp_random());
    s_orig = esp_log_set_vprintf(hook);
    return ESP_OK;
}

// ---------------- /v1/logs ----------------

typedef struct {
    uint32_t seq, ms;
    uint16_t len;
    char text[LINE_MAX_LEN];
} line_t;

// 把 since 起的最多 max 行复制出来（持锁时间只花在 memcpy 上）
static int collect(uint32_t since, bool has_since, int max, line_t *out, uint32_t *next, uint32_t *dropped)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *dropped = 0;
    int count = 0;
    uint32_t start;
    if (!has_since) start = s_next_seq - s_oldest_seq > (uint32_t)max ? s_next_seq - max : s_oldest_seq;
    else if (since < s_oldest_seq) { *dropped = s_oldest_seq - since; start = s_oldest_seq; }
    else start = since > s_next_seq ? s_next_seq : since;
    size_t pos = s_tail;
    for (uint32_t seq = s_oldest_seq; s_used && seq < s_next_seq && count < max; seq++) {
        rec_t r;
        ring_read(pos, &r, sizeof(r));
        if (r.seq >= start) {
            out[count].seq = r.seq;
            out[count].ms = r.ms;
            out[count].len = r.len;
            ring_read((pos + sizeof(r)) % s_size, out[count].text, r.len);
            count++;
        }
        pos = (pos + sizeof(r) + r.len) % s_size;
    }
    *next = count ? out[count - 1].seq + 1 : start;
    xSemaphoreGive(s_lock);
    return count;
}

size_t log_copy(uint32_t since, char *buf, size_t cap, uint32_t *next, uint32_t *dropped)
{
    size_t out = 0;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *dropped = since < s_oldest_seq && s_used ? s_oldest_seq - since : 0;
    uint32_t seq = s_oldest_seq;
    size_t pos = s_tail;
    uint32_t nx = since < s_oldest_seq ? s_oldest_seq : since;
    for (; s_used && seq < s_next_seq; seq++) {
        rec_t r;
        ring_read(pos, &r, sizeof(r));
        if (r.seq >= nx) {
            if (out + r.len + 1 > cap) break;   // 整行放不下：留到下次
            ring_read((pos + sizeof(r)) % s_size, buf + out, r.len);
            out += r.len;
            buf[out++] = '\n';
            nx = r.seq + 1;
        }
        pos = (pos + sizeof(r) + r.len) % s_size;
    }
    if (!s_used) nx = s_next_seq;
    *next = nx;
    xSemaphoreGive(s_lock);
    return out;
}

// JSON 字符串转义追加
static size_t esc_append(char *dst, size_t pos, size_t cap, const char *s, size_t len)
{
    for (size_t i = 0; i < len && pos + 8 < cap; i++) {
        unsigned char c = (unsigned char)s[i];
        if (c == '"' || c == '\\') { dst[pos++] = '\\'; dst[pos++] = c; }
        else if (c == '\t') { dst[pos++] = '\\'; dst[pos++] = 't'; }
        else if (c < 0x20) pos += snprintf(dst + pos, cap - pos, "\\u%04x", c);
        else dst[pos++] = c;
    }
    return pos;
}

static esp_err_t h_logs(httpd_req_t *req)
{
    char q[64] = {0}, v[16];
    uint32_t since = 0;
    bool has_since = false;
    int max = 200;
    if (httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK) {
        if (httpd_query_key_value(q, "since", v, sizeof(v)) == ESP_OK) { since = strtoul(v, NULL, 10); has_since = true; }
        if (httpd_query_key_value(q, "max", v, sizeof(v)) == ESP_OK) max = atoi(v);
    }
    if (max <= 0) max = 200;
    if (max > 500) max = 500;
    line_t *lines = heap_caps_malloc(sizeof(line_t) * max, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!lines) lines = malloc(sizeof(line_t) * max);
    if (!lines) return net_reply_error(req, 500, "no_memory", "");
    uint32_t next, dropped;
    int n = collect(since, has_since, max, lines, &next, &dropped);

    httpd_resp_set_type(req, "application/json");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    char *chunk = malloc(2048);
    if (!chunk) { free(lines); return net_reply_error(req, 500, "no_memory", ""); }
    size_t pos = snprintf(chunk, 2048, "{\"ok\":true,\"boot\":\"%s\",\"next\":%lu,\"dropped\":%lu,\"lines\":[",
                          s_boot_id, (unsigned long)next, (unsigned long)dropped);
    esp_err_t err = ESP_OK;
    for (int i = 0; i < n && err == ESP_OK; i++) {
        if (pos > 2048 - (LINE_MAX_LEN * 6 + 64)) {
            err = httpd_resp_send_chunk(req, chunk, pos);
            pos = 0;
        }
        pos += snprintf(chunk + pos, 2048 - pos, "%s{\"seq\":%lu,\"ms\":%lu,\"text\":\"", i ? "," : "",
                        (unsigned long)lines[i].seq, (unsigned long)lines[i].ms);
        pos = esc_append(chunk, pos, 2048, lines[i].text, lines[i].len);
        chunk[pos++] = '"';
        chunk[pos++] = '}';
    }
    if (err == ESP_OK) {
        pos += snprintf(chunk + pos, 2048 - pos, "]}");
        err = httpd_resp_send_chunk(req, chunk, pos);
    }
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, NULL, 0);
    free(chunk);
    free(lines);
    return err;
}

// ---------------- /v1/crash ----------------

static esp_err_t h_crash_get(httpd_req_t *req)
{
    size_t addr = 0, size = 0;
    if (esp_core_dump_image_get(&addr, &size) != ESP_OK || size == 0) {
        return net_reply_error(req, 404, "no_crash", "没有崩溃转储");
    }
    uint8_t *buf = malloc(4096);
    if (!buf) return net_reply_error(req, 500, "no_memory", "");
    httpd_resp_set_type(req, "application/octet-stream");
    httpd_resp_set_hdr(req, "Content-Disposition", "attachment; filename=core.elf");
    esp_err_t err = ESP_OK;
    for (size_t off = 0; off < size && err == ESP_OK; off += 4096) {
        size_t n = size - off > 4096 ? 4096 : size - off;
        err = esp_flash_read(NULL, buf, addr + off, n);
        if (err == ESP_OK) err = httpd_resp_send_chunk(req, (const char *)buf, n);
    }
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, NULL, 0);
    free(buf);
    return err;
}

static esp_err_t h_crash_del(httpd_req_t *req)
{
    esp_err_t err = esp_core_dump_image_erase();
    if (err != ESP_OK && err != ESP_ERR_NOT_FOUND) return net_reply_error(req, 500, "erase", esp_err_to_name(err));
    return net_reply_ok(req);
}

static void info_fn(cJSON *root)
{
    cJSON *o = cJSON_AddObjectToObject(root, "crash");
    size_t addr = 0, size = 0;
    if (esp_core_dump_image_get(&addr, &size) != ESP_OK || size == 0) {
        cJSON_AddBoolToObject(o, "present", false);
        return;
    }
    cJSON_AddBoolToObject(o, "present", true);
    cJSON_AddNumberToObject(o, "size", size);
    esp_core_dump_summary_t *sum = calloc(1, sizeof(*sum));
    if (sum && esp_core_dump_get_summary(sum) == ESP_OK) {
        char pc[12];
        cJSON_AddStringToObject(o, "task", sum->exc_task);
        snprintf(pc, sizeof(pc), "0x%08lx", (unsigned long)sum->exc_pc);
        cJSON_AddStringToObject(o, "pc", pc);
        cJSON *bt = cJSON_AddArrayToObject(o, "backtrace");
        for (uint32_t i = 0; i < sum->exc_bt_info.depth && i < 16; i++) {
            snprintf(pc, sizeof(pc), "0x%08lx", (unsigned long)sum->exc_bt_info.bt[i]);
            cJSON_AddItemToArray(bt, cJSON_CreateString(pc));
        }
        cJSON_AddBoolToObject(o, "backtrace_corrupted", sum->exc_bt_info.corrupted);
        char b[17];
        strncpy(b, (const char *)sum->app_elf_sha256, 16);
        b[16] = 0;
        cJSON_AddStringToObject(o, "build", b);
    }
    free(sum);
}

esp_err_t log_start_http(void)
{
    esp_err_t err = net_route(HTTP_GET, "/v1/logs", NET_AUTH_HMAC, h_logs);
    if (err != ESP_OK) return err;
    net_route(HTTP_GET, "/v1/crash", NET_AUTH_HMAC, h_crash_get);
    net_route(HTTP_DELETE, "/v1/crash", NET_AUTH_HMAC, h_crash_del);
    return net_info_add(info_fn);
}
