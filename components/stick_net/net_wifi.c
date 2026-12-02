// Wi-Fi：记住的网络（最多 3 个）、选网与重试、APSTA 配网热点与配网页、mDNS（docs/interfaces.md 第 2 节）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "esp_netif.h"
#include "esp_event.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_heap_caps.h"
#include "esp_app_desc.h"
#include "nvs.h"
#include "mdns.h"
#include "stick_status.h"
#include "net_priv.h"

static const char *TAG = "net_wifi";

#define EV_DISCONNECTED (1u << 0)
#define EV_GOT_IP       (1u << 1)
#define EV_SAVE         (1u << 2)
#define EV_FORGET       (1u << 3)
#define EV_PROV         (1u << 4)
#define EV_STA_START    (1u << 5)
#define EV_DROP         (1u << 6)
#define EV_CONNECTED    (1u << 7)
#define EV_LEAVE        (1u << 8)   // 配网页「放弃，回到记住的网络」
#define EV_PROV_STOP    (1u << 9)   // 配网中再按住 BOOT 5 秒：退出配网

#define DROP_DELAY_MS    300     // 先让 HTTP 回复发出去再断
#define DROP_MAX_S       60

#define AP_STOP_DELAY_MS 10000
#define PROV_IDLE_MS     120000
#define PROV_PAGE_IDLE_MS 60000  // 手机连着热点、但配网页 1 分钟没动静：照常回去连记住的网络（不再为它停着）  // 联网状态下手动进的配网：热点没人连满 2 分钟就关
#define SAVE_DELAY_MS    1500    // 提交后先让回复到手机、页面换成进度，再切信道去连
#define NEXT_DELAY_MS    200     // 同一轮里换下一个网络
#define SAME_RETRIES     3       // 连着时掉线：先在原网络上重试 3 次（退避 1、2、4 秒），再扫描换网络
#define IP_TIMEOUT_MS    15000   // 连上路由器后多久拿不到 IP 算失败
#define BACKOFF_MAX_MS   10000

#define WLIST_VER  1
#define ROUND_MAX  (NET_WIFI_SLOTS + 1)   // 一轮最多试：候选 + 记住的

typedef struct {
    char     ssid[33];
    char     pass[65];
    uint8_t  channel;   // 上次连上的信道，0 = 不知道
    uint8_t  rsv;
    uint32_t last_ok;   // 上次连上的 Unix 时间，0 = 当时没校时
} wprof_t;

typedef struct {
    uint8_t ver, n, rsv[2];
    wprof_t p[NET_WIFI_SLOTS];   // [0] 最近连上
} wlist_t;

typedef enum { ATT_NONE, ATT_CONNECTING, ATT_GOT_AP, ATT_UP, ATT_FAILED } att_t;

static TaskHandle_t s_task;
static esp_netif_t *s_sta, *s_ap;
static uint32_t s_timeout_ms;
static volatile bool s_up, s_prov;
static volatile int s_ap_clients;
static volatile uint16_t s_disc_reason;
static char s_ip[16];
static char s_ap_pass[9];
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static volatile uint32_t s_drop_s;
static volatile int64_t s_prov_seen_ms;   // 配网页最近一次请求的时刻   // 故障注入：待执行的断网秒数（EV_DROP 时取走）

// 下面这些由 s_lk 保护（wifi 任务与 HTTP 任务都会碰）
static SemaphoreHandle_t s_lk;
static wlist_t s_list;
static wprof_t s_cand;               // 刚提交、还没连上的网络：只在内存，连上才进列表
static bool    s_have_cand;
static char    s_cur[33];            // 正在试或连着的网络
static bool    s_cur_cand;           // s_cur 是候选
static struct { att_t st; char ssid[33]; const char *reason; } s_att;   // 候选这次的结果（配网页看）

// 一轮要试的网络（只在 wifi 任务里用）
static char    s_round[ROUND_MAX][33];
static uint8_t s_round_n, s_round_pos;
static bool    s_round_fast;         // 按上次的信道快速连（不扫全信道）
static bool    s_round_near;         // 这一轮有网络不是「找不到」（密码不对、超时、拿不到 IP、连上过）：网络就在附近

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }

static void notify(uint32_t bits)
{
    if (s_task) xTaskNotify(s_task, bits, eSetBits);
}

#define LOCK()   xSemaphoreTake(s_lk, portMAX_DELAY)
#define UNLOCK() xSemaphoreGive(s_lk)

// ---------------- 记住的网络 ----------------
// NVS net 命名空间：wlist（本表）；ssid / pass 始终同步成表里第一个，旧内核与旧恢复固件照样能连。

static int list_find(const char *ssid)
{
    for (int i = 0; i < s_list.n; i++)
        if (strcmp(s_list.p[i].ssid, ssid) == 0) return i;
    return -1;
}

// 放到最前；表满挤掉最久没用的
static void list_promote(const wprof_t *pr)
{
    wprof_t tmp = *pr;
    int i = list_find(tmp.ssid);
    if (i < 0) i = s_list.n < NET_WIFI_SLOTS ? s_list.n++ : NET_WIFI_SLOTS - 1;
    memmove(&s_list.p[1], &s_list.p[0], (size_t)i * sizeof(wprof_t));
    s_list.p[0] = tmp;
    memset(&tmp, 0, sizeof(tmp));
}

static void list_remove(int i)
{
    memmove(&s_list.p[i], &s_list.p[i + 1], (size_t)(s_list.n - i - 1) * sizeof(wprof_t));
    s_list.n--;
    memset(&s_list.p[s_list.n], 0, sizeof(wprof_t));
}

