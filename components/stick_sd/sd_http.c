// /v1/sd、/v1/sd/list（docs/interfaces.md 第 9 节「TF 卡」）。按块读写，每个请求 ≤ SD_CHUNK_MAX。
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "stick_board.h"
#include "stick_net.h"
#include "stick_sd.h"
#include "sd_priv.h"

static const char *TAG = "sd_http";

#define CHUNK      4096                         // 收发缓冲（内部内存，可 DMA）
#define FULL_MAX   (sizeof(BOARD_SD_ROOT) + SD_PATH_MAX + 2)
#define LIST_MAX   256
#define DEPTH_MAX  16
#define WALK_CAP   4096                         // 递归删除用的路径缓冲（PSRAM）
#define OFF_MAX    0x7fffffffULL                // newlib 的文件偏移是 32 位

// ---------------- 路径与参数 ----------------

bool sd_path_ok(const char *p)
{
    if (!p || p[0] != '/') return false;
    size_t n = strlen(p);
    if (n > SD_PATH_MAX) return false;
    if (strstr(p, "..") || strstr(p, "//")) return false;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x20 || c == 0x7f || strchr("\\:*?\"<>|", c)) return false;
        if (c == '.' && p[i - 1] == '/' && (p[i + 1] == '/' || p[i + 1] == 0)) return false;  // "." 段
    }
    return true;
}

static void path_full(const char *path, char *out, size_t len)
{
    snprintf(out, len, "%s%s", BOARD_SD_ROOT, path);
    size_t n = strlen(out);
    while (n > strlen(BOARD_SD_ROOT) && out[n - 1] == '/') out[--n] = 0;
}

