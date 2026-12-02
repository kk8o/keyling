// stick_net 内部共享
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "esp_http_server.h"
#include "esp_netif.h"
#include "stick_net.h"

typedef struct {
    httpd_method_t method;
    net_auth_t     auth;
    net_handler_t  handler;
    char           uri[64];
} net_route_t;

extern httpd_handle_t g_net_httpd;
extern const char    *g_net_mode;
extern const char *(*g_net_lang_get)(bool *chosen);   // net_config_t 里的语言钩子，可为 NULL
extern esp_err_t   (*g_net_lang_set)(const char *code);

// net_auth.c
esp_err_t net_auth_init(void);
// 核 nonce 与 mac；失败时已回复客户端并返回错误
esp_err_t net_auth_check(httpd_req_t *req);
esp_err_t net_nonce_new(char out[33]);
void      net_hex(const uint8_t *in, size_t n, char *out);  // out 至少 2n+1
bool      net_unhex(const char *in, uint8_t *out, size_t n); // 严格 2n 位十六进制
// 取配对密钥；还没有就生成一把并存 NVS（写 Flash：只在 httpd 任务里调用）
esp_err_t net_key_ensure(uint8_t out[32]);

// net_wifi.c
esp_err_t net_wifi_start(uint32_t sta_timeout_s);
esp_err_t net_wifi_save(const char *ssid, const char *pass); // 设为候选并去连；连上才记住
void      net_wifi_known(cJSON *arr);                       // 记住的网络（不含密码）
const char *net_wifi_current(char *buf, size_t len);        // 连着的网络名，没连着 NULL
esp_err_t net_wifi_drop(uint32_t seconds);                  // 故障注入：约 300 ms 后断开 Wi-Fi，seconds 秒内不重连、不开配网热点（1–60）
bool      net_wifi_provisioning(void);
void      net_wifi_info(cJSON *wifi);
esp_err_t net_mdns_start(void);
void      net_prov_routes(void);

// net_portal.c：配网的强制门户（DHCP 门户地址、DNS、302 跳转）
void net_portal_init(esp_netif_t *ap);   // 热点网卡建好、DHCP 还没启动时调一次
void net_portal_start(void);             // 进配网
void net_portal_stop(void);              // 出配网
// 配网期间从热点进来的 GET / HEAD 要跳到配网页时回 302 并返回 true。routed：路径有路由（只在 Host 是别的名字时跳）
bool net_portal_redirect(httpd_req_t *req, bool routed);
// 请求是不是从设备热点进来的（看连接的本地地址）
bool net_portal_via_ap(httpd_req_t *req);

// net_api.c
void net_api_routes(void);

// net_core.c
const net_route_t *net_route_of(httpd_req_t *req);
net_handler_t net_static_handler(void);   // net_static_set 设的；没设 NULL
void net_schedule_restart(uint32_t delay_ms);
