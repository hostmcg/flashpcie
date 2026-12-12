/* Host unit tests for the FTL core: invariants and write amplification under
 * the workloads that matter for the endurance budget (S4: 1 DWPD for 5 years
 * needs WA <= ~1.8 at 3,000 P/E). Scaled geometry; ratios carry over. */
#include "../ftl.h"
#include <stdio.h>
#include <stdlib.h>

static int fails;
#define CHECK(c, ...) do { if (!(c)) { printf("FAIL: " __VA_ARGS__); printf("\n"); fails++; } } while (0)

static uint64_t rs = 88172645463325252ull;
static uint32_t rnd(uint32_t n) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return (uint32_t)(rs % n); }

static uint32_t g_streams = 1, g_cb = 0;

static ftl_t *mk(uint32_t op_permille, const uint8_t *bad) {
    static ftl_t f; static void *mem;
    ftl_geom_t g = { .dies = 8, .blocks_per_die = 2048, .units_per_block = 8,
                     .op_permille = op_permille, .gc_free_low = 3,
                     .streams = g_streams, .gc_cost_benefit = g_cb, .hot_window = 0 };
    g.hot_window = (uint32_t)((uint64_t)g.dies * g.blocks_per_die * g.units_per_block / 4);
    free(mem);
    mem = malloc(ftl_mem_bytes(&g));
    CHECK(ftl_init(&f, &g, mem, bad) == 0, "init");
    return &f;
}

static void fill(ftl_t *f) { for (uint32_t l = 0; l < f->logical_units; l++) ftl_write(f, l); }

static double run(const char *name, uint32_t op, int kind) {
    ftl_t *f = mk(op, NULL);
    fill(f);
    f->st.host_units = f->st.nand_units = 0;          /* measure steady state only */
    uint32_t L = f->logical_units, chunk = 2 * f->units_per_sb, head = 0;
    for (uint64_t i = 0; i < 6ull * L; i++) {
        uint32_t l;
        if (kind == 0) l = (uint32_t)(i % L);                     /* sequential overwrite */
        else if (kind == 1) l = rnd(L);                            /* uniform random       */
        else if (kind == 2) l = rnd(10) < 8 ? rnd(L / 5) : L / 5 + rnd(L - L / 5); /* 80/20 */
        else {                                                     /* KV-cache log: write  */
            l = head++ % L;                                        /* chunks, trim oldest  */
            if (l % chunk == 0) for (uint32_t t = 0; t < chunk; t++) ftl_trim(f, (l + L / 2 + t) % L);
        }
        if (ftl_write(f, l)) { CHECK(0, "%s: write failed", name); break; }
    }
    CHECK(ftl_check(f) == 0, "%s: invariants broken (code %d)", name, ftl_check(f));
    double wa = ftl_wa(f);
    printf("  %-34s streams %u %-6s OP %4.1f%%  WA %.2f\n", name, g_streams,
           g_cb ? "c-b" : "greedy", op / 10.0, wa);
    return wa;
}