static esp_err_t list_store(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open("net", NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    s_list.ver = WLIST_VER;
    if (s_list.n) {
        err = nvs_set_blob(h, "wlist", &s_list, sizeof(s_list));
        if (err == ESP_OK) err = nvs_set_str(h, "ssid", s_list.p[0].ssid);
        if (err == ESP_OK) err = nvs_set_str(h, "pass", s_list.p[0].pass);
    } else {
        nvs_erase_key(h, "wlist");
        nvs_erase_key(h, "ssid");
        nvs_erase_key(h, "pass");
    }
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

static void list_load(void)
{
    memset(&s_list, 0, sizeof(s_list));
    nvs_handle_t h;
    if (nvs_open("net", NVS_READONLY, &h) != ESP_OK) return;
    size_t len = sizeof(s_list);
    if (nvs_get_blob(h, "wlist", &s_list, &len) != ESP_OK || len != sizeof(s_list) ||
        s_list.ver != WLIST_VER || s_list.n > NET_WIFI_SLOTS) {
        memset(&s_list, 0, sizeof(s_list));
    }
    for (int i = 0; i < s_list.n; i++) {
        s_list.p[i].ssid[32] = 0;
        s_list.p[i].pass[64] = 0;
    }
    // 旧键：新固件第一次开机搬进来；回滚到旧内核时在那边配的网络也在这里（与表头不同就算最近）
    wprof_t old = {0};
    size_t l1 = sizeof(old.ssid), l2 = sizeof(old.pass);
    bool have_old = nvs_get_str(h, "ssid", old.ssid, &l1) == ESP_OK && old.ssid[0];
    if (have_old && nvs_get_str(h, "pass", old.pass, &l2) != ESP_OK) old.pass[0] = 0;
    nvs_close(h);
    if (have_old && (s_list.n == 0 || strcmp(s_list.p[0].ssid, old.ssid) || strcmp(s_list.p[0].pass, old.pass))) {
        int i = list_find(old.ssid);
        if (i >= 0) old.channel = s_list.p[i].channel, old.last_ok = s_list.p[i].last_ok;
        list_promote(&old);
        list_store();
        ESP_LOGI(TAG, "合并旧凭据，记住 %d 个网络", s_list.n);
    }
    memset(&old, 0, sizeof(old));
}

static bool have_creds(void)
{
    LOCK();
    bool r = s_list.n > 0 || s_have_cand;
    UNLOCK();
    return r;
}

// ---------------- 配网热点 ----------------

// 配网热点的密码：每台设备固定一个 8 位数字，第一次开热点时生成、存 NVS（net/ap_pass），以后一直用，
// 手机记住的热点密码就一直对（每次换密码时，手机记着同名热点的旧密码，扫码也可能连不上；12-03 站长定）。
// 全新安装擦了 NVS 才换。读写失败照常开热点，只是这次的密码不保存
static void ap_pass_load(void)
{
    nvs_handle_t h;
    size_t l = sizeof(s_ap_pass);
    bool ok = nvs_open("net", NVS_READONLY, &h) == ESP_OK;
    if (ok) {
        ok = nvs_get_str(h, "ap_pass", s_ap_pass, &l) == ESP_OK && strlen(s_ap_pass) == 8;
        nvs_close(h);
    }
    for (int i = 0; ok && i < 8; i++)
        if (s_ap_pass[i] < '0' || s_ap_pass[i] > '9') ok = false;
    if (ok) return;
    uint32_t r = esp_random() % 100000000u;
    snprintf(s_ap_pass, sizeof(s_ap_pass), "%08lu", (unsigned long)r);
    if (nvs_open("net", NVS_READWRITE, &h) == ESP_OK) {
        if (nvs_set_str(h, "ap_pass", s_ap_pass) != ESP_OK || nvs_commit(h) != ESP_OK)
            ESP_LOGW(TAG, "热点密码没存上，下次开热点会换一个");
        nvs_close(h);
    }
}

static void prov_start(void)
{
    if (s_prov) return;
    ap_pass_load();
    wifi_config_t ac = {0};
    const char *id = net_device_id();
    strncpy((char *)ac.ap.ssid, id, sizeof(ac.ap.ssid));
    ac.ap.ssid_len = strlen(id);
    strncpy((char *)ac.ap.password, s_ap_pass, sizeof(ac.ap.password));
    ac.ap.authmode = WIFI_AUTH_WPA2_PSK;
    ac.ap.max_connection = 2;
    ac.ap.channel = 1;
    ac.ap.pmf_cfg.required = false;
    esp_wifi_set_mode(WIFI_MODE_APSTA);
    esp_err_t err = esp_wifi_set_config(WIFI_IF_AP, &ac);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "ap config: %s", esp_err_to_name(err));
        return;
    }
    s_prov = true;
    net_portal_start();
    char detail[STATUS_DETAIL_MAX];
    snprintf(detail, sizeof(detail), "%s\t%s", id, s_ap_pass);
    status_set(STATUS_PROVISIONING, -1, detail);
    ESP_LOGI(TAG, "provisioning AP %s up", id);  // 密码只上屏幕，不进日志
}

static void prov_stop(void)
{
    if (!s_prov) return;
    esp_wifi_set_mode(WIFI_MODE_STA);
    s_prov = false;
    net_portal_stop();
    s_ap_clients = 0;
    memset(s_ap_pass, 0, sizeof(s_ap_pass));
    status_clear(STATUS_PROVISIONING);
    ESP_LOGI(TAG, "provisioning AP down");
}

bool net_wifi_provisioning(void) { return s_prov; }

// ---------------- 选网 ----------------

static const char *reason_name(uint16_t r, bool no_ip)
{
    if (no_ip) return "no_ip";
    switch (r) {
    case WIFI_REASON_AUTH_FAIL:
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_MIC_FAILURE:
        return "auth";
    case WIFI_REASON_NO_AP_FOUND:
    case WIFI_REASON_NO_AP_FOUND_W_COMPATIBLE_SECURITY:
    case WIFI_REASON_NO_AP_FOUND_IN_AUTHMODE_THRESHOLD:
    case WIFI_REASON_NO_AP_FOUND_IN_RSSI_THRESHOLD:
        return "not_found";
    default:
        return "timeout";
    }
}

