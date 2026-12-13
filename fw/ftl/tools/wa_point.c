/* wa_point: write amplification of fw/ftl for one geometry and OP under uniform
 * random 1-unit overwrites (after a sequential fill), greedy GC, one stream.
 *   wa_point dies blocks_per_die units_per_block op_permille turns [seed]
 * turns = random writes as a multiple of the logical capacity.
 * Prints: logical_units physical_units wa_random_phase */
#include <stdio.h>
#include <stdlib.h>
#include "../ftl.h"

static uint64_t rng = 88172645463325252ull;
static uint32_t xr(void) { rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17; return (uint32_t)rng; }

int main(int argc, char **argv) {
    if (argc < 6) { fprintf(stderr, "usage: wa_point dies blocks upb op_permille turns [seed]\n"); return 2; }
    ftl_geom_t g = {0};
    g.dies = atoi(argv[1]); g.blocks_per_die = atoi(argv[2]); g.units_per_block = atoi(argv[3]);
    g.op_permille = atoi(argv[4]); g.gc_free_low = 2; g.streams = 1; g.gc_cost_benefit = 0; g.hot_window = 0;
    double turns = atof(argv[5]);
    if (argc > 6) rng ^= (uint64_t)atoll(argv[6]) * 0x9E3779B97F4A7C15ull;
    ftl_t f;
    void *mem = calloc(1, ftl_mem_bytes(&g));
    if (!mem || ftl_init(&f, &g, mem, NULL)) { fprintf(stderr, "ftl_init failed\n"); return 1; }
    for (uint32_t l = 0; l < f.logical_units; l++) ftl_write(&f, l);
    uint64_t h0 = f.st.host_units, n0 = f.st.nand_units;
    uint64_t n = (uint64_t)(turns * f.logical_units);
    for (uint64_t i = 0; i < n; i++) ftl_write(&f, xr() % f.logical_units);
    if (ftl_check(&f)) { fprintf(stderr, "invariant failed\n"); return 1; }
    printf("%u %u %.3f\n", f.logical_units, f.sb_count * f.units_per_sb,
           (double)(f.st.nand_units - n0) / (double)(f.st.host_units - h0));
    return 0;
}
