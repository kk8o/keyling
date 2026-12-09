// /v1/hid、/v1/hid/timeline、/v1/hid/arm、/v1/hid/disarm、/v1/hid/lock、/v1/usb（docs/interfaces.md 第 8 节「接口」「动作」「时间线」）
// 处理函数只入队、不等执行完（wait 已取消）：HTTP 任务从不被占住，disarm 随时立即生效。
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "stick_net.h"
#include "stick_status.h"
#include "hid_priv.h"

static const char *TAG = "hid_api";

#define BODY_MAX       16384
#define TL_BODY_MAX    (HID_TL_MAX * HID_TL_REC_SIZE)
#define ARM_DEFAULT_S  60
#define QUERY_MAX      160     // 查询串上限（tag 百分号编码后最长 96 字节）

static const char WAIT_GONE[] = "wait 已取消，查 GET /v1/hid 的 done_seq";
static const char TAG_BAD[] = "tag 要 1–32 字节，只许 A-Z a-z 0-9 _ . : -";

// 请求体整个读进 PSRAM（内部内存紧，一批 512 个动作的 JSON 曾把它压到见底），末尾补 \0。
// 核完体哈希才返回 ESP_OK；出错时已回复客户端。*out 由调用方 free。
static esp_err_t read_body_psram(httpd_req_t *req, size_t max, char **out, size_t *len)
{
    *out = NULL;
    *len = 0;
    net_body_t *b;
    esp_err_t err = net_body_begin(req, max, &b);
    if (err != ESP_OK) return err;   // 已回复（413 等）
    const size_t total = net_body_length(b);
    char *buf = heap_caps_malloc(total + 1, MALLOC_CAP_SPIRAM);
    if (!buf) {
        net_body_end(b);
        net_reply_error(req, 500, "no_memory", "");
        return ESP_ERR_NO_MEM;
    }
    size_t got = 0;
    while (got < total) {
        const int n = net_body_read(b, buf + got, total - got);
        if (n <= 0) break;
        got += n;
    }
    err = net_body_end(b);
    if (err != ESP_OK) {
        free(buf);
        if (err == ESP_ERR_INVALID_CRC) net_reply_error(req, 400, "body_mismatch", "请求体哈希不符");
        else net_reply_error(req, 400, "bad_body", "请求体不完整");
        return err;
    }
    buf[total] = 0;
    *out = buf;
    *len = total;
    return ESP_OK;
}

// ---------------- 动作 JSON → hid_action_t ----------------

typedef enum { V_STR_KEY, V_STR_KEY_OR_ALL, V_TEXT, V_PAIR, V_BUTTON, V_INT, V_MEDIA } verb_arg_t;

typedef struct {
    const char *name;
    hid_action_type_t type;
    verb_arg_t arg;
    bool mods;          // 收不收 mods
} verb_t;

static const verb_t VERBS[] = {
    {"tap",     HID_A_TAP,      V_STR_KEY,        true},
    {"down",    HID_A_DOWN,     V_STR_KEY,        true},
    {"up",      HID_A_UP,       V_STR_KEY_OR_ALL, false},
    {"text",    HID_A_TEXT,     V_TEXT,           false},
    {"move",    HID_A_MOVE,     V_PAIR,           false},
    {"click",   HID_A_CLICK,    V_BUTTON,         false},
    {"press",   HID_A_BTN_DOWN, V_BUTTON,         false},
    {"release", HID_A_BTN_UP,   V_BUTTON,         false},
    {"wheel",   HID_A_WHEEL,    V_INT,            false},
    {"hwheel",  HID_A_WHEEL,    V_INT,            false},
    {"media",   HID_A_MEDIA,    V_MEDIA,          false},
    {"wait",    HID_A_WAIT,     V_INT,            false},
};

static bool get_int(const cJSON *j, int lo, int hi, int *out)
{
    if (!cJSON_IsNumber(j)) return false;
    const double d = j->valuedouble;
    if (d != floor(d) || d < lo || d > hi) return false;
    *out = (int)d;
    return true;
}

