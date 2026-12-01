cmake_minimum_required(VERSION 3.22)
# 工作包 D 编译测试：只列用到的组件，不扫整个 components（别的工作包正在写）
set(EXTRA_COMPONENT_DIRS
    ../../components/stick_board
    ../../components/stick_status
    ../../components/stick_net
    ../../components/stick_ota
    ../../components/stick_log
    ../../components/stick_console
    ../../components/stick_button
    ../../components/stick_display
    ../../components/stick_led
    ../../components/stick_ui
    ../../components/stick_core
    ../../components/stick_hid)
set(SDKCONFIG_DEFAULTS "../common.defaults;sdkconfig.defaults")
set(PROJECT_VER "0.0.1")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(test_hid)
