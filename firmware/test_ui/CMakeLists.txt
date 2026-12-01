cmake_minimum_required(VERSION 3.22)
# 只编 stick_ui；stick_display / stick_led 用 stubs/ 下的替身
set(EXTRA_COMPONENT_DIRS
    ../../components/stick_board
    ../../components/stick_status
    ../../components/stick_ui
    stubs/stick_display
    stubs/stick_led)
set(SDKCONFIG_DEFAULTS "../common.defaults")
set(PROJECT_VER "0.0.1")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(test_ui)
