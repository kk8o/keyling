// ST7789 + LVGL + 背光 + 截屏。
// 渲染：esp_lvgl_port 管 LVGL 任务、锁和 tick；flush 回调换成自己的：
//   1) 把这一块（LVGL 原生 RGB565 小端、显示坐标）拷进 PSRAM 影子帧缓冲；
//   2) 原地字节交换成面板要的大端；
//   3) esp_lcd_panel_draw_bitmap 经 DMA 送出，传完由 esp_lvgl_port 注册的 IO 回调调 lv_display_flush_ready。
// 旋转走面板硬件（swap_xy / mirror），LVGL 自身旋转保持 0，所以 flush 的区域就是屏幕坐标。
#include "stick_display.h"
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "esp_check.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "driver/ledc.h"
#include "driver/spi_master.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_panel_vendor.h"
#include "esp_lvgl_port.h"
#include "stick_board.h"

static const char *TAG = "display";

#define BL_RES       LEDC_TIMER_10_BIT
#define BL_MAX       1023
#define BL_TIMER     LEDC_TIMER_0
#define BL_CHANNEL   LEDC_CHANNEL_0
#define DRAW_LINES   40

static lv_display_t *s_disp;
static esp_lcd_panel_handle_t s_panel;
static uint16_t *s_shadow;  // PSRAM，w*h 个像素，RGB565 小端
static uint16_t s_w, s_h;
static uint8_t s_bl = 0;

static esp_err_t backlight_init(void)
{
    ledc_timer_config_t t = {
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .duty_resolution = BL_RES,
        .timer_num = BL_TIMER,
        .freq_hz = 5000,
        .clk_cfg = LEDC_AUTO_CLK,
    };
    ESP_RETURN_ON_ERROR(ledc_timer_config(&t), TAG, "ledc timer");
    ledc_channel_config_t c = {
        .gpio_num = BOARD_LCD_BL,
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .channel = BL_CHANNEL,
        .timer_sel = BL_TIMER,
        .duty = 0,
    };
    return ledc_channel_config(&c);
}

void display_backlight(uint8_t pct)
{
    if (pct > 100) pct = 100;
    s_bl = pct;
    ledc_set_duty(LEDC_LOW_SPEED_MODE, BL_CHANNEL, BL_MAX * pct / 100);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, BL_CHANNEL);
}

uint8_t display_backlight_get(void) { return s_bl; }

static void flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map)
{
    const int x1 = area->x1, y1 = area->y1, x2 = area->x2, y2 = area->y2;
    const int aw = x2 - x1 + 1;
    uint16_t *src = (uint16_t *)px_map;

    if (s_shadow && x1 >= 0 && y1 >= 0 && x2 < s_w && y2 < s_h) {
        for (int y = y1; y <= y2; y++) {
            memcpy(&s_shadow[y * s_w + x1], &src[(y - y1) * aw], aw * sizeof(uint16_t));
        }
    }
    lv_draw_sw_rgb565_swap(px_map, (uint32_t)aw * (y2 - y1 + 1));
    esp_lcd_panel_draw_bitmap(s_panel, x1, y1, x2 + 1, y2 + 1, px_map);
}

