// 网络底座：Wi-Fi（STA + 配网热点）、mDNS、HTTP 服务与 HMAC 鉴权、/v1/info 等通用接口。
// 协议见 docs/interfaces.md 第 2–4 节。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "esp_http_server.h"
#include "cJSON.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const char *mode;          // "kernel" / "rescue"：写进 mDNS TXT 与 /v1/info
    uint32_t    sta_timeout_s; // 连不上多久开配网热点；0 = 默认 60
    // 界面语言（配网页用，见 interfaces.md 第 2 节）：由 stick_core 接到 stick_ui；都可为 NULL（配网页就不显示语言）
    const char *(*lang_get)(bool *chosen);   // 当前 "zh" / "en"；*chosen = 有没有人选过
    esp_err_t   (*lang_set)(const char *code); // ESP_ERR_INVALID_ARG = 不认识
} net_config_t;

// 调用前：nvs_flash_init、esp_netif_init、esp_event_loop_create_default、status_init 都已完成。
// 起 Wi-Fi、mDNS、HTTP 服务（80 端口），注册 /v1/info、/v1/nonce、/v1/status、/v1/reboot、
// /v1/identify、/v1/wifi、/v1/wifi/forget 与配网页。之后各组件再用 net_route 加自己的接口。
esp_err_t net_start(const net_config_t *cfg);

// "stick-a1b2c3"，net_start 之前也可用
const char *net_device_id(void);
// 这次开机的原因：poweron、sw、panic、int_wdt、task_wdt、wdt、brownout、deepsleep、other（同 /v1/info）
const char *net_reset_reason(void);

// 重启原因（谁发起的这次重启）：各重启点在重启前调用，下次开机从 /v1/info 的 restart_cause 与黑匣子文件名看。
// cause 只收小写字母与下划线、1–12 个字符，不合规的忽略（打一行警告）；后记的覆盖先记的。
// 存 RTC 不掉电内存（带魔数与校验）：软件重启、崩溃、看门狗复位后还在，断电清空。net_start 之前也可调用。
// 记下后 5 秒还没重启的自动作废（那次重启没成），所以要紧挨着重启调用（之后安排的延迟重启 ≤ 5 秒）。
// 现用的词：ota（OTA 写完重启）、switch（切引导分区）、rollback（回滚）、unconfirmed（新内核没确认自动回滚）、net（/v1/reboot）、console（串口）、
// usb（切 USB 模式）、crash_test（/v1/debug/crash 故障注入）、crash_loop（连续崩溃进恢复固件）。
#define NET_RESTART_CAUSE_MAX 12
void net_set_restart_cause(const char *cause);
// 最近 5 秒内记下、还没重启的原因；没有返回 NULL（给通用重启路径兜底：调用方没记过才记自己的；
// 记了却没重启成的，过 5 秒自动不算）
const char *net_restart_cause_pending(void);
// 上一次开机重启前记下的原因：这次开机是软件重启、崩溃或看门狗复位且有记录时是那个词，否则 NULL
const char *net_restart_cause(void);
// 这次开机原因的完整写法（黑匣子文件名用）：net_reset_reason()，有记录时接「_原因」，如 sw_ota、panic_crash_test。
// buf 至少 24 字节（最长 task_wdt_ + 12 = 21）。返回 buf。
const char *net_boot_reason_full(char *buf, size_t len);

bool net_is_up(void);
// 当前 STA IP，没联网返回 ESP_ERR_INVALID_STATE
esp_err_t net_ip(char *buf, size_t len);
// 手动进配网（按住 BOOT 5 秒、/v1/wifi/forget 用）
esp_err_t net_provision_start(void);
// 退出配网（配网中再按住 BOOT 5 秒）：连着网就关热点；没连着就马上去连记住的网络
esp_err_t net_provision_stop(void);
// 现在是不是在配网（热点开着）
bool net_wifi_provisioning(void);