// 按名字找凭据并发起连接；名字已被忘记返回 false
static bool connect_to(const char *ssid, bool fast)
{
    wifi_config_t wc = {0};
    bool found = true, cand = false;
    LOCK();
    const wprof_t *p = NULL;
    if (s_have_cand && strcmp(s_cand.ssid, ssid) == 0) p = &s_cand, cand = true;
    else {
        int i = list_find(ssid);
        if (i >= 0) p = &s_list.p[i];
    }
    if (!p) found = false;
    else {
        strncpy((char *)wc.sta.ssid, p->ssid, sizeof(wc.sta.ssid));
        strncpy((char *)wc.sta.password, p->pass, sizeof(wc.sta.password));
        wc.sta.threshold.authmode = p->pass[0] ? WIFI_AUTH_WPA_PSK : WIFI_AUTH_OPEN;
        if (fast && p->channel) {
            wc.sta.channel = p->channel;          // 先在上次的信道上找，找到就连，不扫全信道
            wc.sta.scan_method = WIFI_FAST_SCAN;
        } else {
            wc.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
        }
        strcpy(s_cur, p->ssid);
        s_cur_cand = cand;
        if (cand && s_att.st != ATT_NONE) s_att.st = ATT_CONNECTING;
    }
    UNLOCK();
    if (!found) return false;
    wc.sta.pmf_cfg.capable = true;
    wc.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    esp_wifi_set_config(WIFI_IF_STA, &wc);
    memset(&wc, 0, sizeof(wc));
    status_set(STATUS_WIFI_CONNECTING, -1, ssid);
    ESP_LOGI(TAG, "connecting %s%s", ssid, fast ? "（上次的信道）" : "");
    esp_wifi_connect();
    return true;
}

// 新的一轮：候选在前，然后按最近连上的顺序；scan 时只留附近看得到的（一个都看不到就全试，可能是隐藏网络）
static void round_build(bool scan, bool only_first)
{
    char names[ROUND_MAX][33];
    int n = 0;
    LOCK();
    const bool has_cand = s_have_cand;
    if (s_have_cand) strcpy(names[n++], s_cand.ssid);
    for (int i = 0; i < s_list.n && n < ROUND_MAX; i++)
        if (!s_have_cand || strcmp(s_list.p[i].ssid, s_cand.ssid)) strcpy(names[n++], s_list.p[i].ssid);
    UNLOCK();
    if (only_first && n > 1) n = 1;

    bool seen[ROUND_MAX] = {0}, any = false;
    if (scan && n > 1) {
        wifi_scan_config_t sc = {.show_hidden = false};
        if (esp_wifi_scan_start(&sc, true) == ESP_OK) {
            uint16_t cnt = 24;
            wifi_ap_record_t *recs = heap_caps_calloc(cnt, sizeof(*recs), MALLOC_CAP_SPIRAM);
            if (!recs) recs = calloc(cnt, sizeof(*recs));
            if (recs && esp_wifi_scan_get_ap_records(&cnt, recs) == ESP_OK) {
                for (int k = 0; k < n; k++)
                    for (int j = 0; j < cnt; j++)
                        if (strcmp(names[k], (const char *)recs[j].ssid) == 0) { seen[k] = any = true; break; }
            } else {
                esp_wifi_clear_ap_list();
            }
            free(recs);
        }
    }
    s_round_n = s_round_pos = 0;
    for (int k = 0; k < n; k++) {
        // 候选（第一个）总是试：页面要等它的结果
        bool cand_first = k == 0 && has_cand;
        if (any && !seen[k] && !cand_first) continue;
        strcpy(s_round[s_round_n++], names[k]);
    }
    s_round_fast = only_first;
    s_round_near = false;
}

// 试下一个；这一轮试完了就重新扫描开新一轮。没有可试的返回 false
static bool attempt_next(void)
{
    for (int guard = 0; guard < 2; guard++) {
        while (s_round_pos < s_round_n) {
            const char *ssid = s_round[s_round_pos++];
            if (connect_to(ssid, s_round_fast)) return true;
        }
        round_build(true, false);
    }
    return false;
}

// 连着的网络掉了：先只试它自己几次
static void round_same(void)
{
    char cur[33];
    LOCK();
    strcpy(cur, s_cur);
    UNLOCK();
    s_round_n = s_round_pos = 0;
    if (!cur[0]) return;
    for (int i = 0; i < SAME_RETRIES; i++) strcpy(s_round[s_round_n++], cur);
    s_round_fast = true;
    s_round_near = true;   // 刚连着的网络掉了：它就在附近
}

// 连上了：进表、排第一、记信道与时间
static void on_connected_ok(void)
{
    wifi_ap_record_t ap;
    uint8_t ch = esp_wifi_sta_get_ap_info(&ap) == ESP_OK ? ap.primary : 0;
    time_t t = time(NULL);
    LOCK();
    wprof_t pr = {0};
    const wprof_t *src = NULL;
    if (s_cur_cand && s_have_cand && strcmp(s_cand.ssid, s_cur) == 0) src = &s_cand;
    else {
        int i = list_find(s_cur);
        if (i >= 0) src = &s_list.p[i];
    }
    if (src) {
        pr = *src;
        if (ch) pr.channel = ch;
        if (t > 1700000000) pr.last_ok = (uint32_t)t;
        list_promote(&pr);
        memset(&pr, 0, sizeof(pr));
        if (src == &s_cand) {
            memset(&s_cand, 0, sizeof(s_cand));
            s_have_cand = false;
        }
        esp_err_t err = list_store();
        if (err != ESP_OK) ESP_LOGW(TAG, "存网络列表失败：%s", esp_err_to_name(err));
    }
    if (s_cur_cand && s_att.st != ATT_NONE) s_att.st = ATT_UP;
    s_cur_cand = false;
    UNLOCK();
}

