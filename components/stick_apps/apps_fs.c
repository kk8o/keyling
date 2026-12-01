// 文件工具与 /v1/fs、/v1/fs/list（docs/interfaces.md 第 9 节）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <errno.h>
#include <dirent.h>
#include <unistd.h>
#include <sys/stat.h>
#include "esp_log.h"
#include "stick_board.h"
#include "stick_net.h"
#include "apps_priv.h"

static const char *TAG = "apps_fs";

#define CHUNK       4096
#define DEPTH_MAX   8
#define LIST_MAX    256
#define NAME_MAX_   64

// ---------------- 路径 ----------------

bool apps_path_valid(const char *p)
{
    if (!p || p[0] != '/') return false;
    size_t n = strlen(p);
    if (n > APPS_PATH_MAX) return false;
    if (strstr(p, "..") || strstr(p, "//") || strchr(p, '\\')) return false;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x20 || c == 0x7f) return false;
        // "." 段（/./、末尾 /.）
        if (c == '.' && p[i - 1] == '/' && (p[i + 1] == '/' || p[i + 1] == 0)) return false;
    }
    return true;
}

void apps_path_full(const char *path, char *out, size_t len)
{
    snprintf(out, len, "%s%s", BOARD_FS_ROOT, path);
    size_t n = strlen(out);
    while (n > strlen(BOARD_FS_ROOT) && out[n - 1] == '/') out[--n] = 0;
}

bool apps_exists(const char *full)
{
    struct stat st;
    return stat(full, &st) == 0;
}

bool apps_is_dir(const char *full)
{
    struct stat st;
    return stat(full, &st) == 0 && S_ISDIR(st.st_mode);
}

esp_err_t apps_mkdirs(const char *full)
{
    char p[APPS_FULL_MAX + 8];
    if (strlcpy(p, full, sizeof(p)) >= sizeof(p)) return ESP_ERR_INVALID_SIZE;
    const size_t root = strlen(BOARD_FS_ROOT);
    for (char *s = p + root + 1; ; s++) {
        if (*s == '/' || *s == 0) {
            char save = *s;
            *s = 0;
            if (mkdir(p, 0775) != 0 && errno != EEXIST) {
                if (!apps_is_dir(p)) return ESP_FAIL;
            }
            if (!apps_is_dir(p)) return ESP_ERR_INVALID_STATE;  // 同名文件挡住了
            *s = save;
            if (save == 0) break;
        }
    }
    return ESP_OK;
}

// 取目录里第一个条目名（. 与 .. 之外）
static bool first_entry(const char *dir, char *name, size_t len)
{
    DIR *d = opendir(dir);
    if (!d) return false;
    bool found = false;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        strlcpy(name, e->d_name, len);
        found = true;
        break;
    }
    closedir(d);
    return found;
}

// 每次取一个条目删掉再重新打开目录：边遍历边删在 littlefs 上会漏项
static esp_err_t rmrf_at(char *path, size_t cap, int depth)
{
    struct stat st;
    if (stat(path, &st) != 0) return ESP_ERR_NOT_FOUND;
    if (!S_ISDIR(st.st_mode)) return unlink(path) == 0 ? ESP_OK : ESP_FAIL;
    if (depth >= DEPTH_MAX) return ESP_ERR_INVALID_SIZE;
    const size_t base = strlen(path);
    char name[NAME_MAX_ + 1];
    while (first_entry(path, name, sizeof(name))) {
        if (base + 1 + strlen(name) >= cap) return ESP_ERR_INVALID_SIZE;
        path[base] = '/';
        strcpy(path + base + 1, name);
        esp_err_t err = rmrf_at(path, cap, depth + 1);
        path[base] = 0;
        if (err != ESP_OK) return err;
    }
    return rmdir(path) == 0 ? ESP_OK : ESP_FAIL;
}

