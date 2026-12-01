// 微雪 ESP32-S3-LCD-1.47 的引脚与面板参数，全项目只在这里定义。
#pragma once

// LCD：ST7789，SPI，原生竖屏 172×320
#define BOARD_LCD_HOST        SPI2_HOST
#define BOARD_LCD_MOSI        45
#define BOARD_LCD_SCLK        40
#define BOARD_LCD_CS          42
#define BOARD_LCD_DC          41
#define BOARD_LCD_RST         39
#define BOARD_LCD_BL          48
#define BOARD_LCD_NATIVE_W    172
#define BOARD_LCD_NATIVE_H    320
#define BOARD_LCD_GAP         34      // (240 - 172) / 2，竖屏在 x，横屏在 y
#define BOARD_LCD_INVERT      1       // 要反色
#define BOARD_LCD_BGR         0       // RGB 顺序
#define BOARD_LCD_SPI_MHZ     40
// 横屏 320×172：swap_xy + mirror_x；以上 2026-11-29 实物核对

// RGB 灯珠：单线可编程
#define BOARD_RGB_GPIO        38
#define BOARD_RGB_COUNT       1       // WS2812 类，GRB 顺序（实物核对）

// BOOT 键（GPIO0，启动脚；开机后可作普通按键，按下为低）
#define BOARD_BOOT_GPIO       0

// TF 卡：SDMMC 4 线
#define BOARD_SD_CMD          15
#define BOARD_SD_CLK          14
#define BOARD_SD_D0           16
#define BOARD_SD_D1           18
#define BOARD_SD_D2           17
#define BOARD_SD_D3           21
#define BOARD_SD_ROOT         "/sd"   // FAT 挂载点（stick_sd）

// 存储区（littlefs 分区 storage）挂载点：应用 /fs/apps/<id>/，字库 /fs/fonts/，应用数据 /fs/data/<id>/
#define BOARD_FS_ROOT         "/fs"
#define BOARD_FS_PARTITION    "storage"