// 解析一个动作；失败时 err 写原因（不含序号）
static bool parse_action(const cJSON *a, hid_action_t *out, char *err, size_t errlen)
{
    memset(out, 0, sizeof(*out));
    if (!cJSON_IsObject(a)) {
        snprintf(err, errlen, "不是对象");
        return false;
    }
    const cJSON *field = NULL, *mods = NULL;
    for (const cJSON *c = a->child; c; c = c->next) {
        if (strcmp(c->string, "mods") == 0) {
            mods = c;
        } else if (field) {
            snprintf(err, errlen, "只能写一种动作（\"%.16s\" 与 \"%.16s\"）", field->string, c->string);
            return false;
        } else {
            field = c;
        }
    }
    if (!field) {
        snprintf(err, errlen, "缺少动作字段");
        return false;
    }
    const verb_t *v = NULL;
    for (size_t i = 0; i < sizeof(VERBS) / sizeof(VERBS[0]); i++) {
        if (strcmp(VERBS[i].name, field->string) == 0) v = &VERBS[i];
    }
    if (!v) {
        snprintf(err, errlen, "认不出的动作 \"%.24s\"", field->string);
        return false;
    }
    if (mods && !v->mods) {
        snprintf(err, errlen, "%s 不收 mods", v->name);
        return false;
    }
    out->type = v->type;

    const char *s = cJSON_IsString(field) ? field->valuestring : NULL;
    int n;
    switch (v->arg) {
    case V_STR_KEY_OR_ALL:
        if (s && strcasecmp(s, "all") == 0) {
            out->code = 0;
            break;
        }
        /* fall through */
    case V_STR_KEY:
        if (!s) {
            snprintf(err, errlen, "%s 要写键名字符串", v->name);
            return false;
        }
        if ((n = hid_key_code(s)) < 0) {
            snprintf(err, errlen, "键名 \"%.24s\" 认不出", s);
            return false;
        }
        out->code = (uint16_t)n;
        break;
    case V_TEXT: {
        if (!s) {
            snprintf(err, errlen, "text 要写字符串");
            return false;
        }
        const size_t len = strlen(s);
        if (len == 0 || len > HID_TEXT_MAX) {
            snprintf(err, errlen, "text 长度 %u，要 1–%d", (unsigned)len, HID_TEXT_MAX);
            return false;
        }
        for (size_t i = 0; i < len; i++) {
            uint8_t code;
            bool shift;
            if (!hid_ascii_key(s[i], &code, &shift)) {
                snprintf(err, errlen, "text 第 %u 个字节 0x%02X 打不出（只收 ASCII 可打印字符与 \\n \\t）",
                         (unsigned)(i + 1), (unsigned)(uint8_t)s[i]);
                return false;
            }
        }
        out->text = s;
        break;
    }
    case V_PAIR: {
        int dx, dy;
        if (!cJSON_IsArray(field) || cJSON_GetArraySize(field) != 2 ||
            !get_int(cJSON_GetArrayItem(field, 0), -HID_MOVE_MAX, HID_MOVE_MAX, &dx) ||
            !get_int(cJSON_GetArrayItem(field, 1), -HID_MOVE_MAX, HID_MOVE_MAX, &dy)) {
            snprintf(err, errlen, "move 要写 [dx,dy]，各为 ±%d 以内的整数", HID_MOVE_MAX);
            return false;
        }
        out->dx = (int16_t)dx;
        out->dy = (int16_t)dy;
        break;
    }
    case V_BUTTON:
        if (!s || (n = hid_button_bit(s)) < 0) {
            snprintf(err, errlen, "鼠标键 \"%.24s\" 认不出（left right middle back forward）", s ? s : "");
            return false;
        }
        out->code = (uint16_t)n;
        break;
    case V_MEDIA:
        if (!s || (n = hid_media_code(s)) < 0) {
            snprintf(err, errlen, "多媒体键 \"%.24s\" 认不出", s ? s : "");
            return false;
        }
        out->code = (uint16_t)n;
        break;
    case V_INT:
        if (v->type == HID_A_WAIT) {
            if (!get_int(field, 0, HID_WAIT_MAX, &n)) {
                snprintf(err, errlen, "wait 要写 0–%d 的整数（毫秒）", HID_WAIT_MAX);
                return false;
            }
            out->ms = (uint16_t)n;
        } else {
            if (!get_int(field, -127, 127, &n)) {
                snprintf(err, errlen, "%s 要写 ±127 以内的整数", v->name);
                return false;
            }
            if (strcmp(v->name, "hwheel") == 0) out->dx = (int16_t)n;
            else out->dy = (int16_t)n;
        }
        break;
    }

    if (mods) {
        if (!cJSON_IsArray(mods)) {
            snprintf(err, errlen, "mods 要写字符串数组");
            return false;
        }
        const cJSON *m;
        cJSON_ArrayForEach(m, mods) {
            const int bit = cJSON_IsString(m) ? hid_mod_bit(m->valuestring) : -1;
            if (bit < 0) {
                snprintf(err, errlen, "修饰名 \"%.16s\" 认不出", cJSON_IsString(m) ? m->valuestring : "");
                return false;
            }
            out->mods |= (uint8_t)bit;
        }
    }
    return true;
}

