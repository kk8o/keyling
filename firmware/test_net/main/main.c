// 工作包 A 编译测试：按真实启动顺序调用网络底座
#include "esp_log.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "nvs_flash.h"
#include "stick_status.h"
#include "stick_log.h"
#include "stick_ota.h"
#include "stick_net.h"
#include "stick_console.h"

void app_main(void)
{
    log_init(0);
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    status_init();
    ota_config_t oc = {.is_rescue = false};
    ota_boot_guard(&oc);
    esp_netif_init();
    esp_event_loop_create_default();
    net_config_t nc = {.mode = "kernel"};
    ESP_ERROR_CHECK(net_start(&nc));
    ESP_ERROR_CHECK(ota_start(&oc));
    ESP_ERROR_CHECK(log_start_http());
    ESP_ERROR_CHECK(console_start());
}
