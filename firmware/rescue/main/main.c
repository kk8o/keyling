// 恢复固件：factory 分区。Wi-Fi、配网、OTA 收内核、日志、截屏、最小界面；很少更新。
#include "stick_core.h"

void app_main(void)
{
    core_start(CORE_RESCUE);
}
