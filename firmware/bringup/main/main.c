// M0 点亮固件：屏幕测试图、RGB 灯珠、Wi-Fi 扫描、BOOT 键、串口截屏。
// 串口命令（USB 串口 / JTAG）：
//   info                 打印设备信息
//   snap                 截屏，输出 SNAP-BEGIN w h / base64 / SNAP-END
//   rot 0|1              0 竖屏 1 横屏（存 NVS 后重启）
//   inv 0|1              反色（存 NVS 后重启）
//   bgr 0|1              颜色顺序 RGB / BGR（存 NVS 后重启）
//   clk <MHz>            SPI 时钟（存 NVS 后重启）
//   gap <n>              面板偏移（存 NVS 后重启）
//   bl <0-100>           背光亮度
//   led <r> <g> <b>      灯珠颜色（停止轮换）；led auto 恢复轮换
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_psram.h"
#include "esp_heap_caps.h"
#include "esp_idf_version.h"
#include "esp_app_desc.h"
#include "esp_ota_ops.h"
#include "nvs_flash.h"
#include "nvs.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "driver/gpio.h"
#include "driver/ledc.h"
#include "driver/spi_master.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_panel_vendor.h"
#include "esp_lvgl_port.h"
#include "led_strip.h"
#include "mbedtls/base64.h"

#include "stick_board.h"

static const char *TAG = "m0";

// ---------- 设置（NVS） ----------

typedef struct {
    int32_t rot;     // 0 竖屏，1 横屏
    int32_t inv;
    int32_t bgr;
    int32_t clk_mhz;
    int32_t gap;
} lcd_settings_t;

static lcd_settings_t s_set = {.rot = 1, .inv = 1, .bgr = 0, .clk_mhz = 40, .gap = BOARD_LCD_GAP};

static void settings_load(void)
{
    nvs_handle_t h;
    if (nvs_open("m0", NVS_READONLY, &h) != ESP_OK) {
        return;
    }
    nvs_get_i32(h, "rot", &s_set.rot);
    nvs_get_i32(h, "inv", &s_set.inv);
    nvs_get_i32(h, "bgr", &s_set.bgr);
    nvs_get_i32(h, "clk", &s_set.clk_mhz);
    nvs_get_i32(h, "gap", &s_set.gap);
    nvs_close(h);
}

static void settings_save_and_restart(const char *key, int32_t v)
{
    nvs_handle_t h;
    ESP_ERROR_CHECK(nvs_open("m0", NVS_READWRITE, &h));
    ESP_ERROR_CHECK(nvs_set_i32(h, key, v));
    ESP_ERROR_CHECK(nvs_commit(h));
    nvs_close(h);
    printf("OK %s=%ld，重启\n", key, (long)v);
    fflush(stdout);
    vTaskDelay(pdMS_TO_TICKS(100));
    esp_restart();
}

// ---------- 背光 ----------

static void backlight_init(void)
{
    ledc_timer_config_t t = {
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .duty_resolution = LEDC_TIMER_10_BIT,
        .timer_num = LEDC_TIMER_0,
        .freq_hz = 5000,
        .clk_cfg = LEDC_AUTO_CLK,
    };
    ESP_ERROR_CHECK(ledc_timer_config(&t));
    ledc_channel_config_t c = {
        .gpio_num = BOARD_LCD_BL,
        .speed_mode = LEDC_LOW_SPEED_MODE,
        .channel = LEDC_CHANNEL_0,
        .timer_sel = LEDC_TIMER_0,
        .duty = 0,
    };
    ESP_ERROR_CHECK(ledc_channel_config(&c));
}

static void backlight_set(int percent)
{
    if (percent < 0) percent = 0;
    if (percent > 100) percent = 100;
    ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, 1023 * percent / 100);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0);
}

// ---------- 屏幕 ----------

static lv_display_t *s_disp;
static lv_obj_t *s_lbl_info, *s_lbl_wifi, *s_lbl_boot, *s_lbl_led;