static esp_err_t reply_submit_error(httpd_req_t *req, esp_err_t err)
{
    switch (err) {
    case ESP_ERR_INVALID_STATE: return net_reply_error(req, 403, "hid_locked", "网络来源没解锁或租约已到期：先解锁（命令行 stick hid-arm，MCP stick_hid_arm，接口 POST /v1/hid/arm）");
    case ESP_ERR_NOT_FINISHED:  return net_reply_error(req, 503, "not_mounted", "电脑没枚举（没插、挂起或 serial 模式）");
    case ESP_ERR_NO_MEM:        return net_reply_error(req, 429, "queue_full", "队列满（上限 4096 项，text 按字符计，时间线按记录计）");
    case ESP_ERR_INVALID_ARG:   return net_reply_error(req, 400, "bad_action", "动作非法");
    case ESP_ERR_NOT_SUPPORTED:
        return net_reply_error(req, 409, "wrong_usb_mode",
                               hid_usb_mode_now() == HID_USB_XINPUT
                                   ? "USB 模式是 xinput：只有手柄，没有键盘鼠标（切回：stick usb hid，会重启）"
                                   : "USB 模式不是 xinput：没有手柄（切换：stick usb xinput，会重启）");
    default:                    return net_reply_error(req, 500, "hid", esp_err_to_name(err));
    }
}

// ---------------- 处理函数 ----------------

static esp_err_t h_hid_get(httpd_req_t *req)
{
    cJSON *root = cJSON_CreateObject();
    if (!root) return net_reply_error(req, 500, "no_memory", "");
    cJSON_AddBoolToObject(root, "ok", true);
    hid_state_json(root);
    return net_reply_cjson(req, 200, root);
}

// GET /v1/button?since=N&max=M：BOOT 事件（since 之后的，最多 M 条，默认 32）
static esp_err_t h_button_get(httpd_req_t *req)
{
    uint32_t since = 0, max = 32;
    char q[QUERY_MAX], v[16];
    const size_t qlen = httpd_req_get_url_query_len(req);
    if (qlen && qlen < QUERY_MAX && httpd_req_get_url_query_str(req, q, sizeof(q)) == ESP_OK) {
        if (httpd_query_key_value(q, "since", v, sizeof(v)) == ESP_OK) since = (uint32_t)strtoul(v, NULL, 10);
        if (httpd_query_key_value(q, "max", v, sizeof(v)) == ESP_OK) max = (uint32_t)strtoul(v, NULL, 10);
    }
    cJSON *root = cJSON_CreateObject();
    if (!root) return net_reply_error(req, 500, "no_memory", "");
    cJSON_AddBoolToObject(root, "ok", true);
    hid_button_json(since, max, root);
    return net_reply_cjson(req, 200, root);
}

