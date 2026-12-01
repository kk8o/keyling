idf_component_register(SRCS "net_core.c" "net_auth.c" "net_wifi.c" "net_api.c" "net_pair.c" "net_portal.c"
                       INCLUDE_DIRS "include"
                       REQUIRES esp_http_server esp_event
                       PRIV_REQUIRES stick_status esp_wifi esp_netif nvs_flash mbedtls esp_timer
                                     esp_app_format esp_system esp_hw_support http_parser lwip)

# 配网页：prov.html 构建时去缩进、注释再 gzip（tools/gz_page.py，mtime=0，内容不变构建号就不变）后嵌进固件，
# 回复带 Content-Encoding: gzip。恢复固件也嵌它，分区很紧，省下的几百字节有用
idf_build_get_property(python PYTHON)
set(PROV_SRC ${COMPONENT_DIR}/prov.html)
set(PROV_GZ ${CMAKE_CURRENT_BINARY_DIR}/prov.html.gz)
set(GZ_PAGE ${COMPONENT_DIR}/../../tools/gz_page.py)
add_custom_command(OUTPUT ${PROV_GZ}
    COMMAND ${python} ${GZ_PAGE} ${PROV_SRC} ${PROV_GZ}
    DEPENDS ${PROV_SRC} ${GZ_PAGE}
    VERBATIM)
add_custom_target(stick_net_prov_gz DEPENDS ${PROV_GZ})
add_dependencies(${COMPONENT_LIB} stick_net_prov_gz)
target_add_binary_data(${COMPONENT_LIB} ${PROV_GZ} BINARY)