// 面板显存上电后是随机内容：开显示之前整片（240×320，比露出来的 172 列宽）写成黑色，开显示那一刻就不花屏。
// 缓冲是全 0、内容不变，同一块反复送出；最后发一条 NOP（tx_param 会先等排队的传输都发完）再释放。
static esp_err_t panel_clear(esp_lcd_panel_io_handle_t io)
{
    const int w = BOARD_LCD_NATIVE_W + 2 * BOARD_LCD_GAP, h = BOARD_LCD_NATIVE_H, lines = 8;
    uint16_t *z = heap_caps_calloc((size_t)w * lines, sizeof(uint16_t), MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    if (!z) return ESP_ERR_NO_MEM;
    esp_err_t err = ESP_OK;
    for (int y = 0; y < h && err == ESP_OK; y += lines) err = esp_lcd_panel_draw_bitmap(s_panel, 0, y, w, y + lines, z);
    esp_err_t e2 = esp_lcd_panel_io_tx_param(io, 0x00 /* NOP */, NULL, 0);
    free(z);
    return err != ESP_OK ? err : e2;
}

esp_err_t display_init(display_orient_t orient)
{
    if (s_disp) return ESP_OK;
    const bool land = orient == DISPLAY_LANDSCAPE;
    s_w = land ? BOARD_LCD_NATIVE_H : BOARD_LCD_NATIVE_W;
    s_h = land ? BOARD_LCD_NATIVE_W : BOARD_LCD_NATIVE_H;

    ESP_RETURN_ON_ERROR(backlight_init(), TAG, "backlight");

    spi_bus_config_t bus = {
        .mosi_io_num = BOARD_LCD_MOSI,
        .miso_io_num = -1,
        .sclk_io_num = BOARD_LCD_SCLK,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = s_w * DRAW_LINES * sizeof(uint16_t),
    };
    ESP_RETURN_ON_ERROR(spi_bus_initialize(BOARD_LCD_HOST, &bus, SPI_DMA_CH_AUTO), TAG, "spi bus");

    esp_lcd_panel_io_handle_t io;
    esp_lcd_panel_io_spi_config_t io_cfg = {
        .dc_gpio_num = BOARD_LCD_DC,
        .cs_gpio_num = BOARD_LCD_CS,
        .pclk_hz = BOARD_LCD_SPI_MHZ * 1000 * 1000,
        .lcd_cmd_bits = 8,
        .lcd_param_bits = 8,
        .spi_mode = 0,
        .trans_queue_depth = 10,
    };
    ESP_RETURN_ON_ERROR(esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)BOARD_LCD_HOST, &io_cfg, &io), TAG, "panel io");

    esp_lcd_panel_dev_config_t pc = {
        .reset_gpio_num = BOARD_LCD_RST,
        .rgb_ele_order = BOARD_LCD_BGR ? LCD_RGB_ELEMENT_ORDER_BGR : LCD_RGB_ELEMENT_ORDER_RGB,
        .bits_per_pixel = 16,
    };
    ESP_RETURN_ON_ERROR(esp_lcd_new_panel_st7789(io, &pc, &s_panel), TAG, "st7789");
    ESP_RETURN_ON_ERROR(esp_lcd_panel_reset(s_panel), TAG, "reset");
    ESP_RETURN_ON_ERROR(esp_lcd_panel_init(s_panel), TAG, "init");
    ESP_RETURN_ON_ERROR(esp_lcd_panel_invert_color(s_panel, BOARD_LCD_INVERT != 0), TAG, "invert");
    // 清不掉也照常往下走：最多开机那一下花一点，不值得为它不开机
    if (panel_clear(io) != ESP_OK) ESP_LOGW(TAG, "panel clear failed");

    s_shadow = heap_caps_calloc((size_t)s_w * s_h, sizeof(uint16_t), MALLOC_CAP_SPIRAM);
    if (!s_shadow) ESP_LOGW(TAG, "no PSRAM for shadow framebuffer, snap disabled");

    lvgl_port_cfg_t port_cfg = ESP_LVGL_PORT_INIT_CONFIG();
    port_cfg.task_affinity = 1;
    ESP_RETURN_ON_ERROR(lvgl_port_init(&port_cfg), TAG, "lvgl port");

    lvgl_port_display_cfg_t dc = {
        .io_handle = io,
        .panel_handle = s_panel,
        .buffer_size = s_w * DRAW_LINES,
        .double_buffer = true,
        .hres = s_w,
        .vres = s_h,
        .monochrome = false,
        .color_format = LV_COLOR_FORMAT_RGB565,
        .rotation = {.swap_xy = land, .mirror_x = land, .mirror_y = false},
        .flags = {.buff_dma = true, .swap_bytes = false},  // 交换在自己的 flush 里做
    };
    s_disp = lvgl_port_add_disp(&dc);
    if (!s_disp) return ESP_FAIL;

    lvgl_port_lock(0);
    lv_display_set_flush_cb(s_disp, flush_cb);
    lvgl_port_unlock();

    // 面板显存 240×320，屏只露出 172 列：偏移竖屏在 x，横屏在 y
    ESP_RETURN_ON_ERROR(esp_lcd_panel_set_gap(s_panel, land ? 0 : BOARD_LCD_GAP, land ? BOARD_LCD_GAP : 0), TAG, "gap");
    ESP_RETURN_ON_ERROR(esp_lcd_panel_disp_on_off(s_panel, true), TAG, "on");
    // 背光留在 0：界面第一帧画好后，背光视图（stick_ui 的 ui_light）从 0 渐亮到设定亮度。
    // 在这里直接点亮，会先露出 LVGL 默认的空白屏，再跳成开机画面。
    ESP_LOGI(TAG, "LCD %ux%u %s, shadow %u bytes", s_w, s_h, land ? "landscape" : "portrait",
             (unsigned)(s_shadow ? s_w * s_h * 2 : 0));
    return ESP_OK;
}

lv_display_t *display_get(void) { return s_disp; }
uint16_t display_width(void) { return s_w; }
uint16_t display_height(void) { return s_h; }

bool display_lock(uint32_t timeout_ms) { return lvgl_port_lock(timeout_ms); }
void display_unlock(void) { lvgl_port_unlock(); }

esp_err_t display_snap(uint16_t **px, uint16_t *w, uint16_t *h)
{
    ESP_RETURN_ON_FALSE(px && w && h, ESP_ERR_INVALID_ARG, TAG, "args");
    ESP_RETURN_ON_FALSE(s_disp && s_shadow, ESP_ERR_INVALID_STATE, TAG, "not ready");
    const size_t n = (size_t)s_w * s_h * sizeof(uint16_t);
    uint16_t *out = heap_caps_malloc(n, MALLOC_CAP_SPIRAM);
    if (!out) out = malloc(n);
    ESP_RETURN_ON_FALSE(out, ESP_ERR_NO_MEM, TAG, "no mem");
    // 持 LVGL 锁时 LVGL 任务不在渲染，影子缓冲是完整一帧
    if (!lvgl_port_lock(2000)) {
        free(out);
        return ESP_ERR_TIMEOUT;
    }
    memcpy(out, s_shadow, n);
    lvgl_port_unlock();
    *px = out;
    *w = s_w;
    *h = s_h;
    return ESP_OK;
}