esp_err_t apps_rmrf(const char *full)
{
    apps_fs_dirty();
    const size_t cap = APPS_FULL_MAX + DEPTH_MAX * (NAME_MAX_ + 1);
    char *p = malloc(cap);
    if (!p) return ESP_ERR_NO_MEM;
    strlcpy(p, full, cap);
    esp_err_t err = rmrf_at(p, cap, 0);
    free(p);
    return err;
}

static size_t dir_size_at(char *path, size_t cap, int depth)
{
    if (depth >= DEPTH_MAX) return 0;
    DIR *d = opendir(path);
    if (!d) return 0;
    const size_t base = strlen(path);
    size_t sum = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        if (base + 1 + strlen(e->d_name) >= cap) continue;
        path[base] = '/';
        strcpy(path + base + 1, e->d_name);
        struct stat st;
        if (stat(path, &st) == 0) {
            if (S_ISDIR(st.st_mode)) sum += dir_size_at(path, cap, depth + 1);
            else sum += st.st_size;
        }
        path[base] = 0;
    }
    closedir(d);
    return sum;
}

size_t apps_dir_size(const char *full)
{
    const size_t cap = APPS_FULL_MAX + DEPTH_MAX * (NAME_MAX_ + 1);
    char *p = malloc(cap);
    if (!p) return 0;
    strlcpy(p, full, cap);
    size_t n = dir_size_at(p, cap, 0);
    free(p);
    return n;
}

// ---------------- 查询串 ----------------

static int hexval(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool apps_query(httpd_req_t *req, const char *key, char *out, size_t len)
{
    char q[CONFIG_HTTPD_MAX_URI_LEN + 1];
    char raw[CONFIG_HTTPD_MAX_URI_LEN + 1];
    if (httpd_req_get_url_query_str(req, q, sizeof(q)) != ESP_OK) return false;
    if (httpd_query_key_value(q, key, raw, sizeof(raw)) != ESP_OK) return false;
    size_t o = 0;
    for (const char *s = raw; *s; s++) {
        if (o + 1 >= len) return false;  // 太长
        if (*s == '%' && hexval(s[1]) >= 0 && hexval(s[2]) >= 0) {
            out[o++] = (char)(hexval(s[1]) * 16 + hexval(s[2]));
            s += 2;
        } else if (*s == '+') {
            out[o++] = ' ';
        } else {
            out[o++] = *s;
        }
    }
    out[o] = 0;
    return true;
}

// 取 path 参数并校验；不合法时已回 400
static bool req_path(httpd_req_t *req, char *path, size_t len, bool required)
{
    if (!apps_query(req, "path", path, len)) {
        if (!required) {
            strlcpy(path, "/", len);
            return true;
        }
        net_reply_error(req, 400, "bad_path", "缺少 path 或太长");
        return false;
    }
    if (!apps_path_valid(path)) {
        net_reply_error(req, 400, "bad_path", "path 要以 / 开头，≤ 96 字节，不含 ..、//、反斜杠");
        return false;
    }
    return true;
}

static bool need_storage(httpd_req_t *req)
{
    if (apps_mounted()) return true;
    net_reply_error(req, 503, "no_storage", "存储区没挂上");
    return false;
}

// ---------------- 处理函数 ----------------

static esp_err_t h_fs_get(httpd_req_t *req)
{
    if (!need_storage(req)) return ESP_OK;
    char path[APPS_PATH_MAX + 1], full[APPS_FULL_MAX];
    if (!req_path(req, path, sizeof(path), true)) return ESP_OK;
    apps_path_full(path, full, sizeof(full));
    struct stat st;
    if (stat(full, &st) != 0) return net_reply_error(req, 404, "not_found", path);
    if (S_ISDIR(st.st_mode)) return net_reply_error(req, 400, "is_dir", "是目录，用 /v1/fs/list");
    FILE *f = fopen(full, "rb");
    if (!f) return net_reply_error(req, 500, "io_error", "打不开文件");
    char *buf = malloc(CHUNK);
    if (!buf) {
        fclose(f);
        return net_reply_error(req, 500, "no_memory", "");
    }
    httpd_resp_set_type(req, "application/octet-stream");
    esp_err_t err = ESP_OK;
    size_t n;
    while ((n = fread(buf, 1, CHUNK, f)) > 0) {
        err = httpd_resp_send_chunk(req, buf, n);
        if (err != ESP_OK) break;
    }
    fclose(f);
    free(buf);
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, NULL, 0);
    return err;
}

