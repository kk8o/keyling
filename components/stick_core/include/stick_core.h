// 恢复固件与内核共用的启动流程：一处定义各组件的初始化顺序和按键规则。
#pragma once
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { CORE_KERNEL, CORE_RESCUE } core_mode_t;

// 依次：日志 → NVS → 状态总线 → 启动守卫 → 屏幕 / 灯珠 / 按键 → 系统界面 → 网络 → 更新 → 日志接口 → 截屏接口 → 控制台。
// 内核开机 2 秒内按 BOOT 切恢复固件；之后按住 BOOT 5 秒进配网；配对请求在等时单击 BOOT 允许、双击拒绝（这两下不交给应用）。
esp_err_t core_start(core_mode_t mode);

#ifdef __cplusplus
}
#endif
