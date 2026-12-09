// XInput 手柄（与 Xbox 360 有线手柄兼容）：TinyUSB 自定义类驱动（usbd_app_driver_get_cb）。
//
// 只认厂商类接口 0xFF / 0x5D / 0x01（hid_usb.c 里 xinput 模式的配置描述符）。IN 端点发 20 字节输入报告，
// OUT 端点收电脑发来的：震动 00 08 00 <左大马达> <右小马达> 00 00 00，玩家灯 01 03 <动画号>。
// 控制请求一律不接（STALL）。规则见 docs/interfaces.md 第 8 节「XInput 模式」。
// 描述符与报告格式照 Xbox 360 有线手柄的公开资料；端点收发照 TinyUSB 自带 hid_device.c 的写法。
#include <string.h>
#include "esp_log.h"
#include "tusb.h"
#include "device/usbd_pvt.h"
#include "hid_priv.h"

static const char *TAG = "xinput";

#define XI_SUBCLASS 0x5D
#define XI_PROTOCOL 0x01
#define XI_EP_SIZE  32

static uint8_t s_rhport, s_ep_in, s_ep_out;
static volatile uint8_t s_rumble_l, s_rumble_r, s_led;

typedef struct {
    TUD_EPBUF_DEF(epin, XI_EP_SIZE);
    TUD_EPBUF_DEF(epout, XI_EP_SIZE);
} xi_epbuf_t;
CFG_TUD_MEM_SECTION static xi_epbuf_t s_buf;

static void xi_init(void)
{
    s_ep_in = s_ep_out = 0;
    s_rumble_l = s_rumble_r = s_led = 0;
}

static bool xi_deinit(void)
{
    xi_init();
    return true;
}

static void xi_reset(uint8_t rhport)
{
    (void)rhport;
    s_ep_in = s_ep_out = 0;
    s_rumble_l = s_rumble_r = 0;   // 拔插或总线复位：震动停（电脑重新枚举后会重发）；灯号留着，下次会被覆盖
}

static void arm_out(uint8_t rhport)
{
    if (s_ep_out && !usbd_edpt_busy(rhport, s_ep_out)) {
        usbd_edpt_xfer(rhport, s_ep_out, s_buf.epout, XI_EP_SIZE, false);
    }
}

// 认领 XInput 接口：接口描述符后面跟一个 17 字节的厂商描述符（类型 0x21）和两个中断端点，一并算进长度
static uint16_t xi_open(uint8_t rhport, tusb_desc_interface_t const *itf, uint16_t max_len)
{
    TU_VERIFY(itf->bInterfaceClass == TUSB_CLASS_VENDOR_SPECIFIC && itf->bInterfaceSubClass == XI_SUBCLASS &&
                  itf->bInterfaceProtocol == XI_PROTOCOL,
              0);
    uint8_t const *p = (uint8_t const *)itf;
    uint8_t const *const end = p + max_len;
    uint16_t len = tu_desc_len(p);
    p = tu_desc_next(p);
    while (p < end && tu_desc_next(p) <= end) {
        const uint8_t type = tu_desc_type(p);
        if (type == TUSB_DESC_INTERFACE || type == TUSB_DESC_INTERFACE_ASSOCIATION) break;
        if (type == TUSB_DESC_ENDPOINT) {
            tusb_desc_endpoint_t const *ep = (tusb_desc_endpoint_t const *)p;
            TU_ASSERT(usbd_edpt_open(rhport, ep), 0);
            if (tu_edpt_dir(ep->bEndpointAddress) == TUSB_DIR_IN) s_ep_in = ep->bEndpointAddress;
            else s_ep_out = ep->bEndpointAddress;
        }
        len += tu_desc_len(p);
        p = tu_desc_next(p);
    }
    s_rhport = rhport;
    arm_out(rhport);
    return len;
}

static bool xi_control_xfer_cb(uint8_t rhport, uint8_t stage, tusb_control_request_t const *request)
{
    (void)rhport; (void)stage; (void)request;
    return false;   // 不接：STALL
}

// 电脑发来的报告：震动、玩家灯；别的忽略
static void on_out(const uint8_t *d, uint32_t n)
{
    if (n >= 5 && d[0] == 0x00 && d[1] >= 0x08) {
        s_rumble_l = d[3];
        s_rumble_r = d[4];
    } else if (n >= 3 && d[0] == 0x01 && d[1] == 0x03) {
        s_led = d[2] & 0x0F;
    }
}

static bool xi_xfer_cb(uint8_t rhport, uint8_t ep_addr, xfer_result_t result, uint32_t xferred_bytes)
{
    if (ep_addr == s_ep_out) {
        if (result == XFER_RESULT_SUCCESS) on_out(s_buf.epout, xferred_bytes);
        arm_out(rhport);
    } else if (ep_addr == s_ep_in) {
        hid_core_pad_in_done();   // 轮询探针等着它：电脑取走一份就发下一份
    }
    return true;
}

static const usbd_class_driver_t s_driver = {
    .name = "XINPUT",
    .init = xi_init,
    .deinit = xi_deinit,
    .reset = xi_reset,
    .open = xi_open,
    .control_xfer_cb = xi_control_xfer_cb,
    .xfer_cb = xi_xfer_cb,
    .xfer_isr = NULL,
    .sof = NULL,
};

// 协议栈启动时取附加的类驱动。hid 模式的描述符里没有它认的接口，open 不认领，不影响 HID
usbd_class_driver_t const *usbd_app_driver_get_cb(uint8_t *driver_count)
{
    *driver_count = 1;
    return &s_driver;
}

bool xinput_ready(void)
{
    return s_ep_in && tud_mounted() && !tud_suspended() && !usbd_edpt_busy(s_rhport, s_ep_in);
}

bool xinput_send(const uint8_t *report, uint16_t len)
{
    if (!s_ep_in || !tud_mounted() || len > XI_EP_SIZE) return false;
    if (!usbd_edpt_claim(s_rhport, s_ep_in)) return false;
    memcpy(s_buf.epin, report, len);
    if (!usbd_edpt_xfer(s_rhport, s_ep_in, s_buf.epin, len, false)) {
        usbd_edpt_release(s_rhport, s_ep_in);
        ESP_LOGD(TAG, "IN 端点发送失败");
        return false;
    }
    return true;
}

void xinput_feedback(uint8_t *rumble_l, uint8_t *rumble_r, uint8_t *led)
{
    if (rumble_l) *rumble_l = s_rumble_l;
    if (rumble_r) *rumble_r = s_rumble_r;
    if (led) *led = s_led;
}