static int hexval(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

// 取查询参数并做百分号解码；没有或太长返回 false
static bool query(httpd_req_t *req, const char *key, char *out, size_t len)
{
    char *q = malloc(2 * (CONFIG_HTTPD_MAX_URI_LEN + 1));
    if (!q) return false;
    char *raw = q + CONFIG_HTTPD_MAX_URI_LEN + 1;
    bool ok = httpd_req_get_url_query_str(req, q, CONFIG_HTTPD_MAX_URI_LEN + 1) == ESP_OK &&
              httpd_query_key_value(q, key, raw, CONFIG_HTTPD_MAX_URI_LEN + 1) == ESP_OK;
    size_t o = 0;
    for (const char *s = raw; ok && *s; s++) {
        if (o + 1 >= len) { ok = false; break; }
        if (*s == '%' && hexval(s[1]) >= 0 && hexval(s[2]) >= 0) {
            out[o++] = (char)(hexval(s[1]) * 16 + hexval(s[2]));
            s += 2;
        } else {
            out[o++] = *s == '+' ? ' ' : *s;
        }
    }
    if (ok) out[o] = 0;
    free(q);
    return ok;
}

// 无符号整数参数：没有返回 0 并 *present=false；格式错返回 -1
static int query_u64(httpd_req_t *req, const char *key, uint64_t *v, bool *present)
{
    char s[24];
    *present = false;
    if (!query(req, key, s, sizeof(s))) return 0;
    if (!s[0]) return -1;
    uint64_t x = 0;
    for (const char *p = s; *p; p++) {
        if (*p < '0' || *p > '9' || x > (UINT64_MAX - 9) / 10) return -1;
        x = x * 10 + (uint64_t)(*p - '0');
    }
    *v = x;
    *present = true;
    return 0;
}

static bool req_path(httpd_req_t *req, char *path, size_t len, bool required)
{
    if (!query(req, "path", path, len)) {
        if (!required) {
            strlcpy(path, "/", len);
            return true;
        }
        net_reply_error(req, 400, "bad_path", "缺少 path 或太长");
        return false;
    }
    if (!sd_path_ok(path)) {
        net_reply_error(req, 400, "bad_path", "path 要以 / 开头，≤ 160 字节，不含 ..、//、反斜杠与 : * ? \" < > |");
        return false;
    }
    return true;
}

// 拿卡；拿不到时已回 503
static bool need_card(httpd_req_t *req)
{
    sd_state_t st = sd_acquire();
    if (st == SD_OK) return true;
    net_reply_error(req, 503, "no_card", sd_state_text(st));
    return false;
}

static bool is_io_errno(int e)
{
    return e == EIO || e == ENODEV || e == ETIMEDOUT || e == ENXIO;
}

// 出错回复；I/O 错顺手卸载。调用时仍持锁，返回前释放。
static esp_err_t fail(httpd_req_t *req, int status, const char *code, const char *msg)
{
    if (!strcmp(code, "io_error")) sd_io_failed();
    sd_release();
    return net_reply_error(req, status, code, msg);
}

static esp_err_t mkdirs(const char *full)
{
    char p[FULL_MAX];
    if (strlcpy(p, full, sizeof(p)) >= sizeof(p)) return ESP_ERR_INVALID_SIZE;
    for (char *s = p + strlen(BOARD_SD_ROOT) + 1; ; s++) {
        if (*s == '/' || *s == 0) {
            char save = *s;
            *s = 0;
            struct stat st;
            if (stat(p, &st) != 0) {
                if (mkdir(p, 0775) != 0) return is_io_errno(errno) ? ESP_ERR_INVALID_RESPONSE : ESP_FAIL;
            } else if (!S_ISDIR(st.st_mode)) {
                return ESP_ERR_INVALID_STATE;  // 同名文件挡住了
            }
            *s = save;
            if (save == 0) break;
        }
    }
    return ESP_OK;
}

// ---------------- GET /v1/sd ----------------

static esp_err_t h_get(httpd_req_t *req)
{
    char path[SD_PATH_MAX + 1], full[FULL_MAX];
    if (!req_path(req, path, sizeof(path), true)) return ESP_OK;
    uint64_t off = 0, len = SD_CHUNK_MAX;
    bool has;
    if (query_u64(req, "offset", &off, &has) < 0) return net_reply_error(req, 400, "bad_args", "offset 要是非负整数");
    if (query_u64(req, "length", &len, &has) < 0) return net_reply_error(req, 400, "bad_args", "length 要是非负整数");
    if (!has || len > SD_CHUNK_MAX) len = SD_CHUNK_MAX;
    if (off > OFF_MAX) return net_reply_error(req, 400, "bad_offset", "单个文件只支持 2 GB 以内的位置");
    if (!need_card(req)) return ESP_OK;

    path_full(path, full, sizeof(full));
    struct stat st;
    if (stat(full, &st) != 0) {
        if (is_io_errno(errno)) return fail(req, 500, "io_error", "读卡出错");
        return fail(req, 404, "not_found", path);
    }
    if (S_ISDIR(st.st_mode)) return fail(req, 400, "is_dir", "是目录，用 /v1/sd/list");
    const uint64_t size = (uint64_t)st.st_size;
    if (off > size) return fail(req, 416, "bad_offset", "offset 超过文件大小");
    if (len > size - off) len = size - off;

    FILE *f = fopen(full, "rb");
    if (!f) return fail(req, 500, "io_error", "打不开文件");
    if (off && fseek(f, (long)off, SEEK_SET) != 0) {
        fclose(f);
        return fail(req, 500, "io_error", "定位失败");
    }
    char *buf = heap_caps_malloc(CHUNK, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    if (!buf) {
        fclose(f);
        return fail(req, 500, "no_memory", "");
    }
    httpd_resp_set_type(req, "application/octet-stream");
    char xs[24], xo[24];
    snprintf(xs, sizeof(xs), "%llu", (unsigned long long)size);
    snprintf(xo, sizeof(xo), "%llu", (unsigned long long)off);
    httpd_resp_set_hdr(req, "X-Size", xs);
    httpd_resp_set_hdr(req, "X-Offset", xo);

    esp_err_t err = ESP_OK;
    bool rd_err = false;
    uint64_t left = len;
    while (left > 0) {
        size_t want = left > CHUNK ? CHUNK : (size_t)left;
        size_t n = fread(buf, 1, want, f);
        if (n == 0) {
            rd_err = ferror(f) != 0;
            break;
        }
        left -= n;
        err = httpd_resp_send_chunk(req, buf, n);
        if (err != ESP_OK) break;
    }
    int saved = errno;
    fclose(f);
    heap_caps_free(buf);
    if (rd_err && is_io_errno(saved)) sd_io_failed();  // 已开始回复，只能断开；下次重挂
    sd_release();
    if (rd_err || left > 0) return ESP_FAIL;           // 少给了：断开连接，主机按 X-Size 发现不完整
    return err == ESP_OK ? httpd_resp_send_chunk(req, NULL, 0) : err;
}

// ---------------- PUT /v1/sd ----------------

static esp_err_t h_put(httpd_req_t *req)
{
    char path[SD_PATH_MAX + 1], full[FULL_MAX], tmp[FULL_MAX + 2];
    if (!req_path(req, path, sizeof(path), true)) return ESP_OK;
    if (!strcmp(path, "/") || path[strlen(path) - 1] == '/') return net_reply_error(req, 400, "bad_path", "path 要指向文件");
    uint64_t off = 0, fin = 0;
    bool has_off, has_fin;
    if (query_u64(req, "offset", &off, &has_off) < 0) return net_reply_error(req, 400, "bad_args", "offset 要是非负整数");
    if (query_u64(req, "final", &fin, &has_fin) < 0 || fin > 1) return net_reply_error(req, 400, "bad_args", "final 只能是 0 或 1");
    const bool final = has_off ? fin == 1 : (has_fin ? fin == 1 : true);  // 都省略 = 一次传完
    if (off > OFF_MAX - SD_CHUNK_MAX) return net_reply_error(req, 400, "bad_offset", "单个文件只支持 2 GB 以内");

    net_body_t *b;
    if (net_body_begin(req, SD_CHUNK_MAX, &b) != ESP_OK) return ESP_OK;  // 已回复（413 等）
    if (!need_card(req)) {
        net_body_end(b);
        return ESP_OK;
    }
    path_full(path, full, sizeof(full));
    snprintf(tmp, sizeof(tmp), "%s~", full);
    struct stat st;
    if (stat(full, &st) == 0 && S_ISDIR(st.st_mode)) {
        net_body_end(b);
        return fail(req, 409, "is_dir", "同名目录已存在");
    }
    // 上级目录
    char parent[FULL_MAX];
    strlcpy(parent, full, sizeof(parent));
    char *slash = strrchr(parent, '/');
    if (slash && slash > parent + strlen(BOARD_SD_ROOT)) {
        *slash = 0;
        esp_err_t e = mkdirs(parent);
        if (e != ESP_OK) {
            net_body_end(b);
            if (e == ESP_ERR_INVALID_RESPONSE) return fail(req, 500, "io_error", "建目录时读写出错");
            return fail(req, 409, "bad_parent", "上级目录建不了（路径上有同名文件）");
        }
    }
    // 续传：偏移必须等于临时文件现在的大小
    uint64_t cur = 0;
    if (off > 0) {
        cur = stat(tmp, &st) == 0 ? (uint64_t)st.st_size : 0;
        if (cur != off) {
            net_body_end(b);
            sd_release();
            cJSON *o = cJSON_CreateObject();
            cJSON_AddBoolToObject(o, "ok", false);
            cJSON_AddStringToObject(o, "error", "bad_offset");
            cJSON_AddStringToObject(o, "message", "offset 要等于临时文件现在的大小");
            cJSON_AddNumberToObject(o, "size", (double)cur);
            return net_reply_cjson(req, 409, o);
        }
    }
    FILE *f = fopen(tmp, off == 0 ? "wb" : "ab");
    char *buf = f ? heap_caps_malloc(CHUNK, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL) : NULL;
    if (!buf) {
        if (f) fclose(f);
        net_body_end(b);
        return fail(req, 500, "io_error", "建不了临时文件");
    }
    uint64_t written = 0;
    bool write_err = false, recv_err = false;
    int werrno = 0;
    for (;;) {
        int n = net_body_read(b, buf, CHUNK);
        if (n == 0) break;
        if (n < 0) {
            recv_err = true;
            break;
        }
        errno = 0;
        if (fwrite(buf, 1, n, f) != (size_t)n) {
            write_err = true;
            werrno = errno;
            break;
        }
        written += n;
    }
    heap_caps_free(buf);
    if (fclose(f) != 0 && !write_err) {
        write_err = true;
        werrno = errno;
    }
    esp_err_t err = net_body_end(b);
    if (write_err) {
        if (is_io_errno(werrno)) return fail(req, 500, "io_error", "写卡出错");
        unlink(tmp);
        return fail(req, 507, "no_space", "写入失败（卡满了？）");
    }
    if (recv_err || err != ESP_OK) {
        // 这一块作废：截回原来的大小，主机可以从 offset 重发
        if (truncate(tmp, (off_t)off) != 0) unlink(tmp);
        sd_release();
        if (err == ESP_ERR_INVALID_CRC) return net_reply_error(req, 400, "body_mismatch", "请求体哈希不符");
        return net_reply_error(req, 400, "bad_body", "请求体不完整");
    }
    const uint64_t total = off + written;
    if (final) {
        if (rename(tmp, full) != 0) {
            unlink(full);
            if (rename(tmp, full) != 0) return fail(req, 500, "io_error", "改名失败");
        }
        ESP_LOGI(TAG, "写入 %s（%llu 字节）", path, (unsigned long long)total);
    }
    sd_release();
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "path", path);
    cJSON_AddNumberToObject(o, "size", (double)total);
    cJSON_AddBoolToObject(o, "done", final);
    return net_reply_cjson(req, 200, o);
}

// ---------------- DELETE /v1/sd ----------------

static bool first_entry(const char *dir, char *name, size_t len)
{
    DIR *d = opendir(dir);
    if (!d) return false;
    bool found = false;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        found = strlcpy(name, e->d_name, len) < len;
        break;
    }
    closedir(d);
    return found;
}

