// 工作包 D 编译测试：内核启动顺序之后接 HID
#include "esp_err.h"
#include "stick_core.h"
#include "stick_hid.h"

void app_main(void)
{
    core_start(CORE_KERNEL);
    ESP_ERROR_CHECK(hid_init());
}
