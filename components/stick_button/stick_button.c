// BOOT 键：10 ms 轮询，连续 2 次（20 ms）一致才算变化。GPIO0 是启动脚，只读不驱动。
#include "stick_button.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_check.h"
#include "driver/gpio.h"
#include "stick_board.h"

static const char *TAG = "button";

#define POLL_MS     10
#define DEBOUNCE_N  2
#define MAX_SUBS    4

static struct { button_cb_t cb; void *ctx; } s_subs[MAX_SUBS];
static int s_nsubs;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static button_filter_t s_filter;
static void *s_filter_ctx;
static volatile bool s_down;
static volatile bool s_stop;   // 这一手势里有急停的一按
static bool s_inited;

static void emit(button_event_t ev)
{
    portENTER_CRITICAL(&s_mux);
    int n = s_nsubs;
    typeof(s_subs) subs;
    for (int i = 0; i < n; i++) subs[i] = s_subs[i];
    const button_filter_t filter = s_filter;
    void *const filter_ctx = s_filter_ctx;
    portEXIT_CRITICAL(&s_mux);
    if (filter && filter(ev, filter_ctx) && ev != BUTTON_DOWN) return;
    for (int i = 0; i < n; i++) subs[i].cb(ev, subs[i].ctx);
}

// 手势：短按松开后等 BUTTON_DOUBLE_MS，期间再按下就是第二下（短按松开发双击），等满没有就发单击。
// 按住满 BUTTON_LONG_MS 发长按（这一按松开不再发单击 / 双击），满 BUTTON_HOLD_MS 再发 HOLD。
static void button_task(void *arg)
{
    bool stable = gpio_get_level(BOARD_BOOT_GPIO) == 0;
    s_down = stable;
    int same = 0;
    uint32_t held_ms = 0, gap_ms = 0;
    bool long_sent = stable, hold_sent = stable;   // 开机时已按着的那一按不算手势
    bool pending = false;   // 有一次短按在等第二下
    bool second = false;    // 这一按是第二下
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
        bool raw = gpio_get_level(BOARD_BOOT_GPIO) == 0;
        if (raw != stable) {
            if (++same >= DEBOUNCE_N) {
                stable = raw;
                same = 0;
                s_down = stable;
                if (stable) {
                    held_ms = 0;
                    long_sent = hold_sent = false;
                    second = pending;
                    pending = false;
                    if (!second) s_stop = false;   // 新手势；双击的第二下保留第一下的标记
                    emit(BUTTON_DOWN);
                } else {
                    emit(BUTTON_UP);
                    if (long_sent) {
                        second = false;
                    } else if (second) {
                        second = false;
                        emit(BUTTON_DOUBLE);
                    } else {
                        pending = true;
                        gap_ms = 0;
                    }
                }
            }
        } else {
            same = 0;
        }
        if (stable) {
            held_ms += POLL_MS;
            if (!long_sent && held_ms >= BUTTON_LONG_MS) {
                long_sent = true;
                emit(BUTTON_LONG);
            }
            if (!hold_sent && held_ms >= BUTTON_HOLD_MS) {
                hold_sent = true;
                emit(BUTTON_HOLD);
            }
        } else if (pending) {
            gap_ms += POLL_MS;
            if (gap_ms >= BUTTON_DOUBLE_MS) {
                pending = false;
                emit(BUTTON_CLICK);
            }
        }
    }
}

esp_err_t button_init(void)
{
    if (s_inited) return ESP_OK;
    gpio_config_t c = {
        .pin_bit_mask = 1ULL << BOARD_BOOT_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&c), TAG, "gpio");
    if (xTaskCreatePinnedToCore(button_task, "button", 3072, NULL, 4, NULL, 0) != pdPASS) return ESP_ERR_NO_MEM;
    s_inited = true;
    return ESP_OK;
}

bool button_is_down(void)
{
    if (!s_inited) return gpio_get_level(BOARD_BOOT_GPIO) == 0;
    return s_down;
}

esp_err_t button_subscribe(button_cb_t cb, void *ctx)
{
    ESP_RETURN_ON_FALSE(cb, ESP_ERR_INVALID_ARG, TAG, "cb");
    esp_err_t err = ESP_OK;
    portENTER_CRITICAL(&s_mux);
    if (s_nsubs < MAX_SUBS) {
        s_subs[s_nsubs].cb = cb;
        s_subs[s_nsubs].ctx = ctx;
        s_nsubs++;
    } else {
        err = ESP_ERR_NO_MEM;
    }
    portEXIT_CRITICAL(&s_mux);
    return err;
}

esp_err_t button_set_filter(button_filter_t fn, void *ctx)
{
    portENTER_CRITICAL(&s_mux);
    s_filter = fn;
    s_filter_ctx = ctx;
    portEXIT_CRITICAL(&s_mux);
    return ESP_OK;
}

void button_mark_stop(void) { s_stop = true; }
bool button_press_stop(void) { return s_stop; }
