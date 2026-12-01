// 内核：kernel_a / kernel_b。底座同恢复固件（stick_core），另加 USB HID、存储区与应用、Lua 运行时。
#include <stdlib.h>
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "stick_apps.h"
#include "stick_core.h"
#include "stick_hid.h"
#include "stick_lua.h"
#include "stick_net.h"
#include "stick_sd.h"
#include "stick_ui.h"

static const char *TAG = "kernel";

static void must(esp_err_t err, const char *what)
{
    if (err != ESP_OK) ESP_LOGE(TAG, "%s: %s", what, esp_err_to_name(err));  // 不中止：网络与 OTA 仍在，可远程修
}

// cJSON 节点都是小块：默认 malloc 会优先占内部内存（< 16 KB），一个大请求体能把内部内存压到见底。
// 改为优先 PSRAM，内部内存留给 Wi-Fi、任务栈与写 Flash。
static void *json_malloc(size_t n)
{
    void *p = heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    return p ? p : malloc(n);
}

void app_main(void)
{
    cJSON_InitHooks(&(cJSON_Hooks){.malloc_fn = json_malloc, .free_fn = free});
    core_start(CORE_KERNEL);
    must(net_pair_start(), "net_pair_start");   // 按 BOOT 配对：只在内核（恢复固件没余量）
    ui_pair_page_enable();                      // 配对请求的专门页（ui_pair.c），恢复固件不链接
    must(hid_init(), "hid_init");
    must(apps_init(), "apps_init");
    must(lua_rt_init(), "lua_rt_init");
    must(apps_start(), "apps_start");
    must(sd_start(), "sd_start");
}
