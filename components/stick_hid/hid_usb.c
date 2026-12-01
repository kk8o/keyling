// TinyUSB 部分：描述符、HID 回调、发报告（docs/interfaces.md 第 8 节「USB 模式」）
#include <string.h>
#include "esp_log.h"
#include "sdkconfig.h"
#include "tinyusb.h"
#include "tinyusb_default_config.h"
#include "class/hid/hid_device.h"
#include "stick_net.h"
#include "hid_priv.h"

#if !defined(CONFIG_TINYUSB_HID_COUNT) || CONFIG_TINYUSB_HID_COUNT < 1
#error "stick_hid 需要 CONFIG_TINYUSB_HID_COUNT=1（写进项目的 sdkconfig.defaults）"
#endif

static const char *TAG = "hid_usb";

#define USB_VID 0x303A
#define USB_PID 0x82F0
#define EP_IN   0x81
#define EP_SIZE 16      // 最长的报告：键盘 8 字节 + 报告 ID
#define EP_POLL 1       // 主机轮询间隔（毫秒）；节奏由输出任务控制

// 单接口复合报告：1 键盘（含 LED 输出报告）、2 鼠标（5 键、X/Y、竖滚轮、横滚轮 AC Pan）、3 Consumer（16 位）、4 绝对指针（0–32767，按键恒为 0）
static const uint8_t s_report_desc[] = {
    TUD_HID_REPORT_DESC_KEYBOARD(HID_REPORT_ID(HID_RID_KEYBOARD)),
    TUD_HID_REPORT_DESC_MOUSE(HID_REPORT_ID(HID_RID_MOUSE)),
    TUD_HID_REPORT_DESC_CONSUMER(HID_REPORT_ID(HID_RID_CONSUMER)),
    TUD_HID_REPORT_DESC_ABSMOUSE(HID_REPORT_ID(HID_RID_ABSMOUSE)),
};

#define CFG_TOTAL_LEN (TUD_CONFIG_DESC_LEN + TUD_HID_DESC_LEN)

static const uint8_t s_cfg_desc[] = {
    TUD_CONFIG_DESCRIPTOR(1, 1, 0, CFG_TOTAL_LEN, 0, 100),
    TUD_HID_DESCRIPTOR(0, 0, HID_ITF_PROTOCOL_NONE, sizeof(s_report_desc), EP_IN, EP_SIZE, EP_POLL),
};

static const tusb_desc_device_t s_dev_desc = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bDeviceClass = 0,          // 类别在接口上声明
    .bDeviceSubClass = 0,
    .bDeviceProtocol = 0,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = USB_VID,
    .idProduct = USB_PID,
    .bcdDevice = 0x0100,
    .iManufacturer = 1,
    .iProduct = 2,
    .iSerialNumber = 3,
    .bNumConfigurations = 1,
};

static const char s_lang[] = {0x09, 0x04};   // 英语（美国）
static const char *s_strings[4];

static bool s_installed;
static volatile uint8_t s_leds;

// ---------------- TinyUSB 回调 ----------------

uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance)
{
    (void)instance;
    return s_report_desc;
}

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id, hid_report_type_t report_type,
                               uint8_t *buffer, uint16_t reqlen)
{
    (void)instance; (void)report_id; (void)report_type; (void)buffer; (void)reqlen;
    return 0;   // 不支持 GET_REPORT：STALL
}

// 键盘 LED 输出报告（经控制端点 SET_REPORT 下发，报告 ID 已被协议栈剥掉）
void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id, hid_report_type_t report_type,
                           uint8_t const *buffer, uint16_t bufsize)
{
    (void)instance;
    if (report_id == HID_RID_KEYBOARD && report_type == HID_REPORT_TYPE_OUTPUT && bufsize >= 1) {
        s_leds = buffer[0];
    }
}

static void on_usb_event(tinyusb_event_t *event, void *arg)
{
    (void)arg;
    switch (event->id) {
    case TINYUSB_EVENT_ATTACHED:
        ESP_LOGI(TAG, "电脑已枚举");
        hid_core_usb_up();
        break;
    case TINYUSB_EVENT_DETACHED:
        ESP_LOGW(TAG, "已断开");
        s_leds = 0;
        hid_core_usb_lost();
        break;
    case TINYUSB_EVENT_SUSPENDED:
        ESP_LOGW(TAG, "已挂起");
        hid_core_usb_lost();
        break;
    case TINYUSB_EVENT_RESUMED:
        ESP_LOGI(TAG, "已恢复");
        hid_core_usb_up();
        break;
    }
}

// ---------------- 对内接口 ----------------

esp_err_t hid_usb_install(void)
{
    s_strings[0] = s_lang;
    s_strings[1] = "Keyling";
    s_strings[2] = "Keyling HID";
    s_strings[3] = net_device_id();

    tinyusb_config_t cfg = TINYUSB_DEFAULT_CONFIG(on_usb_event, NULL);
    cfg.descriptor.device = &s_dev_desc;
    cfg.descriptor.full_speed_config = s_cfg_desc;
    cfg.descriptor.string = s_strings;
    cfg.descriptor.string_count = sizeof(s_strings) / sizeof(s_strings[0]);
    esp_err_t err = tinyusb_driver_install(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "TinyUSB 安装失败：%s", esp_err_to_name(err));
        return err;
    }
    s_installed = true;
    ESP_LOGI(TAG, "TinyUSB 已安装：VID %04X PID %04X 序列号 %s", USB_VID, USB_PID, s_strings[3]);
    return ESP_OK;
}

bool hid_usb_installed(void) { return s_installed; }

bool hid_usb_ready(void) { return s_installed && tud_hid_ready(); }

bool hid_usb_send(uint8_t report_id, const void *data, uint16_t len)
{
    return s_installed && tud_hid_report(report_id, data, len);
}

uint8_t hid_usb_leds(void) { return s_leds; }

bool hid_mounted(void)
{
    return s_installed && tud_mounted() && !tud_suspended();
}