static esp_err_t h_hid_post(httpd_req_t *req)
{
    char *body;
    size_t len;
    if (read_body_psram(req, BODY_MAX, &body, &len) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_ParseWithLength(body, len);
    free(body);
    if (cJSON_GetObjectItemCaseSensitive(j, "wait")) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_args", WAIT_GONE);
    }
    const cJSON *list = cJSON_GetObjectItemCaseSensitive(j, "actions");
    if (!cJSON_IsArray(list)) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_action", "请求体要写 {\"actions\":[...]}");
    }
    const int n = cJSON_GetArraySize(list);
    if (n == 0) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_action", "actions 为空");
    }
    if (n > HID_JSON_MAX) {
        cJSON_Delete(j);
        return net_reply_error(req, 429, "queue_full", "一次最多 512 个动作（长序列分批发，或用 /v1/hid/timeline）");
    }
    const cJSON *tag =cJSON_GetObjectItemCaseSensitive(j, "tag");
    if (tag && !(cJSON_IsString(tag) && hid_tag_valid(tag->valuestring))) {
        cJSON_Delete(j);
        return net_reply_error(req, 400, "bad_args", TAG_BAD);
    }

    hid_action_t *acts = heap_caps_calloc((size_t)n, sizeof(hid_action_t), MALLOC_CAP_SPIRAM);
    if (!acts) {
        cJSON_Delete(j);
        return net_reply_error(req, 500, "no_memory", "");
    }
    int i = 0;
    const cJSON *a;
    cJSON_ArrayForEach(a, list) {
        char why[112];
        if (!parse_action(a, &acts[i], why, sizeof(why))) {
            char msg[160];
            snprintf(msg, sizeof(msg), "第 %d 个动作：%s", i + 1, why);
            free(acts);
            cJSON_Delete(j);
            return net_reply_error(req, 400, "bad_action", msg);
        }
        i++;
    }

    uint32_t seq = 0;
    const size_t queued = hid_count_items(acts, (size_t)n);
    // text、tag 在这里复制，之后可以删 JSON
    esp_err_t err = hid_submit_tag(acts, (size_t)n, HID_SRC_NET, tag ? tag->valuestring : NULL, &seq);
    free(acts);
    cJSON_Delete(j);
    if (err != ESP_OK) return reply_submit_error(req, err);

    cJSON *root = cJSON_CreateObject();
    if (!root) return net_reply_error(req, 500, "no_memory", "");
    cJSON_AddBoolToObject(root, "ok", true);
    cJSON_AddNumberToObject(root, "seq", seq);
    cJSON_AddNumberToObject(root, "queued", (double)queued);
    return net_reply_cjson(req, 200, root);
}

