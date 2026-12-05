cmake_minimum_required(VERSION 3.22)
# 组件全部在 ../../components；测试替身放在各测试项目里，不会混进来
set(EXTRA_COMPONENT_DIRS ../../components)
set(SDKCONFIG_DEFAULTS "../common.defaults;sdkconfig.defaults")
set(PROJECT_VER "0.1.2")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# 只编 main 实际依赖的组件：没引用的组件（TinyUSB、Lua、littlefs 等）不进恢复固件
idf_build_set_property(MINIMAL_BUILD ON)
project(stick_kernel)
