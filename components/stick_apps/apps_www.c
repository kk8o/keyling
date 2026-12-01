// 设备网页的静态托管（docs/interfaces.md 第 9 节「网页工具」、docs/web.md 第 5 节）：
// 没有路由接的 GET（经 net_static_set）到 /fs/www/<路径>.gz 找文件，原样带 Content-Encoding: gzip 分块发；
// 缓存与 ETag 按 /fs/www/manifest.json；首页不在时回固件内置的兜底页。只在 httpd 任务里调用，不加锁。
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <sys/stat.h>
#include "esp_log.h"
#include "esp_heap_caps.h"
#include "esp_app_desc.h"
#include "stick_board.h"
#include "stick_net.h"
#include "apps_priv.h"

static const char *TAG = "www";

#define WWW_ROOT      BOARD_FS_ROOT "/www"
#define MANIFEST_MAX  (64 * 1024)
#define REL_MAX       80              // 相对 /fs/www 的路径上限
#define SEND_CHUNK    4096

// 清单解析结果（PSRAM）：每个文件 16 字节，只留发 ETag 要的
typedef struct {
    uint32_t name;      // 路径的 FNV-1a
    uint32_t gz;        // .gz 的字节数：和实际文件不符（正在 www push）就不发 ETag
    uint8_t  sha[8];    // sha256 前 8 字节 → ETag
} www_file_t;

static struct {
    bool        loaded, present;
    char        version[32];
    int         api;
    www_file_t *files;
    int         n;
} s_m;
static volatile bool s_dirty = true;

void apps_www_dirty(void) { s_dirty = true; }

static uint32_t fnv1a(const char *s)
{
    uint32_t h = 2166136261u;
    while (*s) h = (h ^ (uint8_t)*s++) * 16777619u;
    return h;
}

static bool unhex8(const char *in, uint8_t out[8])
{
    for (int i = 0; i < 16; i++) {
        const char c = in[i];
        const int v = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
        if (v < 0) return false;
        if (i & 1) out[i / 2] |= (uint8_t)v;
        else out[i / 2] = (uint8_t)(v << 4);
    }
    return true;
}

// 开机后第一次用到、或存储区经 HTTP 写删过（apps_fs_dirty）之后，重读一次清单
static void manifest_load(void)
{
    if (s_m.loaded && !s_dirty) return;
    s_dirty = false;
    s_m.loaded = true;
    s_m.present = false;
    s_m.version[0] = 0;
    s_m.api = 0;
    s_m.n = 0;
    free(s_m.files);
    s_m.files = NULL;
    if (!apps_mounted()) return;

    FILE *f = fopen(WWW_ROOT "/manifest.json", "rb");
    if (!f) return;
    char *buf = heap_caps_malloc(MANIFEST_MAX + 1, MALLOC_CAP_SPIRAM);
    size_t len = buf ? fread(buf, 1, MANIFEST_MAX + 1, f) : 0;
    fclose(f);
    if (!buf || len > MANIFEST_MAX) {
        ESP_LOGW(TAG, "manifest.json 太大或内存不足");
        free(buf);
        return;
    }
    buf[len] = 0;
    cJSON *j = cJSON_Parse(buf);
    free(buf);
    if (!cJSON_IsObject(j)) {
        ESP_LOGW(TAG, "manifest.json 不是合法 JSON");
        cJSON_Delete(j);
        return;
    }
    s_m.present = true;
    const cJSON *v = cJSON_GetObjectItemCaseSensitive(j, "version");
    const cJSON *api = cJSON_GetObjectItemCaseSensitive(j, "api");
    if (cJSON_IsString(v)) strlcpy(s_m.version, v->valuestring, sizeof(s_m.version));
    if (cJSON_IsNumber(api)) s_m.api = (int)api->valuedouble;
    const cJSON *files = cJSON_GetObjectItemCaseSensitive(j, "files");
    const int count = cJSON_IsObject(files) ? cJSON_GetArraySize(files) : 0;
    if (count > 0) s_m.files = heap_caps_calloc(count, sizeof(www_file_t), MALLOC_CAP_SPIRAM);
    const cJSON *e;
    cJSON_ArrayForEach(e, files) {
        if (!s_m.files || !e->string) break;
        const cJSON *sha = cJSON_GetObjectItemCaseSensitive(e, "sha256");
        const cJSON *gz = cJSON_GetObjectItemCaseSensitive(e, "gz");
        www_file_t *w = &s_m.files[s_m.n];
        if (!cJSON_IsString(sha) || strlen(sha->valuestring) < 16 || !unhex8(sha->valuestring, w->sha)) continue;
        w->name = fnv1a(e->string);
        w->gz = cJSON_IsNumber(gz) ? (uint32_t)gz->valuedouble : 0;
        s_m.n++;
    }
    cJSON_Delete(j);
    ESP_LOGI(TAG, "网页工具 %s：清单 %d 个文件", s_m.version[0] ? s_m.version : "?", s_m.n);
}

