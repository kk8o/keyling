// LVGL 的内存分配（CONFIG_LV_USE_CUSTOM_MALLOC）：优先 PSRAM，没有再用内部内存。
// 原来用 C 库 malloc，16 KB 以下的分配都落在内部内存（只剩约 30 KB），对象、字形缓存一多就紧。
// 刷屏用的 DMA 缓冲由 esp_lvgl_port 自己从 DMA 内存分配，不走这里。
#include "lvgl.h"
#include "esp_heap_caps.h"

#define CAPS_PSRAM (MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)

void lv_mem_init(void) {}
void lv_mem_deinit(void) {}

lv_mem_pool_t lv_mem_add_pool(void *mem, size_t bytes)
{
    LV_UNUSED(mem);
    LV_UNUSED(bytes);
    return NULL;
}

void lv_mem_remove_pool(lv_mem_pool_t pool) { LV_UNUSED(pool); }

void *lv_malloc_core(size_t size)
{
    void *p = heap_caps_malloc(size, CAPS_PSRAM);
    return p ? p : heap_caps_malloc(size, MALLOC_CAP_8BIT);
}

void *lv_realloc_core(void *p, size_t new_size)
{
    void *q = heap_caps_realloc(p, new_size, CAPS_PSRAM);
    return q ? q : heap_caps_realloc(p, new_size, MALLOC_CAP_8BIT);
}

void lv_free_core(void *p) { heap_caps_free(p); }

void lv_mem_monitor_core(lv_mem_monitor_t *mon)
{
    multi_heap_info_t info;
    heap_caps_get_info(&info, CAPS_PSRAM);
    mon->total_size = info.total_free_bytes + info.total_allocated_bytes;
    mon->free_size = info.total_free_bytes;
    mon->free_biggest_size = info.largest_free_block;
    mon->free_cnt = info.free_blocks;
    mon->used_cnt = info.allocated_blocks;
    mon->max_used = mon->total_size - info.minimum_free_bytes;
    mon->used_pct = mon->total_size ? (uint8_t)(100 - (uint64_t)info.total_free_bytes * 100 / mon->total_size) : 0;
    mon->frag_pct = info.total_free_bytes ? (uint8_t)(100 - (uint64_t)info.largest_free_block * 100 / info.total_free_bytes) : 0;
}

lv_result_t lv_mem_test_core(void) { return LV_RESULT_OK; }