static esp_err_t rmrf_at(char *path, size_t cap, int depth)
{
    struct stat st;
    if (stat(path, &st) != 0) return ESP_ERR_NOT_FOUND;
    if (!S_ISDIR(st.st_mode)) return unlink(path) == 0 ? ESP_OK : ESP_FAIL;
    if (depth >= DEPTH_MAX) return ESP_ERR_INVALID_SIZE;
    const size_t base = strlen(path);
    char *name = path + cap - 260;            // 末尾 260 字节放条目名
    while (first_entry(path, name, 256)) {
        if (base + 1 + strlen(name) >= cap - 260) return ESP_ERR_INVALID_SIZE;
        path[base] = '/';
        memmove(path + base + 1, name, strlen(name) + 1);
        esp_err_t err = rmrf_at(path, cap, depth + 1);
        path[base] = 0;
        if (err != ESP_OK) return err;
    }
    return rmdir(path) == 0 ? ESP_OK : ESP_FAIL;
}

static esp_err_t h_delete(httpd_req_t *req)
{
    char path[SD_PATH_MAX + 1], full[FULL_MAX], v[8];
    if (!req_path(req, path, sizeof(path), true)) return ESP_OK;
    if (!strcmp(path, "/")) return net_reply_error(req, 400, "bad_path", "不能删根目录");
    const bool recursive = query(req, "recursive", v, sizeof(v)) && !strcmp(v, "1");
    if (!need_card(req)) return ESP_OK;
    path_full(path, full, sizeof(full));
    struct stat st;
    if (stat(full, &st) != 0) {
        if (is_io_errno(errno)) return fail(req, 500, "io_error", "读卡出错");
        return fail(req, 404, "not_found", path);
    }
    if (!S_ISDIR(st.st_mode)) {
        if (unlink(full) != 0) return fail(req, 500, "io_error", "删除失败");
    } else if (recursive) {
        char *p = heap_caps_malloc(WALK_CAP, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!p) return fail(req, 500, "no_memory", "");
        strlcpy(p, full, WALK_CAP);
        esp_err_t err = rmrf_at(p, WALK_CAP, 0);
        heap_caps_free(p);
        if (err != ESP_OK) return fail(req, 500, "io_error", "删除目录失败（太深或出错）");
    } else if (rmdir(full) != 0) {
        char name[8];
        if (first_entry(full, name, sizeof(name)) || errno == ENOTEMPTY || errno == EEXIST || errno == EACCES)
            return fail(req, 409, "not_empty", "目录不空，加 recursive=1");
        return fail(req, 500, "io_error", "删除目录失败");
    }
    ESP_LOGI(TAG, "删除 %s", path);
    sd_release();
    return net_reply_ok(req);
}