static const www_file_t *manifest_find(const char *rel)
{
    const uint32_t h = fnv1a(rel);
    for (int i = 0; i < s_m.n; i++)
        if (s_m.files[i].name == h) return &s_m.files[i];
    return NULL;
}

void apps_www_info(cJSON *root)
{
    manifest_load();
    if (!s_m.present) {
        cJSON_AddNullToObject(root, "www");
        return;
    }
    cJSON *o = cJSON_AddObjectToObject(root, "www");
    cJSON_AddStringToObject(o, "version", s_m.version);
    cJSON_AddNumberToObject(o, "api", s_m.api);
}

// 路径：[A-Za-z0-9._-/]，段不以 . 开头（顺带挡掉 ..），没有 //
static bool rel_valid(const char *rel)
{
    if (!rel[0] || strlen(rel) > REL_MAX) return false;
    bool seg_start = true;
    for (const char *p = rel; *p; p++) {
        const char c = *p;
        if (c == '/') {
            if (seg_start) return false;
            seg_start = true;
            continue;
        }
        if (seg_start && c == '.') return false;
        seg_start = false;
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '-' || c == '_'))
            return false;
    }
    return !seg_start;
}

static const char *mime_of(const char *rel)
{
    static const struct { const char *ext, *type; } T[] = {
        {"html", "text/html; charset=utf-8"},      {"js", "text/javascript; charset=utf-8"},
        {"css", "text/css; charset=utf-8"},        {"svg", "image/svg+xml"},
        {"json", "application/json"},              {"txt", "text/plain; charset=utf-8"},
        {"md", "text/markdown; charset=utf-8"},    {"whl", "application/octet-stream"},
        {"png", "image/png"},                      {"ico", "image/x-icon"},
    };
    const char *slash = strrchr(rel, '/');
    const char *dot = strrchr(slash ? slash : rel, '.');
    if (dot)
        for (size_t i = 0; i < sizeof(T) / sizeof(T[0]); i++)
            if (strcmp(dot + 1, T[i].ext) == 0) return T[i].type;
    return "application/octet-stream";
}

// 构建产出的带哈希文件名（esbuild [name]-[hash]）：文件名里有「-」+ 8 位 [A-Z0-9] +「.扩展名」，内容永不变
static bool hashed_name(const char *rel)
{
    const char *slash = strrchr(rel, '/');
    const char *name = slash ? slash + 1 : rel;
    for (const char *p = strchr(name, '-'); p; p = strchr(p + 1, '-')) {
        int n = 0;
        while (n < 8 && ((p[1 + n] >= 'A' && p[1 + n] <= 'Z') || (p[1 + n] >= '0' && p[1 + n] <= '9'))) n++;
        if (n == 8 && p[9] == '.' && p[10]) return true;
    }
    return false;
}

// 首页不在：设备名、IP、固件版本、怎么装网页工具
static esp_err_t send_fallback(httpd_req_t *req)
{
    if (req->method == HTTP_HEAD) {   // HEAD 不带体
        httpd_resp_set_type(req, "text/html; charset=utf-8");
        httpd_resp_set_hdr(req, "Cache-Control", "no-cache");
        return httpd_resp_send(req, NULL, 0);
    }
    const esp_app_desc_t *d = esp_app_get_description();
    char ip[16] = "-", build[17];
    net_ip(ip, sizeof(ip));
    esp_app_get_elf_sha256(build, sizeof(build));
    const char *id = net_device_id();
    char *html = heap_caps_malloc(1024, MALLOC_CAP_SPIRAM);
    if (!html) return net_reply_error(req, 500, "no_memory", "");
    snprintf(html, 1024,
             "<!doctype html><html lang=zh-CN><meta charset=utf-8>"
             "<meta name=viewport content=\"width=device-width,initial-scale=1\"><title>%s</title>"
             "<style>body{font:16px/1.6 system-ui,sans-serif;max-width:36em;margin:2em auto;padding:0 1em}"
             "code{background:#8882;padding:.1em .4em;border-radius:4px}</style>"
             "<h1>%s</h1><p>IP：%s<br>固件：%s %s（%s）</p>"
             "<p>网页工具未安装：<code>stick www push</code></p>"
             "<p>接口：<a href=/v1/info>/v1/info</a></p>",
             id, id, ip, d->project_name, d->version, build);
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    httpd_resp_set_hdr(req, "Cache-Control", "no-cache");
    const esp_err_t err = httpd_resp_send(req, html, HTTPD_RESP_USE_STRLEN);
    free(html);
    return err;
}

