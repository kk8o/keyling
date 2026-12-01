// 更新、确认、回滚与进恢复规则。见 docs/interfaces.md 第 1 节、第 4 节 /v1/ota。
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    bool     is_rescue;          // 恢复固件里为 true：不做确认计时、不做崩溃计数，不接受 slot=rescue
    uint32_t confirm_timeout_s;  // 0 = 默认 60
    uint8_t  crash_limit;        // 0 = 默认 3
} ota_config_t;

// 开机最早调用（status_init、nvs 之后，网络之前）。内核：记崩溃计数，超限切恢复并重启（不返回）；
// 检查上次 OTA 结果（已回滚时发 ROLLED_BACK），上次异常重启发 CRASH_RECOVERED。
void ota_boot_guard(const ota_config_t *cfg);

// net_start 之后调用：注册 /v1/ota、/v1/ota/confirm、/v1/ota/rollback、/v1/boot，加 /v1/info 的 ota 段；
// 内核处于待确认时置 OTA_PENDING 并开始倒计时，超时回滚重启。稳定 30 秒后清崩溃计数。
esp_err_t ota_start(const ota_config_t *cfg);

bool      ota_is_pending(void);
esp_err_t ota_confirm(void);
// target："rescue" / "kernel"（最近有效的内核槽）/ "kernel_a" / "kernel_b"。成功则发 REBOOTING 后重启，不返回。
esp_err_t ota_boot_into(const char *target);

// 当前运行固件的构建号（16 位十六进制）与版本
const char *ota_build_id(void);
const char *ota_version(void);

#ifdef __cplusplus
}
#endif