static int hex_val(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

// 查询值的百分号解码（客户端常把 : 编成 %3A）；超长或编码坏了返回 false
static bool url_decode(const char *in, char *out, size_t size)
{
    size_t n = 0;
    for (const char *p = in; *p; p++) {
        char c = *p;
        if (c == '%') {
            const int hi = hex_val(p[1]), lo = hi < 0 ? -1 : hex_val(p[2]);
            if (lo < 0) return false;
            c = (char)(hi << 4 | lo);
            p += 2;
        } else if (c == '+') {
            c = ' ';
        }
        if (n + 1 >= size) return false;
        out[n++] = c;
    }
    out[n] = 0;
    return true;
}

// /v1/hid/timeline 的查询参数：wait 已取消（带了就不行）；tag 可省（省了 tag 为空串）；
// replace=1 替换（扔掉排着的、正在变化的手柄片段停在当前值），replace=keep 只扔排着的。
// 合法返回 NULL，否则返回给客户端的原因
static const char *timeline_query(httpd_req_t *req, char *tag, size_t tag_size, unsigned *flags)
{
    tag[0] = 0;
    *flags = 0;
    const size_t qlen = httpd_req_get_url_query_len(req);
    if (qlen == 0) return NULL;
    if (qlen >= QUERY_MAX) return "查询串太长";
    char q[QUERY_MAX], raw[HID_TAG_MAX * 3 + 1], v[8];
    if (httpd_req_get_url_query_str(req, q, sizeof(q)) != ESP_OK) return NULL;
    if (httpd_query_key_value(q, "wait", v, sizeof(v)) != ESP_ERR_NOT_FOUND) return WAIT_GONE;
    const esp_err_t rerr = httpd_query_key_value(q, "replace", v, sizeof(v));
    if (rerr == ESP_OK && strcmp(v, "1") == 0) *flags = HID_TLF_REPLACE;
    else if (rerr == ESP_OK && strcmp(v, "keep") == 0) *flags = HID_TLF_KEEP;
    else if (rerr != ESP_ERR_NOT_FOUND) return "replace 只认 1（正在变化的手柄片段停在当前值）或 keep（接着跑）";
    const esp_err_t err = httpd_query_key_value(q, "tag", raw, sizeof(raw));
    if (err == ESP_ERR_NOT_FOUND) return NULL;
    if (err != ESP_OK || !url_decode(raw, tag, tag_size) || !hid_tag_valid(tag)) return TAG_BAD;
    return NULL;
}

static esp_err_t h_timeline_post(httpd_req_t *req)
{
    char *body;
    size_t len;
    if (read_body_psram(req, TL_BODY_MAX, &body, &len) != ESP_OK) return ESP_OK;   // 超长 413、哈希不符 400，已回复
    char tag[HID_TAG_MAX + 1];
    unsigned flags = 0;
    const char *qerr = timeline_query(req, tag, sizeof(tag), &flags);
    if (qerr) {
        free(body);
        return net_reply_error(req, 400, "bad_args", qerr);
    }
    if (len == 0 || len % HID_TL_REC_SIZE) {
        free(body);
        char msg[80];
        snprintf(msg, sizeof(msg), "体长 %u 字节，要是 %d 的倍数且不为 0", (unsigned)len, HID_TL_REC_SIZE);
        return net_reply_error(req, 400, "bad_action", msg);
    }
    const size_t n = len / HID_TL_REC_SIZE;
    uint32_t seq = 0;
    size_t bad = 0;
    const esp_err_t err = hid_submit_timeline_ex((const uint8_t *)body, n, HID_SRC_NET, tag[0] ? tag : NULL, flags, &seq, &bad);
    if (err == ESP_ERR_INVALID_ARG) {
        const char *why = bad < n ? hid_timeline_scan((const uint8_t *)body, n, &bad) : NULL;
        free(body);
        char msg[200];
        snprintf(msg, sizeof(msg), "第 %u 条记录：%s", (unsigned)(bad + 1), why ? why : "不合法");
        return net_reply_error(req, 400, "bad_action", msg);
    }
    if (err == ESP_ERR_NOT_SUPPORTED && bad < n) {
        const uint8_t op = ((const uint8_t *)body)[bad * HID_TL_REC_SIZE + 2];
        free(body);
        char msg[160];
        const bool pad = op >= HID_TL_PAD_DOWN && op <= HID_TL_PAD_DATA;
        snprintf(msg, sizeof(msg), "第 %u 条记录：%s", (unsigned)(bad + 1),
                 pad ? "手柄记录只在 USB 模式 xinput 里能用（stick usb xinput，会重启）"
                     : "USB 模式是 xinput：只有手柄，没有键盘鼠标（stick usb hid，会重启）");
        return net_reply_error(req, 409, "wrong_usb_mode", msg);
    }
    free(body);
    if (err != ESP_OK) return reply_submit_error(req, err);

    cJSON *root = cJSON_CreateObject();
    if (!root) return net_reply_error(req, 500, "no_memory", "");
    cJSON_AddBoolToObject(root, "ok", true);
    cJSON_AddNumberToObject(root, "seq", seq);
    cJSON_AddNumberToObject(root, "queued", (double)n);
    return net_reply_cjson(req, 200, root);
}

static esp_err_t h_arm(httpd_req_t *req)
{
    char *body;
    size_t len = 0;
    if (net_body_read_all(req, 128, &body, &len) != ESP_OK) return ESP_OK;
    int seconds = ARM_DEFAULT_S;
    bool ok = true;
    if (len > 0) {
        cJSON *j = cJSON_Parse(body);
        const cJSON *s = cJSON_GetObjectItemCaseSensitive(j, "seconds");
        if (!cJSON_IsObject(j)) ok = false;
        else if (s) ok = get_int(s, 1, 600, &seconds);
        cJSON_Delete(j);
    }
    free(body);
    if (!ok || hid_arm((uint32_t)seconds) != ESP_OK) {
        return net_reply_error(req, 400, "bad_seconds", "seconds 要写 1–600 的整数");
    }
    char out[48];
    snprintf(out, sizeof(out), "{\"ok\":true,\"armed_left_s\":%d}", seconds);
    return net_reply_json(req, 200, out);
}

// 急停并上锁；回复带急停后应用来源是否被暂停（主机据此提示「按一下 BOOT 恢复」，不必再查 GET /v1/hid）
static esp_err_t h_disarm(httpd_req_t *req)
{
    hid_stop("host");
    return net_reply_json(req, 200, hid_app_paused() ? "{\"ok\":true,\"app_paused\":true}" : "{\"ok\":true,\"app_paused\":false}");
}

// 正常收尾上锁：同租约到期，但不算急停（不记 stopped、不发 HID_STOPPED、不碰应用来源）；幂等
static esp_err_t h_lock(httpd_req_t *req)
{
    hid_lock();
    return net_reply_json(req, 200, hid_app_paused() ? "{\"ok\":true,\"app_paused\":true}" : "{\"ok\":true,\"app_paused\":false}");
}

// 手柄轮询探针（只在 USB 模式 xinput；要先解锁）：{"ms":100–10000}，入队就回复；结果在 GET /v1/hid 的 pad.probe
static esp_err_t h_pad_probe(httpd_req_t *req)
{
    char *body;
    if (net_body_read_all(req, 64, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    const cJSON *m = cJSON_GetObjectItemCaseSensitive(j, "ms");
    const double v = cJSON_IsNumber(m) ? m->valuedouble : -1;
    cJSON_Delete(j);
    if (v < HID_PROBE_MS_MIN || v > HID_PROBE_MS_MAX || v != (double)(int)v)
        return net_reply_error(req, 400, "bad_args", "ms 要写 100–10000 的整数");
    uint32_t seq = 0;
    const esp_err_t err = hid_pad_probe((uint16_t)v, &seq);
    if (err != ESP_OK) return reply_submit_error(req, err);
    char out[64];
    snprintf(out, sizeof(out), "{\"ok\":true,\"seq\":%lu,\"ms\":%d}", (unsigned long)seq, (int)v);
    return net_reply_json(req, 200, out);
}

static esp_err_t h_usb(httpd_req_t *req)
{
    char *body;
    if (net_body_read_all(req, 64, &body, NULL) != ESP_OK) return ESP_OK;
    cJSON *j = cJSON_Parse(body);
    free(body);
    const cJSON *m = cJSON_GetObjectItemCaseSensitive(j, "mode");
    int mode = -1;
    if (cJSON_IsString(m) && strcmp(m->valuestring, "hid") == 0) mode = HID_USB_HID;
    else if (cJSON_IsString(m) && strcmp(m->valuestring, "serial") == 0) mode = HID_USB_SERIAL;
    else if (cJSON_IsString(m) && strcmp(m->valuestring, "xinput") == 0) mode = HID_USB_XINPUT;
    cJSON_Delete(j);
    if (mode < 0) return net_reply_error(req, 400, "bad_mode", "mode 只能是 hid、serial 或 xinput");
    // 有人正在用 HID（网络来源解锁着，或队列里还有没发完的）时不切：免得一个程序在发，另一个把模式切走（站长 12-09）
    if (hid_armed() || hid_busy())
        return net_reply_error(req, 409, "busy", "HID 正在用（已解锁或还有没发完的动作）：先上锁（stick hid-lock）或等发完再切换");

    // 重启前松开一切（键盘鼠标松开、手柄回中）由关机钩子 hid_shutdown 做
    esp_err_t err = hid_usb_mode_set((hid_usb_mode_t)mode);
    if (err != ESP_OK) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    const char *name = hid_usb_mode_name((hid_usb_mode_t)mode);
    ESP_LOGW(TAG, "USB 模式改为 %s，重启生效", name);
    status_event(STATUS_REBOOTING, -1, name);
    char out[48];
    snprintf(out, sizeof(out), "{\"ok\":true,\"usb\":\"%s\"}", name);
    err = net_reply_json(req, 200, out);
    hid_schedule_restart(500);
    return err;
}

esp_err_t hid_api_register(void)
{
    esp_err_t err = net_route(HTTP_GET, "/v1/hid", NET_AUTH_HMAC, h_hid_get);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid", NET_AUTH_HMAC, h_hid_post);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid/timeline", NET_AUTH_HMAC, h_timeline_post);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid/arm", NET_AUTH_HMAC, h_arm);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid/disarm", NET_AUTH_HMAC, h_disarm);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid/lock", NET_AUTH_HMAC, h_lock);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/hid/pad_probe", NET_AUTH_HMAC, h_pad_probe);
    if (err == ESP_OK) err = net_route(HTTP_POST, "/v1/usb", NET_AUTH_HMAC, h_usb);
    if (err == ESP_OK) err = net_route(HTTP_GET, "/v1/button", NET_AUTH_HMAC, h_button_get);
    return err;
}