static esp_err_t h_www(httpd_req_t *req)
{
    // 路径：去掉查询串与片段；/ 与以 / 结尾的目录 → index.html
    char rel[REL_MAX + 16];
    const char *u = req->uri + 1;
    size_t n = strcspn(u, "?#");
    if (n > REL_MAX) return net_reply_error(req, 404, "not_found", "路径太长");
    memcpy(rel, u, n);
    rel[n] = 0;
    if (n == 0 || rel[n - 1] == '/') strlcat(rel, "index.html", sizeof(rel));
    if (!rel_valid(rel)) return net_reply_error(req, 404, "not_found", req->uri);
    const bool index = strcmp(rel, "index.html") == 0;
    if (!apps_mounted()) return index ? send_fallback(req) : net_reply_error(req, 503, "no_storage", "存储区没挂上");
    manifest_load();

    // 先找 <路径>.gz；没有再找不压缩的原文件（manifest.json 等）
    char full[sizeof(WWW_ROOT) + REL_MAX + 24];
    snprintf(full, sizeof(full), WWW_ROOT "/%s.gz", rel);
    bool gz = true;
    FILE *f = fopen(full, "rb");
    if (!f) {
        gz = false;
        snprintf(full, sizeof(full), WWW_ROOT "/%s", rel);
        f = fopen(full, "rb");
    }
    if (!f) return index ? send_fallback(req) : net_reply_error(req, 404, "not_found", req->uri);

    // ETag：清单里的 sha256 前 16 位；.gz 的字节数和清单不符（正在推送）就不发
    char etag[24] = "", inm[96];
    const www_file_t *m = manifest_find(rel);
    struct stat st;
    if (m && (!gz || (fstat(fileno(f), &st) == 0 && (uint32_t)st.st_size == m->gz))) {
        snprintf(etag, sizeof(etag), "\"%02x%02x%02x%02x%02x%02x%02x%02x\"",
                 m->sha[0], m->sha[1], m->sha[2], m->sha[3], m->sha[4], m->sha[5], m->sha[6], m->sha[7]);
    }
    httpd_resp_set_hdr(req, "Cache-Control", hashed_name(rel) ? "public, max-age=31536000, immutable" : "no-cache");
    if (etag[0]) {
        httpd_resp_set_hdr(req, "ETag", etag);
        if (httpd_req_get_hdr_value_str(req, "If-None-Match", inm, sizeof(inm)) == ESP_OK && strstr(inm, etag)) {
            fclose(f);
            httpd_resp_set_status(req, "304 Not Modified");
            return httpd_resp_send(req, NULL, 0);
        }
    }
    httpd_resp_set_type(req, mime_of(rel));
    if (gz) httpd_resp_set_hdr(req, "Content-Encoding", "gzip");
    if (req->method == HTTP_HEAD) {   // 只给头，不带体（uv / pip 取安装包前会先 HEAD）
        fclose(f);
        return httpd_resp_send(req, NULL, 0);
    }

    // 分块读发：HTTP 服务是单任务，大文件不整块进内存
    char *buf = heap_caps_malloc(SEND_CHUNK, MALLOC_CAP_SPIRAM);
    if (!buf) {
        fclose(f);
        return net_reply_error(req, 500, "no_memory", "");
    }
    esp_err_t err = ESP_OK;
    size_t got;
    while ((got = fread(buf, 1, SEND_CHUNK, f)) > 0) {
        err = httpd_resp_send_chunk(req, buf, got);
        if (err != ESP_OK) break;
    }
    fclose(f);
    free(buf);
    if (err == ESP_OK) err = httpd_resp_send_chunk(req, NULL, 0);
    return err;
}

void apps_www_start(void)
{
    net_static_set(h_www);
}