static esp_err_t h_fs_put(httpd_req_t *req)
{
    if (!need_storage(req)) return ESP_OK;
    apps_fs_dirty();
    char path[APPS_PATH_MAX + 1], full[APPS_FULL_MAX], tmp[APPS_FULL_MAX + 2];
    if (!req_path(req, path, sizeof(path), true)) return ESP_OK;
    if (!strcmp(path, "/") || path[strlen(path) - 1] == '/') return net_reply_error(req, 400, "bad_path", "path 要指向文件");
    apps_path_full(path, full, sizeof(full));
    if (apps_is_dir(full)) return net_reply_error(req, 409, "is_dir", "同名目录已存在");

    net_body_t *b;
    if (net_body_begin(req, APPS_FILE_MAX, &b) != ESP_OK) return ESP_OK;  // 已回复（413 等）
    // 上级目录
    char parent[APPS_FULL_MAX];
    strlcpy(parent, full, sizeof(parent));
    char *slash = strrchr(parent, '/');
    if (slash && slash > parent + strlen(BOARD_FS_ROOT)) {
        *slash = 0;
        if (apps_mkdirs(parent) != ESP_OK) {
            net_body_end(b);
            return net_reply_error(req, 409, "bad_parent", "上级目录建不了（路径上有同名文件）");
        }
    }
    snprintf(tmp, sizeof(tmp), "%s~", full);
    FILE *f = fopen(tmp, "wb");
    char *buf = f ? malloc(CHUNK) : NULL;
    if (!buf) {
        if (f) fclose(f);
        net_body_end(b);
        unlink(tmp);
        return net_reply_error(req, 500, "io_error", "建不了临时文件");
    }
    size_t total = 0;
    bool write_err = false, recv_err = false;
    for (;;) {
        int n = net_body_read(b, buf, CHUNK);
        if (n == 0) break;
        if (n < 0) {
            recv_err = true;
            break;
        }
        if (fwrite(buf, 1, n, f) != (size_t)n) {
            write_err = true;
            break;
        }
        total += n;
    }
    free(buf);
    if (fclose(f) != 0) write_err = true;
    esp_err_t err = net_body_end(b);
    if (write_err || recv_err || err != ESP_OK) {
        unlink(tmp);
        if (write_err) return net_reply_error(req, 507, "no_space", "写入失败（存储区满了？）");
        if (err == ESP_ERR_INVALID_CRC) return net_reply_error(req, 400, "body_mismatch", "请求体哈希不符");
        return net_reply_error(req, 400, "bad_body", "请求体不完整");
    }
    if (rename(tmp, full) != 0) {
        unlink(full);
        if (rename(tmp, full) != 0) {
            unlink(tmp);
            return net_reply_error(req, 500, "io_error", "改名失败");
        }
    }
    ESP_LOGI(TAG, "写入 %s（%u 字节）", path, (unsigned)total);
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "path", path);
    cJSON_AddNumberToObject(o, "size", total);
    return net_reply_cjson(req, 200, o);
}

static void base_dirs(void)
{
    apps_mkdirs(BOARD_FS_ROOT "/apps");
    apps_mkdirs(BOARD_FS_ROOT "/data");
    apps_mkdirs(BOARD_FS_ROOT "/fonts");
}