static void lcd_init(void)
{
    spi_bus_config_t bus = {
        .mosi_io_num = BOARD_LCD_MOSI,
        .miso_io_num = -1,
        .sclk_io_num = BOARD_LCD_SCLK,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = BOARD_LCD_NATIVE_W * BOARD_LCD_NATIVE_H * 2,
    };
    ESP_ERROR_CHECK(spi_bus_initialize(BOARD_LCD_HOST, &bus, SPI_DMA_CH_AUTO));

    esp_lcd_panel_io_handle_t io;
    esp_lcd_panel_io_spi_config_t io_cfg = {
        .dc_gpio_num = BOARD_LCD_DC,
        .cs_gpio_num = BOARD_LCD_CS,
        .pclk_hz = s_set.clk_mhz * 1000 * 1000,
        .lcd_cmd_bits = 8,
        .lcd_param_bits = 8,
        .spi_mode = 0,
        .trans_queue_depth = 10,
    };
    ESP_ERROR_CHECK(esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)BOARD_LCD_HOST, &io_cfg, &io));

    esp_lcd_panel_handle_t panel;
    esp_lcd_panel_dev_config_t pc = {
        .reset_gpio_num = BOARD_LCD_RST,
        .rgb_ele_order = s_set.bgr ? LCD_RGB_ELEMENT_ORDER_BGR : LCD_RGB_ELEMENT_ORDER_RGB,
        .bits_per_pixel = 16,
    };
    ESP_ERROR_CHECK(esp_lcd_new_panel_st7789(io, &pc, &panel));
    ESP_ERROR_CHECK(esp_lcd_panel_reset(panel));
    ESP_ERROR_CHECK(esp_lcd_panel_init(panel));
    ESP_ERROR_CHECK(esp_lcd_panel_invert_color(panel, s_set.inv != 0));

    const bool land = s_set.rot != 0;
    const int hres = land ? BOARD_LCD_NATIVE_H : BOARD_LCD_NATIVE_W;
    const int vres = land ? BOARD_LCD_NATIVE_W : BOARD_LCD_NATIVE_H;

    lvgl_port_cfg_t port_cfg = ESP_LVGL_PORT_INIT_CONFIG();
    port_cfg.task_affinity = 1;
    ESP_ERROR_CHECK(lvgl_port_init(&port_cfg));

    lvgl_port_display_cfg_t dc = {
        .io_handle = io,
        .panel_handle = panel,
        .buffer_size = hres * 40,
        .double_buffer = true,
        .hres = hres,
        .vres = vres,
        .monochrome = false,
        .color_format = LV_COLOR_FORMAT_RGB565,
        .rotation = {
            .swap_xy = land,
            .mirror_x = land,
            .mirror_y = false,
        },
        .flags = {
            .buff_dma = true,
            .swap_bytes = true,
        },
    };
    s_disp = lvgl_port_add_disp(&dc);
    // 面板显存 240×320，屏只露出 172 列：偏移竖屏在 x，横屏在 y
    ESP_ERROR_CHECK(esp_lcd_panel_set_gap(panel, land ? 0 : s_set.gap, land ? s_set.gap : 0));
    ESP_ERROR_CHECK(esp_lcd_panel_disp_on_off(panel, true));
    ESP_LOGI(TAG, "LCD %dx%d rot=%ld inv=%ld bgr=%ld clk=%ldMHz gap=%ld", hres, vres, (long)s_set.rot,
             (long)s_set.inv, (long)s_set.bgr, (long)s_set.clk_mhz, (long)s_set.gap);
}

static lv_obj_t *bar(lv_obj_t *parent, lv_color_t c, const char *txt, int x, int y, int w, int h)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_set_style_bg_color(o, c, 0);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    lv_obj_set_pos(o, x, y);
    lv_obj_set_size(o, w, h);
    lv_obj_t *l = lv_label_create(o);
    lv_label_set_text(l, txt);
    lv_obj_set_style_text_color(l, lv_color_black(), 0);
    lv_obj_center(l);
    return o;
}

static void ui_build(void)
{
    lvgl_port_lock(0);
    const int W = lv_display_get_horizontal_resolution(s_disp);
    const int H = lv_display_get_vertical_resolution(s_disp);
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_scrollable(scr, false);

    // 贴边 1px 白框：偏移不对时某一边会缺或出现花边
    lv_obj_t *frame = lv_obj_create(scr);
    lv_obj_remove_style_all(frame);
    lv_obj_set_size(frame, W, H);
    lv_obj_set_pos(frame, 0, 0);
    lv_obj_set_style_border_color(frame, lv_color_white(), 0);
    lv_obj_set_style_border_width(frame, 1, 0);
    lv_obj_set_style_border_opa(frame, LV_OPA_COVER, 0);

    // 四角 6×6 方块：左上白、右上红、左下绿、右下蓝
    bar(scr, lv_color_white(), "", 0, 0, 6, 6);
    bar(scr, lv_color_hex(0xFF0000), "", W - 6, 0, 6, 6);
    bar(scr, lv_color_hex(0x00FF00), "", 0, H - 6, 6, 6);
    bar(scr, lv_color_hex(0x0000FF), "", W - 6, H - 6, 6, 6);

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "esp-stick M0  TOP");
    lv_obj_set_style_text_font(title, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(title, lv_color_white(), 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 8);

    const int bw = (W - 24) / 3;
    const int by = 36;
    bar(scr, lv_color_hex(0xFF0000), "RED", 8, by, bw, 28);
    bar(scr, lv_color_hex(0x00FF00), "GREEN", 12 + bw, by, bw, 28);
    bar(scr, lv_color_hex(0x0000FF), "BLUE", 16 + 2 * bw, by, bw, 28);

    s_lbl_info = lv_label_create(scr);
    s_lbl_wifi = lv_label_create(scr);
    s_lbl_boot = lv_label_create(scr);
    s_lbl_led = lv_label_create(scr);
    lv_obj_t *ls[] = {s_lbl_info, s_lbl_wifi, s_lbl_boot, s_lbl_led};
    for (int i = 0; i < 4; i++) {
        lv_obj_set_style_text_color(ls[i], lv_color_hex(0xDDDDDD), 0);
        lv_obj_set_pos(ls[i], 10, by + 36 + i * 20);
    }
    lv_label_set_text_fmt(s_lbl_info, "%dx%d rot=%ld inv=%ld bgr=%ld %ldMHz", W, H, (long)s_set.rot,
                          (long)s_set.inv, (long)s_set.bgr, (long)s_set.clk_mhz);
    lv_label_set_text(s_lbl_wifi, "WiFi: scanning...");
    lv_label_set_text(s_lbl_boot, "BOOT: 0");
    lv_label_set_text(s_lbl_led, "LED: -");
    lvgl_port_unlock();
}

