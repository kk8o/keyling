// 配网的强制门户（docs/interfaces.md 第 2 节）：手机连上热点后系统自动弹出配网页。
// DHCP 下发门户地址（选项 114）；配网期间在热点上答 DNS（A 记录一律指向热点地址）；
// 从热点进来的、没有路由或 Host 是别的域名的 GET 一律 302 到配网页。只在配网期间生效。
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/idf_additions.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "lwip/sockets.h"
#include "net_priv.h"

static const char *TAG = "net_portal";

#define PORTAL_URL  "http://192.168.4.1/"
#define DNS_PORT    53
#define DNS_BUF     512

static esp_netif_t *s_ap;
static TaskHandle_t s_task;
static volatile bool s_on;
static uint32_t s_ip;   // 热点地址（网络字节序）

// 热点地址：取不到就用 ESP-IDF 的默认值
static uint32_t ap_ip(void)
{
    esp_netif_ip_info_t ip;
    if (s_ap && esp_netif_get_ip_info(s_ap, &ip) == ESP_OK && ip.ip.addr) return ip.ip.addr;
    return htonl(0xC0A80401);   // 192.168.4.1
}

// 一个 DNS 查询 → 回复（就地改写 buf）；返回回复长度，0 = 不回
static int dns_answer(uint8_t *buf, int n, uint32_t ip)
{
    if (n < 12) return 0;
    if (buf[2] & 0x80) return 0;                         // 是回复，不是查询
    if ((buf[2] & 0x78) != 0) return 0;                  // 只答标准查询
    if (buf[4] != 0 || buf[5] != 1) return 0;            // 只答一个问题的
    int p = 12;
    while (p < n && buf[p]) {                            // 走过 QNAME
        if (buf[p] & 0xC0) return 0;                     // 查询里不该有压缩指针
        p += buf[p] + 1;
    }
    p += 1;                                              // 结尾的 0
    if (p + 4 > n) return 0;
    bool a_in = buf[p] == 0 && buf[p + 1] == 1 && buf[p + 2] == 0 && buf[p + 3] == 1;
    p += 4;                                              // QTYPE、QCLASS
    buf[2] = 0x84 | (buf[2] & 0x01);                     // QR、AA，照抄 RD
    buf[3] = 0x00;                                       // NOERROR
    buf[6] = 0; buf[7] = a_in ? 1 : 0;                   // ANCOUNT
    memset(buf + 8, 0, 4);                               // NSCOUNT、ARCOUNT
    if (!a_in) return p;                                 // 别的类型（AAAA 等）：空答案
    if (p + 16 > DNS_BUF) return 0;
    static const uint8_t rr[] = {0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 0, 0, 4};   // 指回问题里的名字，A / IN，TTL 0
    memcpy(buf + p, rr, sizeof(rr));
    memcpy(buf + p + sizeof(rr), &ip, 4);
    return p + sizeof(rr) + 4;
}

static void dns_task(void *arg)
{
    uint8_t *buf = heap_caps_malloc(DNS_BUF, MALLOC_CAP_SPIRAM);
    if (!buf) buf = malloc(DNS_BUF);
    if (!buf) {
        ESP_LOGW(TAG, "DNS 缓冲分配不到，不起门户 DNS");
        s_task = NULL;
        vTaskDelete(NULL);
    }
    int sock = -1;
    for (;;) {
        if (!s_on) {
            if (sock >= 0) { close(sock); sock = -1; ESP_LOGI(TAG, "DNS 停"); }
            ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
            continue;
        }
        if (sock < 0) {
            sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
            s_ip = ap_ip();
            // 只绑热点地址：联网时进配网，局域网那边的 DNS 查询不归我们答
            struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(DNS_PORT), .sin_addr.s_addr = s_ip};
            struct timeval tv = {.tv_sec = 1};
            if (sock < 0 || bind(sock, (struct sockaddr *)&a, sizeof(a)) != 0) {
                ESP_LOGW(TAG, "DNS 起不来：errno %d", errno);
                if (sock >= 0) close(sock);
                sock = -1;
                vTaskDelay(pdMS_TO_TICKS(1000));
                continue;
            }
            setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
            ESP_LOGI(TAG, "DNS 起：所有名字 → " IPSTR, IP2STR((esp_ip4_addr_t *)&s_ip));
        }
        struct sockaddr_in from;
        socklen_t fl = sizeof(from);
        int n = recvfrom(sock, buf, DNS_BUF, 0, (struct sockaddr *)&from, &fl);
        if (n <= 0 || !s_on) continue;                    // 超时：回去看还在不在配网
        int r = dns_answer(buf, n, s_ip);
        if (r > 0) sendto(sock, buf, r, 0, (struct sockaddr *)&from, fl);
    }
}