// 这次没连上：候选的结果记给配网页；密码不对的候选直接丢掉
static void on_attempt_failed(uint16_t reason, bool no_ip)
{
    const char *why = reason_name(reason, no_ip);
    LOCK();
    if (s_cur_cand) {
        if (s_att.st != ATT_NONE) {
            s_att.st = ATT_FAILED;
            s_att.reason = why;
        }
        if (strcmp(why, "auth") == 0) {
            memset(&s_cand, 0, sizeof(s_cand));
            s_have_cand = false;
            s_cur_cand = false;
        }
    }
    UNLOCK();
    ESP_LOGW(TAG, "%s 没连上：%s（%u）", s_cur, why, reason);
}

// ---------------- 事件与管理任务 ----------------

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT) {
        switch (id) {
        case WIFI_EVENT_STA_START: notify(EV_STA_START); break;
        case WIFI_EVENT_STA_CONNECTED: notify(EV_CONNECTED); break;
        case WIFI_EVENT_STA_DISCONNECTED:
            s_disc_reason = ((wifi_event_sta_disconnected_t *)data)->reason;
            notify(EV_DISCONNECTED);
            break;
        case WIFI_EVENT_AP_STACONNECTED: s_ap_clients++; break;
        case WIFI_EVENT_AP_STADISCONNECTED: if (s_ap_clients > 0) s_ap_clients--; break;
        default: break;
        }
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = data;
        portENTER_CRITICAL(&s_mux);
        snprintf(s_ip, sizeof(s_ip), IPSTR, IP2STR(&e->ip_info.ip));
        portEXIT_CRITICAL(&s_mux);
        notify(EV_GOT_IP);
    }
}

static void wifi_task(void *arg)
{
    int64_t next_at = 0, offline_since = now_ms(), ap_stop_at = 0, assoc_at = 0, prov_idle_since = 0;
    int64_t drop_at = 0, drop_until = 0;   // 故障注入：何时断、断到何时
    uint32_t backoff = 1000;
    bool force_once = false, no_ip = false, own_disc = false;
    for (;;) {
        uint32_t ev = 0;
        xTaskNotifyWait(0, UINT32_MAX, &ev, pdMS_TO_TICKS(500));
        int64_t now = now_ms();

        if (ev & EV_STA_START) {
            if (have_creds()) {
                round_build(false, true);   // 开机先按上次的信道直连最近那个，约 1 秒
                next_at = now;
            } else {
                status_set(STATUS_WIFI_OFFLINE, -1, NULL);
            }
        }
        if (ev & EV_CONNECTED) {
            assoc_at = now;
            s_round_near = true;
            LOCK();
            if (s_cur_cand && s_att.st == ATT_CONNECTING) s_att.st = ATT_GOT_AP;
            UNLOCK();
        }
        if (ev & EV_GOT_IP) {
            s_up = true;
            backoff = 1000;
            next_at = assoc_at = 0;
            s_round_n = s_round_pos = 0;
            on_connected_ok();
            char ip[16];
            portENTER_CRITICAL(&s_mux);
            memcpy(ip, s_ip, sizeof(ip));
            portEXIT_CRITICAL(&s_mux);
            status_clear(STATUS_WIFI_CONNECTING);
            status_clear(STATUS_WIFI_OFFLINE);
            status_set(STATUS_WIFI_UP, -1, ip);
            ESP_LOGI(TAG, "up %s %s", s_cur, ip);
            if (s_prov) ap_stop_at = now + AP_STOP_DELAY_MS;
        }
        if (ev & EV_DISCONNECTED) {
            const uint16_t reason = s_disc_reason;
            const bool was_up = s_up;
            if (s_up) offline_since = now;
            s_up = false;
            assoc_at = 0;
            status_clear(STATUS_WIFI_UP);
            if (own_disc) {
                own_disc = false;   // 自己断开的（换网络、忘记）：不算失败；下一次尝试开始时也会清掉
            } else if (was_up) {
                round_same();
                backoff = 1000;
                next_at = now + backoff;
            } else {
                on_attempt_failed(reason, no_ip);
                if (no_ip || strcmp(reason_name(reason, false), "not_found") != 0) s_round_near = true;
                // 扫全信道的一整轮里记住的网络都「找不到」：这里没有它们（换了地方），马上开配网，
                // 不等 sta_timeout_s（那是给网络在附近却暂时连不上的，比如路由器在重启）。热点开着照常在后台找
                if (s_round_pos >= s_round_n && !s_round_fast && !s_round_near && !s_prov && !drop_until) {
                    ESP_LOGI(TAG, "记住的网络都不在附近，开配网");
                    prov_start();
                }
                if (s_round_pos < s_round_n) {
                    next_at = now + NEXT_DELAY_MS;
                } else {
                    next_at = now + backoff;   // 一轮都没连上：退避后重新扫描
                    backoff = backoff * 2 > BACKOFF_MAX_MS ? BACKOFF_MAX_MS : backoff * 2;
                }
            }
            no_ip = false;
            if (have_creds()) {
                char cur[33];
                LOCK();
                strcpy(cur, s_cur);
                UNLOCK();
                status_set(STATUS_WIFI_CONNECTING, -1, cur);
            } else {
                status_clear(STATUS_WIFI_CONNECTING);
                status_set(STATUS_WIFI_OFFLINE, -1, NULL);
                next_at = 0;
            }
        }
        if (ev & EV_SAVE) {
            LOCK();
            s_cur_cand = false;
            UNLOCK();
            round_build(false, true);    // 候选排在最前，只试它；失败后下一轮再扫描、带上记住的
            backoff = 1000;
            own_disc = true;
            s_up = false;
            assoc_at = 0;
            status_clear(STATUS_WIFI_UP);
            status_clear(STATUS_WIFI_OFFLINE);
            esp_wifi_disconnect();
            next_at = now + SAVE_DELAY_MS;
            force_once = true;  // 刚提交：手机连着热点也先试一次，热点会跟着换信道
            offline_since = now;
        }
        if (ev & EV_FORGET) {
            s_up = false;
            next_at = assoc_at = 0;
            s_round_n = s_round_pos = 0;
            own_disc = true;
            esp_wifi_disconnect();
            status_clear(STATUS_WIFI_UP);
            status_clear(STATUS_WIFI_CONNECTING);
            status_set(STATUS_WIFI_OFFLINE, -1, NULL);
            prov_start();
        }
        if (ev & EV_PROV) prov_start();
        // 退出配网（再按住 BOOT 5 秒）或配网页「回到记住的网络」：连着就关热点，没连着就马上去连记住的
        if (ev & (EV_LEAVE | EV_PROV_STOP)) {
            if (s_up) {
                if (ev & EV_PROV_STOP) prov_stop();
                else ap_stop_at = now + SAVE_DELAY_MS;   // 先让回复到手机
            } else if (have_creds()) {
                if (ev & EV_PROV_STOP) prov_stop();
                round_build(false, false);
                backoff = 1000;
                next_at = now + ((ev & EV_LEAVE) ? SAVE_DELAY_MS : 0);
                force_once = true;
                offline_since = now;
            } else if (ev & EV_PROV_STOP) {
                prov_stop();   // 一个都没记住：关了也会马上再开（下面「连不上就开配网」）
            }
            ESP_LOGI(TAG, "%s", (ev & EV_PROV_STOP) ? "退出配网（按住 BOOT）" : "配网页：回到记住的网络");
        }
        if (ev & EV_DROP) {
            drop_at = now + DROP_DELAY_MS;
            drop_until = drop_at + (int64_t)s_drop_s * 1000;
        }
        if (drop_at && now >= drop_at) {
            drop_at = 0;
            ESP_LOGW(TAG, "故障注入：断网 %u 秒", (unsigned)s_drop_s);
            esp_wifi_disconnect();
        }
        const bool dropping = drop_until && now < drop_until;
        if (drop_until && !dropping) {   // 断网结束：马上重连原网络，配网超时从现在算
            drop_until = 0;
            ESP_LOGW(TAG, "故障注入结束，重连");
            round_same();
            backoff = 1000;
            next_at = now;
            offline_since = now;
        }
        // 连上路由器却一直拿不到 IP：断开，按失败处理
        if (assoc_at && !s_up && now - assoc_at >= IP_TIMEOUT_MS) {
            assoc_at = 0;
            no_ip = true;
            esp_wifi_disconnect();
        }

        // 重连：配网页有人连着热点时不扫信道，免得把手机踢掉
        if (!dropping && !drop_at && next_at && now >= next_at && !s_up) {
            if (s_prov && s_ap_clients > 0 && !force_once && now - s_prov_seen_ms < PROV_PAGE_IDLE_MS) {
                next_at = now + 5000;
            } else {
                next_at = 0;
                force_once = false;
                own_disc = false;
                no_ip = false;
                if (!attempt_next()) {
                    status_clear(STATUS_WIFI_CONNECTING);
                    status_set(STATUS_WIFI_OFFLINE, -1, NULL);
                }
            }
        }
        // 连不上就开配网
        if (!dropping && !drop_at && !s_up && !s_prov) {
            if (!have_creds() || now - offline_since >= (int64_t)s_timeout_ms) prov_start();
        }
        // 联网时手动进的配网（按住 BOOT 5 秒）：没人连热点满 2 分钟就关，不然热点会一直开着
        if (s_prov && s_up && s_ap_clients == 0) {
            if (!prov_idle_since) prov_idle_since = now;
            else if (now - prov_idle_since >= PROV_IDLE_MS) {
                prov_idle_since = 0;
                ESP_LOGI(TAG, "配网热点 2 分钟没人连，关掉");
                prov_stop();
            }
        } else {
            prov_idle_since = 0;
        }
        if (ap_stop_at && now >= ap_stop_at) {
            ap_stop_at = 0;
            if (s_up) prov_stop();
        }
    }
}

