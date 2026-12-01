cmake_minimum_required(VERSION 3.22)
# Lua 运行时的独立测试项目：逐个列出组件目录（不整个引 ../../components），
# stick_hid 用 stubs/ 里的同名桩组件（头文件与正式组件一致，实现全部返回不支持）
set(EXTRA_COMPONENT_DIRS
    ../../components/stick_board
    ../../components/stick_status
    ../../components/stick_log
    ../../components/stick_net
    ../../components/stick_ota
    ../../components/stick_console
    ../../components/stick_display
    ../../components/stick_led
    ../../components/stick_button
    ../../components/stick_ui
    ../../components/stick_core
    ../../components/stick_lua
    stubs/stick_hid)
set(SDKCONFIG_DEFAULTS "../common.defaults;sdkconfig.defaults")
set(PROJECT_VER "0.1.0")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(stick_test_lua)