void net_portal_init(esp_netif_t *ap)
{
    s_ap = ap;
    // RFC 8910：新的 iOS / Android 直接按这个地址弹门户。要在 DHCP 服务器启动前设（热点开起来时才启动）
    static const char uri[] = PORTAL_URL;
    esp_err_t err = esp_netif_dhcps_option(ap, ESP_NETIF_OP_SET, ESP_NETIF_CAPTIVEPORTAL_URI, (void *)uri, strlen(uri));
    if (err != ESP_OK) ESP_LOGW(TAG, "DHCP 门户地址：%s", esp_err_to_name(err));
}

void net_portal_start(void)
{
    s_on = true;
    if (!s_task) {
        // 栈放 PSRAM：只收发 UDP，不碰 Flash
        if (xTaskCreatePinnedToCoreWithCaps(dns_task, "net_dns", 3072, NULL, 4, &s_task, 0, MALLOC_CAP_SPIRAM) != pdPASS &&
            xTaskCreatePinnedToCore(dns_task, "net_dns", 3072, NULL, 4, &s_task, 0) != pdPASS) {
            ESP_LOGW(TAG, "DNS 任务起不来");
            s_task = NULL;
            return;
        }
    }
    xTaskNotifyGive(s_task);
}

void net_portal_stop(void)
{
    s_on = false;   // DNS 任务最多 1 秒内关掉套接字
}

// 请求是不是从热点进来的：看连接的本地地址
bool net_portal_via_ap(httpd_req_t *req)
{
    int fd = httpd_req_to_sockfd(req);
    struct sockaddr_storage ss;
    socklen_t len = sizeof(ss);
    if (fd < 0 || getsockname(fd, (struct sockaddr *)&ss, &len) != 0) return false;
    uint32_t ip = ap_ip(), local;
    if (ss.ss_family == AF_INET) {
        local = ((struct sockaddr_in *)&ss)->sin_addr.s_addr;
    } else if (ss.ss_family == AF_INET6) {
        const uint8_t *b = (const uint8_t *)&((struct sockaddr_in6 *)&ss)->sin6_addr;   // ::ffff:a.b.c.d
        static const uint8_t mapped[12] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xFF, 0xFF};
        if (memcmp(b, mapped, 12) != 0) return false;
        memcpy(&local, b + 12, 4);
    } else {
        return false;
    }
    return local == ip;
}

// Host 是不是别的名字（不是热点地址）
static bool foreign_host(httpd_req_t *req)
{
    char host[64];
    if (httpd_req_get_hdr_value_str(req, "Host", host, sizeof(host)) != ESP_OK) return false;
    char *c = strchr(host, ':');
    if (c) *c = 0;
    char ip[16];
    uint32_t a = ap_ip();
    snprintf(ip, sizeof(ip), IPSTR, IP2STR((esp_ip4_addr_t *)&a));
    return strcmp(host, ip) != 0;
}

bool net_portal_redirect(httpd_req_t *req, bool routed)
{
    if (!s_on || !net_wifi_provisioning()) return false;
    if (req->method != HTTP_GET && req->method != HTTP_HEAD) return false;
    if (!net_portal_via_ap(req)) return false;
    if (routed && !foreign_host(req)) return false;
    httpd_resp_set_status(req, "302 Found");
    httpd_resp_set_hdr(req, "Location", PORTAL_URL);
    httpd_resp_set_hdr(req, "Cache-Control", "no-store");
    httpd_resp_send(req, NULL, 0);
    return true;
}
