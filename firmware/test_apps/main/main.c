// stick_apps 编译验证：内核底座 + 存储区与应用管理（stick_lua 是替身）
#include "stick_core.h"
#include "stick_apps.h"

void app_main(void)
{
    core_start(CORE_KERNEL);
    apps_init();
    apps_start();
}
