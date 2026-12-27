/* Host tests for kvlog (S21): mapping, admission, eviction as clean misses,
 * write amplification 1.0, empty-superblock preference, wear leveling, bad
 * blocks, lifetime streams, and table size against the page-mapped FTL. */
#include "../kvlog.h"
#include "../../ftl/ftl.h"
#include <stdio.h>
#include <stdlib.h>

static int fails;
#define CHECK(c, ...) do { if (!(c)) { printf("FAIL: " __VA_ARGS__); printf("\n"); fails++; } } while (0)

static kv_t *mk(uint32_t streams, const uint8_t *bad, uint32_t id_space) {
    static kv_t k; static void *mem;
    kv_geom_t g = { .dies = 8, .blocks_per_die = 128, .units_per_block = 16, .chunk_units = 4,
                    .id_space = id_space, .streams = streams, .reserve_sbs = 1 };
    free(mem);
    mem = malloc(kv_mem_bytes(&g));
    CHECK(kv_init(&k, &g, mem, bad) == 0, "init");
    return &k;
}

static void t_basics(void) {
    kv_t *k = mk(1, NULL, 4096);
    CHECK(kv_get(k, 7) == KV_NONE, "fresh id must miss");
    CHECK(kv_put(k, 7, 1) == 0, "put");
    uint32_t a = kv_get(k, 7);
    CHECK(a != KV_NONE && a % k->g.chunk_units == 0, "hit at a chunk boundary");
    kv_put(k, 7, 1);
    uint32_t b = kv_get(k, 7);
    CHECK(b != KV_NONE && b != a, "rewrite must move the chunk");
    uint32_t total = 0;
    for (uint32_t sb = 0; sb < k->sb_count; sb++) total += k->live[sb];
    CHECK(total == 1, "old copy must stop counting as live (%u live)", total);
    kv_drop(k, 7);
    CHECK(kv_get(k, 7) == KV_NONE && k->st.dropped == 1, "drop must miss");
    CHECK(kv_put(k, 4096, 1) == -1 && kv_put(k, 1, 2) == -1, "bad id or stream must be refused");
    CHECK(kv_check(k) == 0, "invariants (code %d)", kv_check(k));
}

static void t_admission(void) {
    kv_t *k = mk(1, NULL, 4096);
    CHECK(kv_put(k, 9, 0) == 1, "lifetime 0 must be skipped");
    CHECK(kv_get(k, 9) == KV_NONE && k->st.nand_units == 0 && k->st.skipped == 1, "skip writes nothing");
}

static void t_eviction(void) {
    kv_t *k = mk(1, NULL, 1u << 16);
    uint32_t cap = kv_capacity_chunks(k), n = 3 * cap;
    for (uint32_t id = 0; id < n; id++) CHECK(kv_put(k, id, 1) == 0, "put %u", id);
    CHECK(kv_check(k) == 0, "invariants after wrap (code %d)", kv_check(k));
    CHECK(kv_wa(k) == 1.0, "write amplification must be exactly 1.0, got %.3f", kv_wa(k));
    CHECK(k->st.evicted_live > 0, "wrapping the log must evict");
    uint32_t hits_new = 0, hits_old = 0;
    for (uint32_t id = n - cap; id < n; id++) hits_new += kv_get(k, id) != KV_NONE;
    for (uint32_t id = 0; id < cap; id++) hits_old += kv_get(k, id) != KV_NONE;
    CHECK(hits_old == 0, "oldest chunks must be clean misses, %u still hit", hits_old);
    CHECK(hits_new >= cap - 2 * k->slots_per_sb, "newest chunks must hit (%u of %u)", hits_new, cap);
    printf("  eviction: capacity %u chunks, WA %.2f, %llu live chunks evicted, newest hit %u/%u\n",
           cap, kv_wa(k), (unsigned long long)k->st.evicted_live, hits_new, cap);
}

static void t_empty_first(void) {
    kv_t *k = mk(1, NULL, 1u << 16);
    uint32_t cap = kv_capacity_chunks(k), spb = k->slots_per_sb, id = 0;
    while (k->free_sbs > k->g.reserve_sbs) kv_put(k, id++, 1);   /* fill to the reserve */
    /* drop every chunk of the third superblock written: it is closed and newer than the oldest */
    for (uint32_t i = 2 * spb; i < 3 * spb; i++) kv_drop(k, i);
    uint64_t ev = k->st.evicted_live, fe = k->st.free_erases;
    for (uint32_t i = 0; i < spb + 1; i++) kv_put(k, id++, 1);   /* force one eviction */
    CHECK(k->st.free_erases == fe + 1, "empty superblock must be erased first");
    CHECK(k->st.evicted_live == ev, "erasing the empty superblock must lose nothing");
    CHECK(kv_get(k, 0) != KV_NONE, "oldest superblock must survive while an empty one exists");
    CHECK(kv_check(k) == 0, "invariants (code %d)", kv_check(k));
    (void)cap;
}

