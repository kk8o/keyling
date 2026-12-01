cmake_minimum_required(VERSION 3.22)
# 编 stick_apps 与内核底座；stick_lua 用 stubs/ 下的替身（真组件正由别的工作包编写）。
# 组件逐个列出，不整目录引入 ../../components。
set(EXTRA_COMPONENT_DIRS
    ../../components/stick_board
    ../../components/stick_status
    ../../components/stick_net
    ../../components/stick_ota
    ../../components/stick_log
    ../../components/stick_console
    ../../components/stick_display
    ../../components/stick_led
    ../../components/stick_button
    ../../components/stick_ui
    ../../components/stick_core
    ../../components/stick_apps
    stubs/stick_lua)
set(SDKCONFIG_DEFAULTS "../common.defaults;sdkconfig.defaults")
set(PROJECT_VER "0.0.1")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(test_apps)
