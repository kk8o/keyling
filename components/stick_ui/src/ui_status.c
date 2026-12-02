// 状态在界面上的样子：标题、事件细节的文字（按界面语言）、颜色、灯珠信号。各视图共用。
#include <string.h>
#include "ui_model.h"
#include "ui_priv.h"

// 灯珠信号：ui_model 的枚举与 ui_priv.h 的 ui_led_sig_t 必须同序同值
_Static_assert((int)UI_MODEL_LED_NONE == (int)UI_LED_NONE && (int)UI_MODEL_LED_RESCUE == (int)UI_LED_RESCUE &&
                   (int)UI_MODEL_LED_PROVISION == (int)UI_LED_PROVISION && (int)UI_MODEL_LED_BUSY == (int)UI_LED_BUSY &&
                   (int)UI_MODEL_LED_FAULT == (int)UI_LED_FAULT && (int)UI_MODEL_LED_IDENTIFY == (int)UI_LED_IDENTIFY &&
                   (int)UI_MODEL_LED_HID == (int)UI_LED_HID,
               "ui_model_led_t 与 ui_led_sig_t 不一致");

ui_led_sig_t ui_led_of(status_id_t id) { return (ui_led_sig_t)ui_model_led_of(id); }

// 事件细节：组件上报的是机器代码（接口与日志照旧用它），界面上按界面语言换成文字；不认识的原样显示
static const struct {
    status_id_t id;
    const char *code;
    const char *text, *text_en;
} s_detail_text[] = {
    {STATUS_HID_STOPPED,     "boot",          UI_T24("BOOT 键"),          "BOOT button"},
    {STATUS_HID_STOPPED,     "host",          UI_T24("主机"),             "Host"},
    {STATUS_HID_STOPPED,     "lease",         UI_T24("租约到期"),         "Lease expired"},
    {STATUS_HID_STOPPED,     "idle",          UI_T24("主机无响应"),       "Host unresponsive"},
    {STATUS_HID_STOPPED,     "usb",           UI_T24("USB 断开"),         "USB disconnected"},
    {STATUS_CRASH_RECOVERED, "panic",         UI_T24("程序崩溃"),         "Panic"},
    {STATUS_CRASH_RECOVERED, "int_wdt",       UI_T24("中断看门狗"),       "Interrupt watchdog"},
    {STATUS_CRASH_RECOVERED, "task_wdt",      UI_T24("任务看门狗"),       "Task watchdog"},
    {STATUS_CRASH_RECOVERED, "wdt",           UI_T24("看门狗"),           "Watchdog"},
    {STATUS_OTA_FAILED,      "bad_body",      UI_T24("数据不完整"),       "Incomplete data"},
    {STATUS_OTA_FAILED,      "bad_image",     UI_T24("镜像无效"),         "Invalid image"},
    {STATUS_OTA_FAILED,      "body_mismatch", UI_T24("校验不符"),         "Checksum mismatch"},
    {STATUS_OTA_FAILED,      "no_memory",     UI_T24("内存不足"),         "Out of memory"},
    {STATUS_OTA_FAILED,      "no_slot",       UI_T24("没有可用分区"),     "No free slot"},
    {STATUS_OTA_FAILED,      "ota_begin",     UI_T24("无法开始写入"),     "Can't start writing"},
    {STATUS_OTA_FAILED,      "set_boot",      UI_T24("无法切换启动分区"), "Can't switch boot slot"},
    {STATUS_OTA_FAILED,      "wrong_project", UI_T24("固件不匹配"),       "Wrong firmware"},
    {STATUS_OTA_FAILED,      "wrong_key",     UI_T24("签名密钥不同"),     "Different signing key"},
};

static const char *slot_text(const char *label)
{
    if (strcmp(label, "kernel_a") == 0) return L(UI_T24("内核 A"), "Kernel A");
    if (strcmp(label, "kernel_b") == 0) return L(UI_T24("内核 B"), "Kernel B");
    if (strcmp(label, "rescue") == 0) return L(UI_T24("恢复固件"), "Rescue firmware");
    return label;
}

const char *ui_detail_text(status_id_t id, const char *detail)
{
    if (!detail) return "";
    if (id == STATUS_OTA_WRITTEN || id == STATUS_OTA_RECEIVING) return slot_text(detail);
    for (size_t i = 0; i < sizeof(s_detail_text) / sizeof(s_detail_text[0]); i++)
        if (s_detail_text[i].id == id && strcmp(s_detail_text[i].code, detail) == 0)
            return L(s_detail_text[i].text, s_detail_text[i].text_en);
    return detail;
}

const char *ui_status_text(status_id_t id)
{
    const status_info_t *in = status_info(id);
    return in ? L(in->text, in->text_en) : "";
}

lv_color_t ui_color_of(status_id_t id)
{
    if (id == STATUS_WIFI_OFFLINE) return UI_C_T3;
    if (id == STATUS_WIFI_CONNECTING) return UI_C_T2;
    if (id == STATUS_OTA_PENDING || id == STATUS_HID_STOPPED) return UI_C_AMBER;
    switch (ui_led_of(id)) {
    case UI_LED_FAULT: return UI_C_RED;
    case UI_LED_RESCUE:
    case UI_LED_HID: return UI_C_AMBER;
    case UI_LED_PROVISION:
    case UI_LED_BUSY:
    case UI_LED_IDENTIFY: return UI_C_ACCENT;
    default: break;
    }
    if (status_info(id)->kind == STATUS_KIND_EVENT && ui_icon_of(id) == UI_IC_CHECK) return UI_C_OK;
    return UI_C_T1;
}