int main(void) {
    setvbuf(stdout, NULL, _IONBF, 0);
    /* 1. basic mapping */
    ftl_t *f = mk(100, NULL);
    CHECK(ftl_read(f, 5) == FTL_UNMAPPED, "fresh unit should be unmapped");
    ftl_write(f, 5); uint32_t a = ftl_read(f, 5);
    ftl_write(f, 5); uint32_t b = ftl_read(f, 5);
    CHECK(a != b && b != FTL_UNMAPPED, "overwrite must move the unit");
    ftl_trim(f, 5);
    CHECK(ftl_read(f, 5) == FTL_UNMAPPED, "trim must unmap");
    CHECK(ftl_write(f, f->logical_units) == -1, "out-of-range write must fail");
    CHECK(ftl_check(f) == 0, "invariants after basic ops");

    /* 2. bad superblocks are never used and shrink capacity */
    uint8_t bad[2048] = {0}; bad[3] = bad[100] = 1;
    f = mk(100, bad);
    uint32_t cap = f->logical_units;
    fill(f);
    for (int i = 0; i < 200000; i++) ftl_write(f, rnd(f->logical_units));
    CHECK(f->valid[3] == 0 && f->valid[100] == 0 && f->state[3] == SB_BAD, "data on bad superblock");
    CHECK(ftl_check(f) == 0, "invariants with bad blocks");
    CHECK(cap < mk(100, NULL)->logical_units, "bad blocks should reduce capacity");

    /* 3. write amplification by workload at the prototype's ~10% OP */
    printf("Write amplification (greedy GC, 16 KiB units, steady state):\n");
    double seq = run("sequential overwrite", 100, 0);
    double kv  = run("KV-cache log (write + trim oldest)", 100, 3);
    double hot = run("80/20 hot/cold random", 100, 2);
    double uni = run("uniform random", 100, 1);
    double u28 = run("uniform random", 280, 1);
    CHECK(seq < 1.05, "sequential WA %.2f should be ~1", seq);
    CHECK(kv < 1.2, "KV-cache WA %.2f should stay near 1", kv);
    CHECK(uni > 2.0 && hot > 2.0, "random workloads should show real GC cost");
    CHECK(u28 < uni, "more OP should lower WA");

    /* 3b. stream separation and cost-benefit GC */
    printf("With temperature separation:\n");
    g_streams = 2;              double hot2 = run("80/20 hot/cold random", 100, 2);
    g_streams = 3;              double hot3 = run("80/20 hot/cold random", 100, 2);
    g_cb = 1;                   double hot3c = run("80/20 hot/cold random", 100, 2);
                                double uni3c = run("uniform random", 100, 1);
                                double kv3c = run("KV-cache log (write + trim oldest)", 100, 3);
    g_streams = 1; g_cb = 0;
    CHECK(hot3c < 0.95 * hot, "streams + cost-benefit should beat greedy on 80/20 (%.2f vs %.2f)", hot3c, hot);
    CHECK(hot2 <= hot * 1.05 && hot3 <= hot * 1.05, "stream separation should not hurt 80/20");
    CHECK(kv3c < 1.2, "KV-cache WA must stay near 1 with streams (%.2f)", kv3c);
    (void)hot3c; (void)uni3c;

    /* 4. wear spread across superblocks */
    f = mk(100, NULL);
    fill(f);
    for (uint64_t i = 0; i < 4ull * f->logical_units; i++) ftl_write(f, rnd(f->logical_units));
    uint32_t mn = ~0u, mx = 0;
    for (uint32_t s = 0; s < f->sb_count; s++) {
        if (f->erase_count[s] < mn) mn = f->erase_count[s];
        if (f->erase_count[s] > mx) mx = f->erase_count[s];
    }
    printf("Erase count spread under uniform random: min %u, max %u\n", mn, mx);
    CHECK(mx <= 3 * (mn + 1), "erase counts too uneven (%u..%u)", mn, mx);

    /* 5. DRAM for the mapping tables at full prototype scale (S5 check) */
    /* 96 dies x 1 Tb (137.4 GB) = ~13.2 TB raw per FPGA = ~806M 16 KiB units */
    ftl_geom_t g = { .dies = 96, .blocks_per_die = 14560, .units_per_block = 576,
                     .op_permille = 100, .gc_free_low = 2 };
    double l2p = (double)(96ull * 14560 * 576) * 1000 / 1100 * 4 / 1073741824.0;
    printf("DRAM per FPGA at ~13.2 TB raw: L2P %.2f GiB; with reverse map %.2f GiB "
           "(reverse map can live in NAND page metadata instead)\n",
           l2p, ftl_mem_bytes(&g) / 1073741824.0);

    printf(fails ? "%d FAILED\n" : "ALL PASS\n", fails);
    return fails != 0;
}