static void ui_text(lv_obj_t *l, const char *txt)
{
    lvgl_port_lock(0);
    lv_label_set_text(l, txt);
    lvgl_port_unlock();
}

static void snap_dump(void)
{
    lvgl_port_lock(0);
    lv_draw_buf_t *b = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_RGB565);
    lvgl_port_unlock();
    if (!b) {
        printf("SNAP-ERROR no memory\n");
        return;
    }
    const int w = b->header.w, h = b->header.h, stride = b->header.stride;
    printf("SNAP-BEGIN %d %d\n", w, h);
    // 每行像素数据单独编码会多填充，这里拼成连续流，每 57 字节一行 base64
    static uint8_t chunk[57];
    static unsigned char out[80];
    int n = 0;
    for (int y = 0; y < h; y++) {
        const uint8_t *row = b->data + y * stride;
        for (int i = 0; i < w * 2; i++) {
            chunk[n++] = row[i];
            if (n == sizeof(chunk)) {
                size_t ol;
                mbedtls_base64_encode(out, sizeof(out), &ol, chunk, n);
                out[ol] = 0;
                printf("%s\n", out);
                n = 0;
            }
        }
    }
    if (n) {
        size_t ol;
        mbedtls_base64_encode(out, sizeof(out), &ol, chunk, n);
        out[ol] = 0;
        printf("%s\n", out);
    }
    printf("SNAP-END\n");
    fflush(stdout);
    lv_draw_buf_destroy(b);
}

// ---------- RGB 灯珠 ----------

static led_strip_handle_t s_led;
static volatile bool s_led_auto = true;

static void led_init(void)
{
    led_strip_config_t sc = {
        .strip_gpio_num = BOARD_RGB_GPIO,
        .max_leds = BOARD_RGB_COUNT,
        .led_model = LED_MODEL_WS2812,
        .color_component_format = LED_STRIP_COLOR_COMPONENT_FMT_GRB,
    };
    led_strip_rmt_config_t rc = {
        .resolution_hz = 10 * 1000 * 1000,
    };
    ESP_ERROR_CHECK(led_strip_new_rmt_device(&sc, &rc, &s_led));
    led_strip_clear(s_led);
}

static void led_rgb(int r, int g, int b)
{
    led_strip_set_pixel(s_led, 0, r, g, b);
    led_strip_refresh(s_led);
}

static void led_task(void *arg)
{
    static const struct { const char *name; uint8_t r, g, b; } seq[] = {
        {"LED: RED", 40, 0, 0}, {"LED: GREEN", 0, 40, 0}, {"LED: BLUE", 0, 0, 40}, {"LED: OFF", 0, 0, 0},
    };
    int i = 0;
    for (;;) {
        if (s_led_auto) {
            led_rgb(seq[i].r, seq[i].g, seq[i].b);
            ui_text(s_lbl_led, seq[i].name);
            i = (i + 1) % 4;
        }
        vTaskDelay(pdMS_TO_TICKS(1500));
    }
}

// ---------- BOOT 键 ----------

