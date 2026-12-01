// stick_hid 测试桩：只为编译 Lua 运行时，所有动作都拒绝。
#include "stick_hid.h"

hid_usb_mode_t hid_usb_mode(void) { return HID_USB_SERIAL; }
esp_err_t hid_usb_mode_set(hid_usb_mode_t mode) { (void)mode; return ESP_ERR_NOT_SUPPORTED; }
esp_err_t hid_init(void) { return ESP_ERR_NOT_SUPPORTED; }
bool hid_mounted(void) { return false; }

int hid_key_code(const char *name) { (void)name; return -1; }
int hid_mod_bit(const char *name) { (void)name; return -1; }
int hid_media_code(const char *name) { (void)name; return -1; }
int hid_button_bit(const char *name) { (void)name; return -1; }

esp_err_t hid_arm(uint32_t seconds) { (void)seconds; return ESP_ERR_NOT_SUPPORTED; }
void hid_disarm(void) {}
bool hid_armed(void) { return false; }
void hid_app_allow(bool allow) { (void)allow; }
void hid_stop(const char *why) { (void)why; }

esp_err_t hid_submit(const hid_action_t *actions, size_t n, hid_src_t src, uint32_t *seq)
{
    (void)actions;
    (void)n;
    (void)src;
    if (seq) *seq = 0;
    return ESP_ERR_NOT_SUPPORTED;
}

esp_err_t hid_submit_tag(const hid_action_t *actions, size_t n, hid_src_t src, const char *tag, uint32_t *seq)
{
    (void)tag;
    return hid_submit(actions, n, src, seq);
}

bool hid_tag_valid(const char *tag) { (void)tag; return false; }

const char *hid_timeline_check(const uint8_t rec[HID_TL_REC_SIZE]) { (void)rec; return "不支持"; }

esp_err_t hid_submit_timeline(const uint8_t *rec, size_t n, hid_src_t src, uint32_t *seq, size_t *bad)
{
    (void)rec;
    (void)n;
    (void)src;
    if (seq) *seq = 0;
    if (bad) *bad = 0;
    return ESP_ERR_NOT_SUPPORTED;
}

esp_err_t hid_submit_timeline_tag(const uint8_t *rec, size_t n, hid_src_t src, const char *tag, uint32_t *seq,
                                  size_t *bad)
{
    (void)tag;
    return hid_submit_timeline(rec, n, src, seq, bad);
}

bool hid_busy(void) { return false; }

void hid_state_json(cJSON *o) { (void)o; }