esp_err_t net_wifi_start(uint32_t sta_timeout_s)
{
    s_timeout_ms = sta_timeout_s * 1000;
    s_lk = xSemaphoreCreateMutex();
    if (!s_lk) return ESP_ERR_NO_MEM;
    s_sta = esp_netif_create_default_wifi_sta();
    s_ap = esp_netif_create_default_wifi_ap();
    net_portal_init(s_ap);
    esp_netif_set_hostname(s_sta, net_device_id());

    wifi_init_config_t ic = WIFI_INIT_CONFIG_DEFAULT();
    esp_err_t err = esp_wifi_init(&ic);
    if (err != ESP_OK) return err;
    esp_wifi_set_storage(WIFI_STORAGE_RAM);  // 凭据由我们自己存在 NVS net 命名空间
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, NULL);

    list_load();
    esp_wifi_set_mode(WIFI_MODE_STA);

    if (xTaskCreatePinnedToCore(wifi_task, "net_wifi", 4096, NULL, 5, &s_task, 0) != pdPASS) return ESP_ERR_NO_MEM;
    err = esp_wifi_start();
    // 设备常插 USB 供电，关掉 modem sleep：默认省电时每 300–400 ms 才收一次包，请求延迟约 100 ms 且抖动大
    if (err == ESP_OK) esp_wifi_set_ps(WIFI_PS_NONE);
    return err;
}

