// stick_ui 编译测试与演示：轮流置位 / 触发各个状态。实机看效果在集成阶段做。
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "stick_display.h"
#include "stick_led.h"
#include "stick_status.h"
#include "stick_ui.h"

static void wait_ms(int ms) { vTaskDelay(pdMS_TO_TICKS(ms)); }

void app_main(void)
{
    ESP_ERROR_CHECK(status_init());
    ESP_ERROR_CHECK(display_init(DISPLAY_LANDSCAPE));
    ESP_ERROR_CHECK(led_init());
    ESP_ERROR_CHECK(ui_init(UI_MODE_KERNEL, "stick-a1b2c3"));
    ui_pair_page_enable();   // 内核专用页（配对、开机）经它登记，同内核 main
    ui_home_show(true);

    for (;;) {
        for (int s = 2; s >= 0; s--) {
            status_set(STATUS_BOOT_HINT, s, NULL);
            wait_ms(1000);
        }
        status_clear(STATUS_BOOT_HINT);

        status_set(STATUS_WIFI_CONNECTING, -1, NULL);
        wait_ms(1500);
        status_set(STATUS_PROVISIONING, -1, "stick-a1b2c3\t12345678");
        wait_ms(4000);
        status_clear(STATUS_PROVISIONING);
        status_clear(STATUS_WIFI_CONNECTING);
        status_set(STATUS_WIFI_UP, -1, "192.168.1.20");
        status_event(STATUS_WIFI_SAVED, -1, NULL);
        wait_ms(3000);

        for (int p = 0; p <= 100; p += 5) {
            status_set(STATUS_OTA_RECEIVING, p, "kernel_b");
            wait_ms(150);
        }
        status_clear(STATUS_OTA_RECEIVING);
        status_event(STATUS_OTA_WRITTEN, -1, "kernel_b");
        status_event(STATUS_REBOOTING, -1, NULL);
        wait_ms(3000);

        for (int s = 10; s > 0; s--) {
            status_set(STATUS_OTA_PENDING, s, NULL);
            wait_ms(300);
        }
        status_clear(STATUS_OTA_PENDING);
        status_event(STATUS_OTA_CONFIRMED, -1, NULL);
        wait_ms(1500);

        status_set(STATUS_HID_ARMED, -1, NULL);
        wait_ms(1500);
        status_set(STATUS_HID_ACTIVE, -1, NULL);
        wait_ms(2000);
        status_clear(STATUS_HID_ACTIVE);
        status_clear(STATUS_HID_ARMED);
        status_event(STATUS_HID_STOPPED, -1, NULL);

        status_set(STATUS_FAULT, -1, "sd");
        status_event(STATUS_OTA_FAILED, -1, "bad_image");
        status_event(STATUS_ROLLED_BACK, -1, NULL);
        wait_ms(3000);
        status_clear(STATUS_FAULT);

        status_event(STATUS_IDENTIFY, 5, NULL);
        wait_ms(6000);
        status_clear(STATUS_WIFI_UP);
        status_set(STATUS_WIFI_OFFLINE, -1, NULL);
        wait_ms(2000);
        status_clear(STATUS_WIFI_OFFLINE);
        ESP_LOGI("demo", "round done");
    }
}
