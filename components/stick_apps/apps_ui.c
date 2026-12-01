// GET /v1/ui：导出 LVGL 对象树（docs/interfaces.md 第 9 节）
#include <stdio.h>
#include <string.h>
#include "lvgl.h"
#include "lvgl_private.h"   // lv_obj_class_t.name
#include "stick_display.h"
#include "stick_net.h"
#include "stick_ui.h"
#include "apps_priv.h"

#define UI_DEPTH_MAX  12     // 超过的子树不展开
#define UI_NODES_MAX  400    // 节点总数上限，防止一次回复吃掉太多内存
#define UI_TEXT_MAX   200    // 每个标签最多带多少字节文字

typedef struct {
    int nodes;
    bool truncated;
} walk_t;

// 类型名取自 LVGL 类名去掉 lv_ 前缀：obj label bar arc line qrcode image button slider spinner ...
static const char *type_of(const lv_obj_t *obj)
{
    const lv_obj_class_t *c = lv_obj_get_class(obj);
    while (c && !c->name) c = c->base_class;
    const char *n = c ? c->name : "obj";
    if (!strncmp(n, "lv_", 3)) n += 3;
    return n;
}

// 截到 max 字节以内，不切断 UTF-8 字符
static void add_text(cJSON *o, const char *s)
{
    size_t n = strlen(s);
    if (n <= UI_TEXT_MAX) {
        cJSON_AddStringToObject(o, "text", s);
        return;
    }
    char buf[UI_TEXT_MAX + 1];
    n = UI_TEXT_MAX;
    while (n > 0 && ((unsigned char)s[n] & 0xC0) == 0x80) n--;
    memcpy(buf, s, n);
    buf[n] = 0;
    cJSON_AddStringToObject(o, "text", buf);
    cJSON_AddBoolToObject(o, "text_truncated", true);
}

static cJSON *node_json(lv_obj_t *obj, int depth, walk_t *w)
{
    w->nodes++;
    cJSON *o = cJSON_CreateObject();
    const char *type = type_of(obj);
    cJSON_AddStringToObject(o, "type", type);
    lv_area_t a;
    lv_obj_get_coords(obj, &a);
    cJSON_AddNumberToObject(o, "x", a.x1);
    cJSON_AddNumberToObject(o, "y", a.y1);
    cJSON_AddNumberToObject(o, "w", lv_area_get_width(&a));
    cJSON_AddNumberToObject(o, "h", lv_area_get_height(&a));
#if LV_USE_LABEL
    if (!strcmp(type, "label")) add_text(o, lv_label_get_text(obj));
#endif
#if LV_USE_BAR
    if (!strcmp(type, "bar") || !strcmp(type, "slider")) cJSON_AddNumberToObject(o, "value", lv_bar_get_value(obj));
#endif
#if LV_USE_ARC
    if (!strcmp(type, "arc")) cJSON_AddNumberToObject(o, "value", lv_arc_get_value(obj));
#endif
    cJSON_AddBoolToObject(o, "hidden", lv_obj_is_hidden(obj));
    const uint32_t n = lv_obj_get_child_count(obj);
    if (n == 0) return o;
    if (depth + 1 >= UI_DEPTH_MAX) {
        cJSON_AddNumberToObject(o, "children_omitted", n);
        w->truncated = true;
        return o;
    }
    cJSON *arr = cJSON_AddArrayToObject(o, "children");
    for (uint32_t i = 0; i < n; i++) {
        if (w->nodes >= UI_NODES_MAX) {
            cJSON_AddNumberToObject(o, "children_omitted", n - i);
            w->truncated = true;
            break;
        }
        cJSON_AddItemToArray(arr, node_json(lv_obj_get_child(obj, (int32_t)i), depth + 1, w));
    }
    return o;
}

static void add_children(cJSON *tree, lv_obj_t *root, walk_t *w)
{
    if (!root) return;
    lv_obj_update_layout(root);
    const uint32_t n = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < n && w->nodes < UI_NODES_MAX; i++) {
        cJSON_AddItemToArray(tree, node_json(lv_obj_get_child(root, (int32_t)i), 0, w));
    }
    if (w->nodes >= UI_NODES_MAX) w->truncated = true;
}

static void add_layer(cJSON *tree, lv_obj_t *root, const char *name, walk_t *w)
{
    if (!root) return;
    lv_obj_update_layout(root);
    cJSON *o = node_json(root, 0, w);
    cJSON_AddStringToObject(o, "layer", name);
    cJSON_AddItemToArray(tree, o);
}

static esp_err_t h_ui(httpd_req_t *req)
{
    char layer[8] = "app";
    if (!apps_query(req, "layer", layer, sizeof(layer))) strcpy(layer, "app");
    const bool app = !strcmp(layer, "app"), top = !strcmp(layer, "top"), all = !strcmp(layer, "all");
    if (!app && !top && !all) return net_reply_error(req, 400, "bad_layer", "layer 只能是 app / top / all");
    if (!display_lock(1000)) return net_reply_error(req, 503, "busy", "界面忙");
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    cJSON *tree = cJSON_AddArrayToObject(o, "tree");
    walk_t w = {0};
    if (app) add_children(tree, ui_app_root(), &w);
    else if (top) add_children(tree, lv_layer_top(), &w);
    else {
        // all：三层各一个根节点，带 layer 字段
        add_layer(tree, ui_app_root(), "app", &w);
        add_layer(tree, lv_layer_top(), "top", &w);
        add_layer(tree, lv_layer_sys(), "sys", &w);
    }
    display_unlock();
    cJSON_AddNumberToObject(o, "nodes", w.nodes);
    if (w.truncated) cJSON_AddBoolToObject(o, "truncated", true);
    return net_reply_cjson(req, 200, o);
}

void apps_ui_routes(void)
{
    net_route(HTTP_GET, "/v1/ui", NET_AUTH_HMAC, h_ui);
}