static void t_wear(void) {
    kv_t *k = mk(1, NULL, 1u << 16);
    for (uint32_t i = 0; i < 20 * kv_capacity_chunks(k); i++) kv_put(k, i % (1u << 16), 1);
    uint32_t lo = ~0u, hi = 0;
    for (uint32_t s = 0; s < k->sb_count; s++) {
        if (k->erase_count[s] < lo) lo = k->erase_count[s];
        if (k->erase_count[s] > hi) hi = k->erase_count[s];
    }
    CHECK(hi - lo <= 1, "FIFO must level wear (min %u, max %u)", lo, hi);
    printf("  wear: erase counts %u..%u over %u superblocks\n", lo, hi, k->sb_count);
}

static void t_bad(void) {
    uint8_t bad[128] = {0};
    bad[3] = bad[40] = bad[99] = 1;
    kv_t *k = mk(1, bad, 1u << 16);
    CHECK(kv_capacity_chunks(k) == (128 - 3 - 1 - 1) * k->slots_per_sb, "capacity must exclude bad blocks");
    for (uint32_t i = 0; i < 4 * kv_capacity_chunks(k); i++) kv_put(k, i % (1u << 16), 1);
    CHECK(k->erase_count[3] == 0 && k->erase_count[40] == 0 && k->erase_count[99] == 0, "bad blocks must not be used");
    CHECK(kv_check(k) == 0, "invariants (code %d)", kv_check(k));
}

/* Long-lived chunks rewritten slowly, short-lived ones dropped soon after:
 * separate streams keep them in different superblocks, so nothing live is evicted. */
static uint64_t mixed(uint32_t streams) {
    kv_t *k = mk(streams, NULL, 1u << 16);
    uint32_t cap = kv_capacity_chunks(k);
    uint32_t nlong = cap * 6 / 10, window = cap / 10, sid = 0, lid = 0;
    uint32_t base_short = 1u << 15, short_ids = 1u << 14;
    for (uint32_t i = 0; i < nlong; i++) kv_put(k, i, 1);
    uint64_t ev0 = k->st.evicted_live;
    for (uint32_t step = 0; step < 30 * cap; step++) {
        if (step % 4 == 3) { kv_put(k, lid, 1); lid = (lid + 1) % nlong; }
        else {
            kv_put(k, base_short + sid % short_ids, streams > 1 ? 2 : 1);
            if (sid >= window) kv_drop(k, base_short + (sid - window) % short_ids);
            sid++;
        }
    }
    CHECK(kv_check(k) == 0, "invariants in mixed run (code %d)", kv_check(k));
    CHECK(kv_wa(k) == 1.0, "mixed run WA must be 1.0");
    printf("  mixed lifetimes, %u stream(s): %llu live chunks evicted, %llu free erases of %llu\n", streams,
           (unsigned long long)(k->st.evicted_live - ev0), (unsigned long long)k->st.free_erases,
           (unsigned long long)k->st.erases);
    return k->st.evicted_live - ev0;
}

static void t_streams(void) {
    uint64_t one = mixed(1), two = mixed(2);
    CHECK(two == 0, "two streams must evict nothing live here (%llu)", (unsigned long long)two);
    CHECK(one > 0, "one stream should evict long-lived chunks here");
}

static void t_table_size(void) {
    kv_geom_t kg = { .dies = 8, .blocks_per_die = 2048, .units_per_block = 64, .chunk_units = 64,
                     .id_space = 0, .streams = 2, .reserve_sbs = 2 };
    kg.id_space = kg.blocks_per_die * (kg.dies * kg.units_per_block / kg.chunk_units);
    ftl_geom_t fg = { .dies = 8, .blocks_per_die = 2048, .units_per_block = 64, .op_permille = 90,
                      .gc_free_low = 3, .streams = 1, .gc_cost_benefit = 0, .hot_window = 0 };
    size_t kb = kv_mem_bytes(&kg), fb = ftl_mem_bytes(&fg);
    CHECK(kb * 16 < fb, "chunk table must be far smaller (%zu vs %zu bytes)", kb, fb);
    printf("  table: page-mapped FTL %zu KiB, kvlog %zu KiB (%.0fx smaller)\n", fb / 1024, kb / 1024, (double)fb / kb);
}

int main(void) {
    setvbuf(stdout, NULL, _IONBF, 0);
    t_basics(); t_admission(); t_eviction(); t_empty_first(); t_wear(); t_bad(); t_streams(); t_table_size();
    if (fails) { printf("kvlog: %d check(s) FAILED\n", fails); return 1; }
    printf("kvlog: all tests passed\n");
    return 0;
}