esp_err_t net_wifi_save(const char *ssid, const char *pass)
{
    if (!ssid || !ssid[0] || strlen(ssid) > 32 || (pass && strlen(pass) > 64)) return ESP_ERR_INVALID_ARG;
    if (pass && pass[0] && strlen(pass) < 8) return ESP_ERR_INVALID_ARG;
    if (!s_lk) return ESP_ERR_INVALID_STATE;
    LOCK();
    memset(&s_cand, 0, sizeof(s_cand));
    strcpy(s_cand.ssid, ssid);
    strcpy(s_cand.pass, pass ? pass : "");
    int i = list_find(ssid);   // 记住过的：带上它的信道
    if (i >= 0) s_cand.channel = s_list.p[i].channel, s_cand.last_ok = s_list.p[i].last_ok;
    s_have_cand = true;
    s_att.st = ATT_CONNECTING;
    strcpy(s_att.ssid, ssid);
    s_att.reason = NULL;
    UNLOCK();
    status_event(STATUS_WIFI_SAVED, -1, ssid);
    notify(EV_SAVE);
    return ESP_OK;
}

esp_err_t net_wifi_drop(uint32_t seconds)
{
    if (seconds < 1 || seconds > DROP_MAX_S) return ESP_ERR_INVALID_ARG;
    if (!s_task || !s_up) return ESP_ERR_INVALID_STATE;
    s_drop_s = seconds;
    notify(EV_DROP);
    return ESP_OK;
}

esp_err_t net_wifi_forget(const char *ssid)
{
    if (!s_lk) return ESP_ERR_INVALID_STATE;
    esp_err_t err = ESP_OK;
    LOCK();
    if (ssid) {
        int i = list_find(ssid);
        bool cand = s_have_cand && strcmp(s_cand.ssid, ssid) == 0;
        if (i < 0 && !cand) err = ESP_ERR_NOT_FOUND;
        else {
            if (i >= 0) {
                list_remove(i);
                err = list_store();
            }
            if (cand) {
                memset(&s_cand, 0, sizeof(s_cand));
                s_have_cand = false;
            }
        }
    } else {
        memset(&s_list, 0, sizeof(s_list));
        memset(&s_cand, 0, sizeof(s_cand));
        s_have_cand = false;
        s_att.st = ATT_NONE;
        err = list_store();
    }
    UNLOCK();
    if (!ssid) notify(EV_FORGET);   // 忘记一个：连着的就先连着，下次掉线不再回来
    return err;
}

esp_err_t net_provision_stop(void)
{
    if (!s_task) return ESP_ERR_INVALID_STATE;
    notify(EV_PROV_STOP);
    return ESP_OK;
}

esp_err_t net_provision_start(void)
{
    if (!s_task) return ESP_ERR_INVALID_STATE;
    notify(EV_PROV);
    return ESP_OK;
}

bool net_is_up(void) { return s_up; }

esp_err_t net_ip(char *buf, size_t len)
{
    if (!s_up) return ESP_ERR_INVALID_STATE;
    portENTER_CRITICAL(&s_mux);
    strncpy(buf, s_ip, len - 1);
    buf[len - 1] = 0;
    portEXIT_CRITICAL(&s_mux);
    return ESP_OK;
}

static int rssi_now(void)
{
    wifi_ap_record_t ap;
    return s_up && esp_wifi_sta_get_ap_info(&ap) == ESP_OK ? ap.rssi : 0;
}

void net_wifi_info(cJSON *wifi)
{
    char cur[33] = {0};
    int known = 0;
    if (s_lk) {
        LOCK();
        if (s_list.n || s_have_cand) strcpy(cur, s_cur[0] ? s_cur : (s_list.n ? s_list.p[0].ssid : s_cand.ssid));
        known = s_list.n;
        UNLOCK();
    }
    if (cur[0]) cJSON_AddStringToObject(wifi, "ssid", cur);
    else cJSON_AddNullToObject(wifi, "ssid");
    int rssi = rssi_now();
    if (rssi) cJSON_AddNumberToObject(wifi, "rssi", rssi);
    else cJSON_AddNullToObject(wifi, "rssi");
    char ip[16];
    if (net_ip(ip, sizeof(ip)) == ESP_OK) cJSON_AddStringToObject(wifi, "ip", ip);
    else cJSON_AddNullToObject(wifi, "ip");
    cJSON_AddBoolToObject(wifi, "provisioning", s_prov);
    cJSON_AddNumberToObject(wifi, "known", known);
}

// 记住的网络（不含密码）：[{"ssid":..,"last_ok":Unix|null,"channel":n|null}]，最近连上的在前
void net_wifi_known(cJSON *arr)
{
    if (!s_lk) return;
    LOCK();
    for (int i = 0; i < s_list.n; i++) {
        cJSON *o = cJSON_CreateObject();
        cJSON_AddStringToObject(o, "ssid", s_list.p[i].ssid);
        if (s_list.p[i].last_ok) cJSON_AddNumberToObject(o, "last_ok", s_list.p[i].last_ok);
        else cJSON_AddNullToObject(o, "last_ok");
        if (s_list.p[i].channel) cJSON_AddNumberToObject(o, "channel", s_list.p[i].channel);
        else cJSON_AddNullToObject(o, "channel");
        cJSON_AddItemToArray(arr, o);
    }
    UNLOCK();
}

const char *net_wifi_current(char *buf, size_t len)
{
    if (!s_up || !s_lk) return NULL;
    LOCK();
    strncpy(buf, s_cur, len - 1);
    buf[len - 1] = 0;
    UNLOCK();
    return buf;
}

// ---------------- mDNS ----------------

esp_err_t net_mdns_start(void)
{
    esp_err_t err = mdns_init();
    if (err != ESP_OK) return err;
    const char *id = net_device_id();
    mdns_hostname_set(id);
    char inst[48];   // 局域网里显示的名字；主机名与 TXT 的 id 不变（host/stick/discover.py 认 id）
    snprintf(inst, sizeof(inst), "Keyling %s", id);
    mdns_instance_name_set(inst);
    const esp_app_desc_t *d = esp_app_get_description();
    char build[17];
    esp_app_get_elf_sha256(build, sizeof(build));
    mdns_txt_item_t txt[] = {
        {"id", id},
        {"mode", g_net_mode},
        {"ver", d->version},
        {"build", build},
        {"api", "1"},
    };
    return mdns_service_add(inst, "_stick", "_tcp", 80, txt, sizeof(txt) / sizeof(txt[0]));
}