// ---------------- GET /v1/sd/list ----------------

static esp_err_t h_list(httpd_req_t *req)
{
    char path[SD_PATH_MAX + 1], full[FULL_MAX];
    if (!req_path(req, path, sizeof(path), false)) return ESP_OK;
    if (!need_card(req)) return ESP_OK;
    path_full(path, full, sizeof(full));
    struct stat st;
    if (stat(full, &st) != 0) {
        if (is_io_errno(errno)) return fail(req, 500, "io_error", "读卡出错");
        return fail(req, 404, "not_found", path);
    }
    if (!S_ISDIR(st.st_mode)) return fail(req, 400, "not_dir", "不是目录");
    DIR *d = opendir(full);
    if (!d) return fail(req, 500, "io_error", "打不开目录");
    const size_t cap = FULL_MAX + 260;
    char *p = heap_caps_malloc(cap, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "path", path);
    cJSON *arr = cJSON_AddArrayToObject(o, "entries");
    int count = 0;
    bool truncated = false;
    struct dirent *e;
    while (p && (e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        if (count >= LIST_MAX) {
            truncated = true;
            break;
        }
        cJSON *it = cJSON_CreateObject();
        cJSON_AddStringToObject(it, "name", e->d_name);
        bool dir = e->d_type == DT_DIR;
        cJSON_AddBoolToObject(it, "dir", dir);
        if (!dir) {
            snprintf(p, cap, "%s/%s", full, e->d_name);
            struct stat es;
            cJSON_AddNumberToObject(it, "size", stat(p, &es) == 0 ? (double)es.st_size : 0);
        }
        cJSON_AddItemToArray(arr, it);
        count++;
    }
    closedir(d);
    heap_caps_free(p);
    if (truncated) cJSON_AddBoolToObject(o, "truncated", true);
    uint64_t total = 0, used = 0;
    sd_usage(&total, &used);
    cJSON_AddNumberToObject(o, "total", (double)total);
    cJSON_AddNumberToObject(o, "used", (double)used);
    sd_release();
    return net_reply_cjson(req, 200, o);
}

void sd_http_routes(void)
{
    net_route(HTTP_GET, "/v1/sd", NET_AUTH_HMAC, h_get);
    net_route(HTTP_PUT, "/v1/sd", NET_AUTH_HMAC, h_put);
    net_route(HTTP_DELETE, "/v1/sd", NET_AUTH_HMAC, h_delete);
    net_route(HTTP_GET, "/v1/sd/list", NET_AUTH_HMAC, h_list);
}
