// USB 串口 / JTAG 行命令（docs/interfaces.md 第 6 节）
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_app_desc.h"
#include "esp_wifi.h"
#include "nvs.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "stick_net.h"
#include "stick_ota.h"
#include "stick_console.h"

static const char *TAG = "console";

#define MAX_CMDS 16
#define MAX_ARGS 8
#define LINE_LEN 256

typedef struct {
    const char *name, *help;
    console_cmd_fn fn;
} cmd_t;

static cmd_t s_cmds[MAX_CMDS];
static int s_count;
static bool s_started;

esp_err_t console_register(const char *name, const char *help, console_cmd_fn fn)
{
    if (!name || !fn) return ESP_ERR_INVALID_ARG;
    for (int i = 0; i < s_count; i++) {
        if (strcmp(s_cmds[i].name, name) == 0) {
            s_cmds[i].fn = fn;
            s_cmds[i].help = help;
            return ESP_OK;
        }
    }
    if (s_count >= MAX_CMDS) return ESP_ERR_NO_MEM;
    s_cmds[s_count++] = (cmd_t){name, help ? help : "", fn};
    return ESP_OK;
}

static void reply(const char *s)
{
    fputs(s, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

// ---------------- 内置命令 ----------------

static int c_info(int argc, char **argv)
{
    const esp_app_desc_t *d = esp_app_get_description();
    const char *mode = strcmp(d->project_name, "stick_rescue") == 0 ? "rescue" : "kernel";
    char ip[16];
    char ipj[24];
    if (net_ip(ip, sizeof(ip)) == ESP_OK) snprintf(ipj, sizeof(ipj), "\"%s\"", ip);
    else strcpy(ipj, "null");
    printf("OK {\"id\":\"%s\",\"mode\":\"%s\",\"version\":\"%s\",\"build\":\"%s\",\"ip\":%s,\"paired\":%s}\n",
           net_device_id(), mode, d->version, ota_build_id(), ipj, net_has_key() ? "true" : "false");
    fflush(stdout);
    return 0;
}

static int hexval(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int c_key(int argc, char **argv)
{
    uint8_t key[32];
    if (argc != 2 || strlen(argv[1]) != 64) {
        reply("ERR usage: key <64 hex>");
        return 0;
    }
    for (int i = 0; i < 32; i++) {
        int h = hexval(argv[1][2 * i]), l = hexval(argv[1][2 * i + 1]);
        if (h < 0 || l < 0) {
            reply("ERR bad hex");
            return 0;
        }
        key[i] = (uint8_t)(h << 4 | l);
    }
    memset(argv[1], 0, 64);
    esp_err_t err = net_set_key(key);
    memset(key, 0, sizeof(key));
    if (err != ESP_OK) {
        printf("ERR %s\n", esp_err_to_name(err));
        fflush(stdout);
    } else {
        reply("OK key");
    }
    return 0;
}

static int c_boot(int argc, char **argv)
{
    if (argc != 2 || (strcmp(argv[1], "rescue") && strcmp(argv[1], "kernel"))) {
        reply("ERR usage: boot rescue|kernel");
        return 0;
    }
    reply("OK boot");
    vTaskDelay(pdMS_TO_TICKS(50));
    net_set_restart_cause("console");        // 没切成的，5 秒后自动不算
    esp_err_t err = ota_boot_into(argv[1]);  // 成功不返回
    printf("ERR %s\n", err == ESP_ERR_NOT_FOUND ? "no_image" : esp_err_to_name(err));
    fflush(stdout);
    return 0;
}

static int c_reboot(int argc, char **argv)
{
    reply("OK reboot");
    net_set_restart_cause("console");
    vTaskDelay(pdMS_TO_TICKS(100));
    esp_restart();
    return 0;
}

static int c_wifi_forget(int argc, char **argv)
{
    esp_err_t err = net_wifi_forget(NULL);   // 记住的网络全部清掉、断开并进配网
    if (err != ESP_OK) {
        printf("ERR %s\n", esp_err_to_name(err));
        fflush(stdout);
        return 0;
    }
    reply("OK wifi-forget");
    return 0;
}

static int c_help(int argc, char **argv)
{
    printf("OK commands:");
    for (int i = 0; i < s_count; i++) printf(" %s", s_cmds[i].name);
    printf("\n");
    for (int i = 0; i < s_count; i++) printf("  %-12s %s\n", s_cmds[i].name, s_cmds[i].help);
    fflush(stdout);
    return 0;
}

// ---------------- 任务 ----------------

static void run_line(char *line)
{
    char *argv[MAX_ARGS];
    int argc = 0;
    char *save = NULL;
    for (char *t = strtok_r(line, " \t\r\n", &save); t && argc < MAX_ARGS; t = strtok_r(NULL, " \t\r\n", &save)) {
        argv[argc++] = t;
    }
    if (argc == 0) return;
    for (int i = 0; i < s_count; i++) {
        if (strcmp(s_cmds[i].name, argv[0]) == 0) {
            s_cmds[i].fn(argc, argv);
            return;
        }
    }
    printf("ERR unknown command: %s\n", argv[0]);
    fflush(stdout);
}

static void console_task(void *arg)
{
    char *line = malloc(LINE_LEN);
    if (!line) vTaskDelete(NULL);
    for (;;) {
        if (!fgets(line, LINE_LEN, stdin)) {
            clearerr(stdin);
            vTaskDelay(pdMS_TO_TICKS(50));
            continue;
        }
        run_line(line);
        memset(line, 0, LINE_LEN);  // 可能有密钥
    }
}

esp_err_t console_start(void)
{
    if (s_started) return ESP_OK;
    console_register("info", "设备信息（一行 JSON）", c_info);
    console_register("key", "key <64 位十六进制>：写入配对密钥", c_key);
    console_register("boot", "boot rescue|kernel：切换固件并重启", c_boot);
    console_register("reboot", "重启", c_reboot);
    console_register("wifi-forget", "清除 Wi-Fi 凭据并进配网", c_wifi_forget);
    console_register("help", "命令列表", c_help);

    usb_serial_jtag_driver_config_t cfg = {.rx_buffer_size = 1024, .tx_buffer_size = 1024};
    esp_err_t err = usb_serial_jtag_driver_install(&cfg);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) return err;
    usb_serial_jtag_vfs_use_driver();
    setvbuf(stdin, NULL, _IONBF, 0);
    if (xTaskCreatePinnedToCore(console_task, "console", 4096, NULL, 3, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    s_started = true;
    ESP_LOGI(TAG, "ready");
    return ESP_OK;
}