esp_err_t net_mdns_txt_set(const char *key, const char *value)
{
    return mdns_service_txt_item_set("_stick", "_tcp", key, value);
}

// ---------------- 配网页 ----------------
// 页面源文件 prov.html，构建时 gzip 后嵌进固件（CMakeLists.txt）

extern const uint8_t prov_gz_start[] asm("_binary_prov_html_gz_start");
extern const uint8_t prov_gz_end[] asm("_binary_prov_html_gz_end");

// 不在配网期间：交给静态网页（内核的 /fs/www）；没有就只回设备编号
// 配网页与 /prov/* 只给连在设备热点上的人：联网时按住 BOOT 进配网、配网连上后的几秒里，
// 局域网里的人不经鉴权就能忘掉记住的网络、让设备去连别的网（docs/interfaces.md 第 2 节）
static bool prov_here(httpd_req_t *req) { return s_prov && net_portal_via_ap(req); }

static esp_err_t prov_refuse(httpd_req_t *req)
{
    if (!s_prov) return net_reply_error(req, 404, "not_found", "不在配网状态");
    return net_reply_error(req, 403, "not_ap", "配网接口只能从设备热点上用");
}

static esp_err_t h_root(httpd_req_t *req)
{
    if (net_portal_redirect(req, true)) return ESP_OK;   // 手机的联网探测打到别的域名的 /：跳配网页，不算配网页的动静
    const bool prov = prov_here(req);                     // 局域网里来的照常给设备网页，配网页只给热点上的人
    if (prov) s_prov_seen_ms = now_ms();
    const net_handler_t www = net_static_handler();
    if (!prov && www) return www(req);
    httpd_resp_set_type(req, "text/html; charset=utf-8");
    if (!prov) {
        char buf[96];
        snprintf(buf, sizeof(buf), "<!doctype html><meta charset=utf-8><title>%s</title>%s", net_device_id(), net_device_id());
        return httpd_resp_send(req, buf, HTTPD_RESP_USE_STRLEN);
    }
    httpd_resp_set_hdr(req, "Content-Encoding", "gzip");
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    return httpd_resp_send(req, (const char *)prov_gz_start, prov_gz_end - prov_gz_start);
}

static int cmp_rssi(const void *a, const void *b)
{
    return ((const wifi_ap_record_t *)b)->rssi - ((const wifi_ap_record_t *)a)->rssi;
}

static esp_err_t h_scan(httpd_req_t *req)
{
    if (!prov_here(req)) return prov_refuse(req);
    s_prov_seen_ms = now_ms();
    wifi_scan_config_t sc = {.show_hidden = false};
    esp_err_t err = esp_wifi_scan_start(&sc, true);
    if (err != ESP_OK) return net_reply_error(req, 503, "scan_busy", "设备正在连接网络，稍后再扫描");
    uint16_t n = 20;
    wifi_ap_record_t *recs = calloc(n, sizeof(*recs));
    if (!recs) {
        esp_wifi_clear_ap_list();
        return net_reply_error(req, 500, "no_memory", "");
    }
    esp_wifi_scan_get_ap_records(&n, recs);
    qsort(recs, n, sizeof(*recs), cmp_rssi);
    cJSON *root = cJSON_CreateObject();
    cJSON_AddBoolToObject(root, "ok", true);
    cJSON *arr = cJSON_AddArrayToObject(root, "networks");
    for (int i = 0; i < n; i++) {
        const char *ssid = (const char *)recs[i].ssid;
        if (!ssid[0]) continue;
        bool dup = false;
        for (int j = 0; j < i; j++) if (strcmp(ssid, (const char *)recs[j].ssid) == 0) dup = true;
        if (dup) continue;
        cJSON *o = cJSON_CreateObject();
        cJSON_AddStringToObject(o, "ssid", ssid);
        cJSON_AddNumberToObject(o, "rssi", recs[i].rssi);
        cJSON_AddBoolToObject(o, "secure", recs[i].authmode != WIFI_AUTH_OPEN);
        cJSON_AddItemToArray(arr, o);
    }
    free(recs);
    return net_reply_cjson(req, 200, root);
}

// 配网页轮询：候选这次的结果优先；没有候选就看连没连着
static esp_err_t h_prov_status(httpd_req_t *req)
{
    if (!prov_here(req)) return prov_refuse(req);
    s_prov_seen_ms = now_ms();
    cJSON *root = cJSON_CreateObject();
    cJSON_AddBoolToObject(root, "ok", true);
    cJSON_AddStringToObject(root, "id", net_device_id());
    static const char *const ST[] = {"idle", "connecting", "got_ap", "up", "failed"};
    att_t st;
    char ssid[33];
    const char *reason;
    LOCK();
    st = s_att.st;
    strcpy(ssid, s_att.ssid);
    reason = s_att.reason;
    if (st == ATT_NONE || st == ATT_UP) {
        st = s_up ? ATT_UP : ATT_NONE;
        strcpy(ssid, s_up ? s_cur : "");
    }
    UNLOCK();
    cJSON_AddStringToObject(root, "state", ST[st]);
    if (ssid[0]) cJSON_AddStringToObject(root, "ssid", ssid);
    else cJSON_AddNullToObject(root, "ssid");
    if (st == ATT_FAILED && reason) cJSON_AddStringToObject(root, "reason", reason);
    else cJSON_AddNullToObject(root, "reason");
    char ip[16];
    if (st == ATT_UP && net_ip(ip, sizeof(ip)) == ESP_OK) {
        cJSON_AddStringToObject(root, "ip", ip);
        cJSON_AddNumberToObject(root, "rssi", rssi_now());
    }
    net_wifi_known(cJSON_AddArrayToObject(root, "known"));
    cJSON_AddNumberToObject(root, "max", NET_WIFI_SLOTS);
    if (g_net_lang_get) {
        bool chosen = false;
        cJSON_AddStringToObject(root, "lang", g_net_lang_get(&chosen));
        cJSON_AddBoolToObject(root, "lang_chosen", chosen);
    }
    return net_reply_cjson(req, 200, root);
}

