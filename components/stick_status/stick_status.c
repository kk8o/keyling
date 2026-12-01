#include "stick_status.h"
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_timer.h"

static const char *TAG = "status";

#define MAX_LISTENERS 4
#define RECENT_MAX    16
#define QUEUE_DEPTH   32

static const status_info_t s_info[STATUS__COUNT] = {
#define STATUS(id, kind, view, prio, led, icon, text, text_en) \
    [STATUS_##id] = {#id, STATUS_KIND_##kind, STATUS_VIEW_##view, prio, text, text_en},
#include "status_map.def"
#undef STATUS
};

typedef struct {
    bool     on;
    int32_t  value;
    char     detail[STATUS_DETAIL_MAX];
    uint32_t since_ms;
} slot_t;

static slot_t s_slots[STATUS__COUNT];
static status_msg_t s_recent[RECENT_MAX];
static int s_recent_head, s_recent_count;
static struct { status_listener_t fn; void *ctx; } s_listeners[MAX_LISTENERS];
static int s_listener_count;
static SemaphoreHandle_t s_lock;
static QueueHandle_t s_queue;
static uint32_t s_dropped;

static uint32_t now_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static void copy_detail(char *dst, const char *src)
{
    if (!src) { dst[0] = 0; return; }
    strncpy(dst, src, STATUS_DETAIL_MAX - 1);
    dst[STATUS_DETAIL_MAX - 1] = 0;
}

static void status_task(void *arg)
{
    status_msg_t msg;
    for (;;) {
        if (xQueueReceive(s_queue, &msg, portMAX_DELAY) != pdTRUE) continue;
        xSemaphoreTake(s_lock, portMAX_DELAY);
        int n = s_listener_count;
        typeof(s_listeners) ls;
        memcpy(ls, s_listeners, sizeof(ls));
        xSemaphoreGive(s_lock);
        for (int i = 0; i < n; i++) ls[i].fn(&msg, ls[i].ctx);
    }
}

esp_err_t status_init(void)
{
    if (s_lock) return ESP_OK;
    s_lock = xSemaphoreCreateMutex();
    s_queue = xQueueCreate(QUEUE_DEPTH, sizeof(status_msg_t));
    if (!s_lock || !s_queue) return ESP_ERR_NO_MEM;
    if (xTaskCreatePinnedToCore(status_task, "status", 4096, NULL, 5, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    return ESP_OK;
}

static void post(const status_msg_t *m)
{
    if (xQueueSend(s_queue, m, 0) != pdTRUE) {
        s_dropped++;
        ESP_LOGW(TAG, "queue full, dropped %s", s_info[m->id].name);
    }
}

void status_set(status_id_t id, int32_t value, const char *detail)
{
    if (id >= STATUS__COUNT || !s_lock) return;
    status_msg_t m = {.id = id, .op = STATUS_OP_SET, .value = value, .t_ms = now_ms()};
    copy_detail(m.detail, detail);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    slot_t *s = &s_slots[id];
    bool same = s->on && s->value == value && strcmp(s->detail, m.detail) == 0;
    if (!same) {
        if (!s->on) s->since_ms = m.t_ms;
        s->on = true;
        s->value = value;
        memcpy(s->detail, m.detail, sizeof(s->detail));
    }
    xSemaphoreGive(s_lock);
    if (!same) post(&m);
}

void status_clear(status_id_t id)
{
    if (id >= STATUS__COUNT || !s_lock) return;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool was = s_slots[id].on;
    s_slots[id].on = false;
    xSemaphoreGive(s_lock);
    if (was) {
        status_msg_t m = {.id = id, .op = STATUS_OP_CLEAR, .value = -1, .t_ms = now_ms()};
        post(&m);
    }
}

void status_event(status_id_t id, int32_t value, const char *detail)
{
    if (id >= STATUS__COUNT || !s_lock) return;
    status_msg_t m = {.id = id, .op = STATUS_OP_EVENT, .value = value, .t_ms = now_ms()};
    copy_detail(m.detail, detail);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_recent[s_recent_head] = m;
    s_recent_head = (s_recent_head + 1) % RECENT_MAX;
    if (s_recent_count < RECENT_MAX) s_recent_count++;
    xSemaphoreGive(s_lock);
    ESP_LOGI(TAG, "event %s %ld %s", s_info[id].name, (long)value, m.detail);
    post(&m);
}

bool status_get(status_id_t id, int32_t *value, char *detail, size_t detail_len)
{
    if (id >= STATUS__COUNT || !s_lock) return false;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    slot_t s = s_slots[id];
    xSemaphoreGive(s_lock);
    if (value) *value = s.value;
    if (detail && detail_len) {
        strncpy(detail, s.detail, detail_len - 1);
        detail[detail_len - 1] = 0;
    }
    return s.on;
}

const status_info_t *status_info(status_id_t id)
{
    return id < STATUS__COUNT ? &s_info[id] : NULL;
}

esp_err_t status_subscribe(status_listener_t fn, void *ctx)
{
    if (!fn || !s_lock) return ESP_ERR_INVALID_STATE;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (s_listener_count >= MAX_LISTENERS) {
        xSemaphoreGive(s_lock);
        return ESP_ERR_NO_MEM;
    }
    s_listeners[s_listener_count].fn = fn;
    s_listeners[s_listener_count].ctx = ctx;
    s_listener_count++;
    // 补发当前置位的状态（直接在调用者线程里回调，保证订阅者先看到现状）
    slot_t snap[STATUS__COUNT];
    memcpy(snap, s_slots, sizeof(snap));
    xSemaphoreGive(s_lock);
    for (int i = 0; i < STATUS__COUNT; i++) {
        if (!snap[i].on) continue;
        status_msg_t m = {.id = i, .op = STATUS_OP_SET, .value = snap[i].value, .t_ms = snap[i].since_ms};
        memcpy(m.detail, snap[i].detail, sizeof(m.detail));
        fn(&m, ctx);
    }
    return ESP_OK;
}

// JSON 字符串转义写入
static size_t put_str(char *buf, size_t len, size_t pos, const char *s)
{
    if (pos < len) buf[pos] = '"';
    pos++;
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        char esc[8];
        const char *out = NULL;
        if (c == '"') out = "\\\"";
        else if (c == '\\') out = "\\\\";
        else if (c == '\n') out = "\\n";
        else if (c == '\t') out = "\\t";
        else if (c < 0x20) { snprintf(esc, sizeof(esc), "\\u%04x", c); out = esc; }
        if (out) {
            for (; *out; out++, pos++) if (pos < len) buf[pos] = *out;
        } else {
            if (pos < len) buf[pos] = (char)c;
            pos++;
        }
    }
    if (pos < len) buf[pos] = '"';
    return pos + 1;
}

static size_t put_raw(char *buf, size_t len, size_t pos, const char *s)
{
    for (; *s; s++, pos++) if (pos < len) buf[pos] = *s;
    return pos;
}

size_t status_json(char *buf, size_t len)
{
    if (!buf || len == 0 || !s_lock) return 0;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    slot_t snap[STATUS__COUNT];
    memcpy(snap, s_slots, sizeof(snap));
    status_msg_t recent[RECENT_MAX];
    int rc = s_recent_count, head = s_recent_head;
    memcpy(recent, s_recent, sizeof(recent));
    xSemaphoreGive(s_lock);

    char num[48];
    size_t p = put_raw(buf, len, 0, "{\"ok\":true,\"active\":[");
    bool first = true;
    for (int i = 0; i < STATUS__COUNT; i++) {
        if (!snap[i].on) continue;
        if (!first) p = put_raw(buf, len, p, ",");
        first = false;
        p = put_raw(buf, len, p, "{\"id\":");
        p = put_str(buf, len, p, s_info[i].name);
        snprintf(num, sizeof(num), ",\"value\":%ld,\"detail\":", (long)snap[i].value);
        p = put_raw(buf, len, p, num);
        p = put_str(buf, len, p, snap[i].detail);
        snprintf(num, sizeof(num), ",\"since_ms\":%lu}", (unsigned long)snap[i].since_ms);
        p = put_raw(buf, len, p, num);
    }
    p = put_raw(buf, len, p, "],\"recent\":[");
    for (int k = 0; k < rc; k++) {
        const status_msg_t *m = &recent[(head - rc + k + RECENT_MAX) % RECENT_MAX];
        if (k) p = put_raw(buf, len, p, ",");
        p = put_raw(buf, len, p, "{\"id\":");
        p = put_str(buf, len, p, s_info[m->id].name);
        snprintf(num, sizeof(num), ",\"value\":%ld,\"detail\":", (long)m->value);
        p = put_raw(buf, len, p, num);
        p = put_str(buf, len, p, m->detail);
        snprintf(num, sizeof(num), ",\"t_ms\":%lu}", (unsigned long)m->t_ms);
        p = put_raw(buf, len, p, num);
    }
    p = put_raw(buf, len, p, "]}");
    if (p >= len) {
        buf[len - 1] = 0;
        return 0;
    }
    buf[p] = 0;
    return p;
}