static esp_err_t h_fs_delete(httpd_req_t *req)
{
    if (!need_storage(req)) return ESP_OK;
    apps_fs_dirty();
    char path[APPS_PATH_MAX + 1], full[APPS_FULL_MAX], v[8];
    if (!req_path(req, path, sizeof(path), true)) return ESP_OK;
    if (!strcmp(path, "/")) return net_reply_error(req, 400, "bad_path", "不能删根目录");
    const bool recursive = apps_query(req, "recursive", v, sizeof(v)) && !strcmp(v, "1");
    apps_path_full(path, full, sizeof(full));
    struct stat st;
    if (stat(full, &st) != 0) return net_reply_error(req, 404, "not_found", path);
    if (!S_ISDIR(st.st_mode)) {
        if (unlink(full) != 0) return net_reply_error(req, 500, "io_error", "删除失败");
    } else if (recursive) {
        esp_err_t err = apps_rmrf(full);
        base_dirs();
        if (err != ESP_OK) return net_reply_error(req, 500, "io_error", "删除目录失败（太深或出错）");
    } else if (rmdir(full) != 0) {
        if (errno == ENOTEMPTY || errno == EEXIST || first_entry(full, v, sizeof(v)))
            return net_reply_error(req, 409, "not_empty", "目录不空，加 recursive=1");
        return net_reply_error(req, 500, "io_error", "删除目录失败");
    } else {
        base_dirs();
    }
    ESP_LOGI(TAG, "删除 %s", path);
    return net_reply_ok(req);
}

static esp_err_t h_fs_list(httpd_req_t *req)
{
    if (!need_storage(req)) return ESP_OK;
    char path[APPS_PATH_MAX + 1], full[APPS_FULL_MAX];
    if (!req_path(req, path, sizeof(path), false)) return ESP_OK;
    apps_path_full(path, full, sizeof(full));
    struct stat st;
    if (stat(full, &st) != 0) return net_reply_error(req, 404, "not_found", path);
    if (!S_ISDIR(st.st_mode)) return net_reply_error(req, 400, "not_dir", "不是目录");
    DIR *d = opendir(full);
    if (!d) return net_reply_error(req, 500, "io_error", "打不开目录");
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON_AddStringToObject(o, "path", path);
    cJSON *arr = cJSON_AddArrayToObject(o, "entries");
    const size_t cap = APPS_FULL_MAX + NAME_MAX_ + 2;
    char *p = malloc(cap);
    int count = 0;
    bool truncated = false;
    struct dirent *e;
    while (p && (e = readdir(d)) != NULL) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        if (count >= LIST_MAX) {
            truncated = true;
            break;
        }
        if (strlen(full) + 1 + strlen(e->d_name) >= cap) continue;
        strlcpy(p, full, cap);
        strlcat(p, "/", cap);
        strlcat(p, e->d_name, cap);
        struct stat es;
        if (stat(p, &es) != 0) continue;
        cJSON *it = cJSON_CreateObject();
        cJSON_AddStringToObject(it, "name", e->d_name);
        cJSON_AddBoolToObject(it, "dir", S_ISDIR(es.st_mode));
        if (!S_ISDIR(es.st_mode)) cJSON_AddNumberToObject(it, "size", es.st_size);
        cJSON_AddItemToArray(arr, it);
        count++;
    }
    closedir(d);
    free(p);
    if (truncated) cJSON_AddBoolToObject(o, "truncated", true);
    size_t total, used;
    apps_fs_usage(&total, &used);
    cJSON_AddNumberToObject(o, "total", total);
    cJSON_AddNumberToObject(o, "used", used);
    return net_reply_cjson(req, 200, o);
}

void apps_fs_routes(void)
{
    net_route(HTTP_GET, "/v1/fs", NET_AUTH_HMAC, h_fs_get);
    net_route(HTTP_PUT, "/v1/fs", NET_AUTH_HMAC, h_fs_put);
    net_route(HTTP_DELETE, "/v1/fs", NET_AUTH_HMAC, h_fs_delete);
    net_route(HTTP_GET, "/v1/fs/list", NET_AUTH_HMAC, h_fs_list);
}