// application/x-www-form-urlencoded 解码，原地
static void url_decode(char *s)
{
    char *o = s;
    for (; *s; s++) {
        if (*s == '+') {
            *o++ = ' ';
        } else if (*s == '%' && s[1] && s[2]) {
            char h[3] = {s[1], s[2], 0};
            *o++ = (char)strtol(h, NULL, 16);
            s += 2;
        } else {
            *o++ = *s;
        }
    }
    *o = 0;
}

static bool form_get(const char *body, const char *key, char *out, size_t len)
{
    size_t kl = strlen(key);
    const char *p = body;
    while (p && *p) {
        if (strncmp(p, key, kl) == 0 && p[kl] == '=') {
            p += kl + 1;
            const char *e = strchr(p, '&');
            size_t n = e ? (size_t)(e - p) : strlen(p);
            if (n >= len * 3) return false;
            char tmp[200];
            if (n >= sizeof(tmp)) return false;
            memcpy(tmp, p, n);
            tmp[n] = 0;
            url_decode(tmp);
            if (strlen(tmp) >= len) return false;
            strcpy(out, tmp);
            return true;
        }
        p = strchr(p, '&');
        if (p) p++;
    }
    return false;
}

static esp_err_t h_prov_wifi(httpd_req_t *req)
{
    if (!prov_here(req)) return prov_refuse(req);
    s_prov_seen_ms = now_ms();
    char *body;
    if (net_body_read_all(req, 512, &body, NULL) != ESP_OK) return ESP_OK;
    char ssid[33] = {0}, pass[65] = {0};
    bool ok = form_get(body, "ssid", ssid, sizeof(ssid));
    form_get(body, "pass", pass, sizeof(pass));
    memset(body, 0, strlen(body));
    free(body);
    esp_err_t err = ok ? net_wifi_save(ssid, pass) : ESP_ERR_INVALID_ARG;
    memset(pass, 0, sizeof(pass));
    if (err != ESP_OK) return net_reply_error(req, 400, "bad_wifi", "网络名称 1–32 字节；密码留空或 8–64 位");
    return net_reply_ok(req);
}

static esp_err_t h_prov_forget(httpd_req_t *req)
{
    if (!prov_here(req)) return prov_refuse(req);
    s_prov_seen_ms = now_ms();
    char *body;
    if (net_body_read_all(req, 128, &body, NULL) != ESP_OK) return ESP_OK;
    char ssid[33] = {0};
    bool ok = form_get(body, "ssid", ssid, sizeof(ssid)) && ssid[0];
    free(body);
    if (!ok) return net_reply_error(req, 400, "bad_args", "缺网络名称");
    esp_err_t err = net_wifi_forget(ssid);
    if (err == ESP_ERR_NOT_FOUND) return net_reply_error(req, 404, "not_found", "没记住这个网络");
    if (err != ESP_OK) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    return net_reply_ok(req);
}

// 「放弃，回到记住的网络」：丢掉候选，连着就 1.5 秒后关热点，没连着就马上去连记住的（手机会被踢下热点）
static esp_err_t h_prov_leave(httpd_req_t *req)
{
    if (!prov_here(req)) return prov_refuse(req);
    s_prov_seen_ms = now_ms();
    char *body;
    if (net_body_read_all(req, 64, &body, NULL) != ESP_OK) return ESP_OK;
    free(body);
    LOCK();
    memset(&s_cand, 0, sizeof(s_cand));
    s_have_cand = false;
    s_cur_cand = false;
    s_att.st = ATT_NONE;
    UNLOCK();
    esp_err_t err = net_reply_ok(req);
    notify(EV_LEAVE);
    return err;
}

// 配网页设界面语言（表单 lang=zh|en）：页面按手机语言先设一次、人点切换时再设；设备屏幕立即换
static esp_err_t h_prov_lang(httpd_req_t *req)
{
    if (!prov_here(req)) return prov_refuse(req);
    s_prov_seen_ms = now_ms();
    char *body;
    if (net_body_read_all(req, 64, &body, NULL) != ESP_OK) return ESP_OK;
    char lang[8] = {0};
    bool ok = form_get(body, "lang", lang, sizeof(lang));
    free(body);
    if (!g_net_lang_set) return net_reply_error(req, 404, "not_found", "不支持设语言");
    esp_err_t err = ok ? g_net_lang_set(lang) : ESP_ERR_INVALID_ARG;
    if (err == ESP_ERR_INVALID_ARG) return net_reply_error(req, 400, "bad_lang", "lang 要是 zh 或 en");
    if (err != ESP_OK) return net_reply_error(req, 500, "nvs", esp_err_to_name(err));
    return net_reply_ok(req);
}

void net_prov_routes(void)
{
    net_route(HTTP_GET, "/", NET_AUTH_OPEN, h_root);
    net_route(HTTP_GET, "/prov/scan", NET_AUTH_OPEN, h_scan);
    net_route(HTTP_GET, "/prov/status", NET_AUTH_OPEN, h_prov_status);
    net_route(HTTP_POST, "/prov/wifi", NET_AUTH_OPEN, h_prov_wifi);
    net_route(HTTP_POST, "/prov/forget", NET_AUTH_OPEN, h_prov_forget);
    net_route(HTTP_POST, "/prov/leave", NET_AUTH_OPEN, h_prov_leave);
    net_route(HTTP_POST, "/prov/lang", NET_AUTH_OPEN, h_prov_lang);
}
