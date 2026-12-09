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

// ---- xinput 模式：一个 XInput 手柄（与 Xbox 360 有线手柄兼容，docs/interfaces.md 第 8 节「XInput 模式」） ----
// Windows 自带的 Xbox 360 手柄驱动按 VID/PID 认设备，所以用 045E:028E（站长 12-09 定，方案 A）。
// 一个厂商类接口（0xFF / 0x5D / 0x01）+ 17 字节厂商描述符（类型 0x21）+ IN / OUT 两个中断端点，由 hid_xinput.c 认领。
#define XI_VID     0x045E
#define XI_PID     0x028E
#define XI_EP_IN   0x81
#define XI_EP_OUT  0x01
#define XI_EP_SIZE 32
#define XI_IN_POLL 1     // 毫秒；真手柄是 4，这里跟 HID 一样 1 毫秒，节奏由输出任务控制
#define XI_OUT_POLL 8

#define XI_CFG_LEN (TUD_CONFIG_DESC_LEN + 9 + 17 + 7 + 7)

static const uint8_t s_xi_cfg_desc[] = {
    TUD_CONFIG_DESCRIPTOR(1, 1, 0, XI_CFG_LEN, 0, 500),
    // 接口 0：厂商类 0xFF，子类 0x5D，协议 0x01，两个端点
    9, TUSB_DESC_INTERFACE, 0, 0, 2, TUSB_CLASS_VENDOR_SPECIFIC, 0x5D, 0x01, 0,
    // 厂商描述符（类型 0x21）：照 Xbox 360 有线手柄，写明 IN / OUT 端点
    17, 0x21, 0x00, 0x01, 0x01, 0x25, XI_EP_IN, 0x14, 0x00, 0x00, 0x00, 0x00, 0x13, XI_EP_OUT, 0x08, 0x00, 0x00,
    7, TUSB_DESC_ENDPOINT, XI_EP_IN, TUSB_XFER_INTERRUPT, XI_EP_SIZE, 0, XI_IN_POLL,
    7, TUSB_DESC_ENDPOINT, XI_EP_OUT, TUSB_XFER_INTERRUPT, XI_EP_SIZE, 0, XI_OUT_POLL,
};
_Static_assert(sizeof(s_xi_cfg_desc) == XI_CFG_LEN, "XInput 配置描述符长度");

static const tusb_desc_device_t s_xi_dev_desc = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bDeviceClass = 0xFF,
    .bDeviceSubClass = 0xFF,
    .bDeviceProtocol = 0xFF,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = XI_VID,
    .idProduct = XI_PID,
    .bcdDevice = 0x0114,
    .iManufacturer = 1,
    .iProduct = 2,
    .iSerialNumber = 3,
    .bNumConfigurations = 1,
};

static const char s_lang[] = {0x09, 0x04};   // 英语（美国）
static const char *s_strings[4];

static bool s_installed, s_xinput;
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

esp_err_t hid_usb_install(bool xinput)
{
    s_strings[0] = s_lang;
    s_strings[1] = "Keyling";
    s_strings[2] = xinput ? "Keyling XInput" : "Keyling HID";
    s_strings[3] = net_device_id();

    tinyusb_config_t cfg = TINYUSB_DEFAULT_CONFIG(on_usb_event, NULL);
    cfg.descriptor.device = xinput ? &s_xi_dev_desc : &s_dev_desc;
    cfg.descriptor.full_speed_config = xinput ? s_xi_cfg_desc : s_cfg_desc;
    cfg.descriptor.string = s_strings;
    cfg.descriptor.string_count = sizeof(s_strings) / sizeof(s_strings[0]);
    esp_err_t err = tinyusb_driver_install(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "TinyUSB 安装失败：%s", esp_err_to_name(err));
        return err;
    }
    s_installed = true;
    s_xinput = xinput;
    ESP_LOGI(TAG, "TinyUSB 已安装（%s）：VID %04X PID %04X 序列号 %s", xinput ? "XInput 手柄" : "复合 HID",
             xinput ? XI_VID : USB_VID, xinput ? XI_PID : USB_PID, s_strings[3]);
    return ESP_OK;
}

bool hid_usb_installed(void) { return s_installed; }

bool hid_usb_ready(void)
{
    if (!s_installed) return false;
    return s_xinput ? xinput_ready() : tud_hid_ready();
}

bool hid_usb_send(uint8_t report_id, const void *data, uint16_t len)
{
    if (!s_installed) return false;
    if (s_xinput) return report_id == HID_RID_PAD && xinput_send(data, len);
    return report_id != HID_RID_PAD && tud_hid_report(report_id, data, len);
}

uint8_t hid_usb_leds(void) { return s_leds; }

void hid_usb_pad_feedback(uint8_t *rumble_l, uint8_t *rumble_r, uint8_t *led)
{
    if (s_installed && s_xinput) {
        xinput_feedback(rumble_l, rumble_r, led);
        return;
    }
    if (rumble_l) *rumble_l = 0;
    if (rumble_r) *rumble_r = 0;
    if (led) *led = 0;
}

bool hid_mounted(void)
{
    return s_installed && tud_mounted() && !tud_suspended();
}