// 最多记住几个 Wi-Fi 网络（NVS net/wlist，最近连上的在前；见 interfaces.md 第 2 节）
#define NET_WIFI_SLOTS 3
// 忘记一个网络（ssid）：连着的先连着，掉线后不再回来；没记住返回 ESP_ERR_NOT_FOUND。
// ssid 为 NULL：全部清掉、断开并进配网（/v1/wifi/forget 不带名字、串口 wifi-forget）。
esp_err_t net_wifi_forget(const char *ssid);

// 配对密钥（32 字节），存 NVS auth/key
esp_err_t net_set_key(const uint8_t key[32]);
bool net_has_key(void);

// 按 BOOT 配对（POST / GET /v1/pair，interfaces.md 第 3 节）。只在内核：net_start 之后由内核 main 调用；
// 恢复固件不调，链接时整段丢掉。
esp_err_t net_pair_start(void);
// 有请求在等时，单击 BOOT 允许、双击拒绝。
// 在等（没过期）就记下结论并返回 true（这一下归系统，不再交给应用）；没有在等的返回 false。
// 只给 stick_core 的按键过滤调用；急停的那一按不要调。
bool net_pair_answer(bool allow);

// ---- 路由 ----
typedef enum { NET_AUTH_OPEN, NET_AUTH_HMAC } net_auth_t;
typedef esp_err_t (*net_handler_t)(httpd_req_t *req);

// uri 用 httpd 通配匹配。HMAC 路由在调用 handler 之前已核过 nonce 与 mac；
// 请求体必须经下面 net_body_* 读取，它会核体哈希。同一路由最多注册一次；总数上限 72。
esp_err_t net_route(httpd_method_t method, const char *uri, net_auth_t auth, net_handler_t handler);

// 静态网页（内核的 /fs/www）：没有路由接的 GET 请求，路径不是 /v1、/v1/*、/prov/*，且不在配网期间，
// 交给 handler（开放，不鉴权）；不在配网期间的 GET / 也给它。没设时这些请求回 404 not_found。
// 不占路由名额，也不受各组件注册顺序影响。
void net_static_set(net_handler_t handler);

// ---- 请求体 ----
typedef struct net_body net_body_t;
// 开始读：Content-Length 必须有；超过 max 回 413 并返回 ESP_ERR_INVALID_SIZE（已回复）
esp_err_t net_body_begin(httpd_req_t *req, size_t max, net_body_t **out);
size_t    net_body_length(const net_body_t *b);
// 读一块：返回字节数，0 = 读完，<0 = 连接出错
int       net_body_read(net_body_t *b, void *buf, size_t len);
// 读完后核体哈希：ESP_OK 通过；不符返回 ESP_ERR_INVALID_CRC（调用方回 400 body_mismatch）。总会释放 b。
esp_err_t net_body_end(net_body_t *b);
// 小请求体一次读完并核哈希，末尾补 \0，*out 由调用方 free。出错时已回复客户端。
esp_err_t net_body_read_all(httpd_req_t *req, size_t max, char **out, size_t *len);

// ---- 回复 ----
esp_err_t net_reply_json(httpd_req_t *req, int status, const char *json);
esp_err_t net_reply_cjson(httpd_req_t *req, int status, cJSON *obj); // 会 cJSON_Delete(obj)
esp_err_t net_reply_ok(httpd_req_t *req);                             // {"ok":true}
esp_err_t net_reply_error(httpd_req_t *req, int status, const char *code, const char *message);

// ---- /v1/info 拼装 ----
// 每个组件注册一段，在 /v1/info 请求时往 root 里加字段。最多 8 个。
typedef void (*net_info_fn)(cJSON *root);
esp_err_t net_info_add(net_info_fn fn);

// 写好的 mDNS TXT 字段（版本、构建号在 net_start 时自动填）
esp_err_t net_mdns_txt_set(const char *key, const char *value);

#ifdef __cplusplus
}
#endif
