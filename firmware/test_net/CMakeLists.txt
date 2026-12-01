cmake_minimum_required(VERSION 3.22)
set(EXTRA_COMPONENT_DIRS
    ../../components/stick_board
    ../../components/stick_status
    ../../components/stick_net
    ../../components/stick_ota
    ../../components/stick_log
    ../../components/stick_console)
set(SDKCONFIG_DEFAULTS "../common.defaults")
set(PROJECT_VER "0.0.1")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(test_net)
