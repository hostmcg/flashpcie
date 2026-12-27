/* kvlog.h - KV-native flash layout (S21), one instance per flash back end.
 *
 * A cache, not a disk. The host (the Moonlight NIXL back end) gives each KV
 * chunk a dense chunk id and keeps the prefix-hash -> id index itself, so the
 * card's table is 4 bytes per chunk id plus 4 bytes per physical chunk slot.
 *
 *  - Mapping unit = one chunk (chunk_units x 16 KiB, e.g. 64 = 1 MiB), not a
 *    16 KiB page: the table shrinks by chunk_units.
 *  - Writes append to an open superblock per lifetime stream.
 *  - When free superblocks run out, the victim is a closed superblock with no
 *    live chunks if there is one, else the oldest closed superblock. Its live
 *    chunks are dropped (they become clean misses); nothing is ever copied.
 *    Flash writes therefore equal host writes: write amplification is 1.0.
 *  - FIFO reuse of superblocks levels wear by itself.
 *  - Lifetime 0 means "single use": the write is skipped (admission control).
 *
 * Pure C99, no heap after init: runs on the HPS / SoC cores and on the host.
 */
#ifndef KVLOG_H
#define KVLOG_H
#include <stdint.h>
#include <stddef.h>

#define KV_NONE      0xFFFFFFFFu
#define KV_MAX_STREAMS 4

typedef struct {
    uint32_t dies;            /* dies behind this back end                     */
    uint32_t blocks_per_die;  /* erase blocks per die = superblocks            */
    uint32_t units_per_block; /* 16 KiB units per erase block                  */
    uint32_t chunk_units;     /* 16 KiB units per chunk (mapping unit)         */
    uint32_t id_space;        /* chunk ids the host may use (0..id_space-1)    */
    uint32_t streams;         /* lifetime streams, 1..KV_MAX_STREAMS           */
    uint32_t reserve_sbs;     /* erased superblocks kept ahead of the heads    */
} kv_geom_t;

typedef struct {
    uint64_t host_chunks;     /* chunks written by the host (admitted)         */
    uint64_t skipped;         /* chunks refused by admission (lifetime 0)      */
    uint64_t nand_units;      /* 16 KiB units programmed                       */
    uint64_t erases;          /* superblock erases                             */
    uint64_t evicted_live;    /* live chunks dropped by eviction (lost hits)   */
    uint64_t free_erases;     /* erases of superblocks with no live chunk      */
    uint64_t dropped;         /* chunks dropped by the host                    */
} kv_stats_t;

typedef struct {
    kv_geom_t g;
    uint32_t  sb_count, slots_per_sb, slots;
    uint32_t *l2p;            /* chunk id -> slot                              */
    uint32_t *p2l;            /* slot -> chunk id                              */
    uint32_t *live;           /* live chunks per superblock                    */
    uint32_t *erase_count;    /* per superblock                                */
    uint32_t *seq;            /* close order of each superblock (age)          */
    uint8_t  *state;          /* FREE / OPEN / CLOSED / BAD                    */
    uint32_t  open_sb[KV_MAX_STREAMS], wp[KV_MAX_STREAMS];
    uint32_t  free_sbs, clock;
    kv_stats_t st;
} kv_t;

enum { KV_FREE = 0, KV_OPEN = 1, KV_CLOSED = 2, KV_BAD = 3 };

size_t   kv_mem_bytes(const kv_geom_t *g);
/* mem must be kv_mem_bytes() long; bad[] marks retired superblocks (may be NULL). */
int      kv_init(kv_t *k, const kv_geom_t *g, void *mem, const uint8_t *bad);
/* Store chunk `id` in lifetime stream `life` (1..streams); life 0 = skip.
 * Returns 0 on write, 1 if skipped, -1 on error. */
int      kv_put(kv_t *k, uint32_t id, uint32_t life);
uint32_t kv_get(const kv_t *k, uint32_t id);   /* first 16 KiB unit, or KV_NONE (miss) */
void     kv_drop(kv_t *k, uint32_t id);
int      kv_check(const kv_t *k);              /* 0 if all invariants hold      */
double   kv_wa(const kv_t *k);                 /* flash units / host units      */
/* Exported capacity in chunks while keeping reserve_sbs erased (bad excluded). */
uint32_t kv_capacity_chunks(const kv_t *k);

#endif