static void boot_task(void *arg)
{
    gpio_config_t c = {
        .pin_bit_mask = 1ULL << BOARD_BOOT_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&c);
    int last = 1, count = 0;
    char txt[32];
    for (;;) {
        int v = gpio_get_level(BOARD_BOOT_GPIO);
        if (v != last) {
            last = v;
            if (v == 0) {
                count++;
                ESP_LOGI(TAG, "BOOT 按下 %d", count);
            }
            snprintf(txt, sizeof(txt), "BOOT: %d %s", count, v == 0 ? "DOWN" : "UP");
            ui_text(s_lbl_boot, txt);
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

// ---------- Wi-Fi 扫描 ----------

static void wifi_scan(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_start());

    char txt[64];
    if (esp_wifi_scan_start(NULL, true) != ESP_OK) {
        ui_text(s_lbl_wifi, "WiFi: scan failed");
        return;
    }
    uint16_t n = 0;
    esp_wifi_scan_get_ap_num(&n);
    uint16_t max = 20;
    wifi_ap_record_t *recs = calloc(max, sizeof(*recs));
    esp_wifi_scan_get_ap_records(&max, recs);
    int best = -127;
    for (int i = 0; i < max; i++) {
        if (recs[i].rssi > best) best = recs[i].rssi;
    }
    free(recs);
    ESP_LOGI(TAG, "Wi-Fi 扫到 %u 个热点，最强 %d dBm", n, best);
    snprintf(txt, sizeof(txt), "WiFi: %u APs, best %d dBm", n, best);
    ui_text(s_lbl_wifi, txt);
}

// ---------- 信息与命令 ----------

static void print_info(void)
{
    esp_chip_info_t ci;
    esp_chip_info(&ci);
    uint32_t flash = 0;
    esp_flash_get_size(NULL, &flash);
    const esp_partition_t *run = esp_ota_get_running_partition();
    printf("INFO chip=esp32s3 rev=%d.%d cores=%d flash=%luMB psram=%uMB idf=%s app=%s part=%s reset=%d heap=%u psram_free=%u\n",
           ci.revision / 100, ci.revision % 100, ci.cores, (unsigned long)(flash >> 20),
           (unsigned)(esp_psram_get_size() >> 20), esp_get_idf_version(), esp_app_get_description()->version,
           run ? run->label : "?", esp_reset_reason(), (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
           (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    fflush(stdout);
}

static void console_task(void *arg)
{
    char line[96];
    for (;;) {
        if (!fgets(line, sizeof(line), stdin)) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        line[strcspn(line, "\r\n")] = 0;
        char *cmd = strtok(line, " ");
        if (!cmd) continue;
        char *a1 = strtok(NULL, " ");
        char *a2 = strtok(NULL, " ");
        char *a3 = strtok(NULL, " ");
        if (!strcmp(cmd, "info")) {
            print_info();
        } else if (!strcmp(cmd, "snap")) {
            snap_dump();
        } else if (!strcmp(cmd, "rot") && a1) {
            settings_save_and_restart("rot", atoi(a1));
        } else if (!strcmp(cmd, "inv") && a1) {
            settings_save_and_restart("inv", atoi(a1));
        } else if (!strcmp(cmd, "bgr") && a1) {
            settings_save_and_restart("bgr", atoi(a1));
        } else if (!strcmp(cmd, "clk") && a1) {
            settings_save_and_restart("clk", atoi(a1));
        } else if (!strcmp(cmd, "gap") && a1) {
            settings_save_and_restart("gap", atoi(a1));
        } else if (!strcmp(cmd, "bl") && a1) {
            backlight_set(atoi(a1));
            printf("OK bl=%d\n", atoi(a1));
        } else if (!strcmp(cmd, "led") && a1 && !strcmp(a1, "auto")) {
            s_led_auto = true;
            printf("OK led auto\n");
        } else if (!strcmp(cmd, "led") && a1 && a2 && a3) {
            s_led_auto = false;
            led_rgb(atoi(a1), atoi(a2), atoi(a3));
            printf("OK led %s %s %s\n", a1, a2, a3);
        } else {
            printf("ERR unknown: %s\n", cmd);
        }
        fflush(stdout);
    }
}

static void console_init(void)
{
    usb_serial_jtag_driver_config_t cfg = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&cfg));
    usb_serial_jtag_vfs_use_driver();
    setvbuf(stdin, NULL, _IONBF, 0);
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    settings_load();
    console_init();
    print_info();

    backlight_init();
    lcd_init();
    ui_build();
    backlight_set(80);

    led_init();
    xTaskCreatePinnedToCore(led_task, "led", 3072, NULL, 3, NULL, 0);
    xTaskCreatePinnedToCore(boot_task, "boot", 3072, NULL, 3, NULL, 0);
    xTaskCreatePinnedToCore(console_task, "console", 6144, NULL, 4, NULL, 0);

    wifi_scan();
    ESP_LOGI(TAG, "M0 ready");
}
