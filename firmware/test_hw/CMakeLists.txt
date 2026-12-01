cmake_minimum_required(VERSION 3.22)
set(EXTRA_COMPONENT_DIRS
    ../../components/stick_board
    ../../components/stick_display
    ../../components/stick_led
    ../../components/stick_button)
set(SDKCONFIG_DEFAULTS "../common.defaults")
set(PROJECT_VER "0.0.1")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(test_hw)
