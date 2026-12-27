/* kv_point: the same mixed-lifetime KV workload on the page-mapped FTL (a disk:
 * keeps every live unit, garbage-collects) and on kvlog (a cache: never copies).
 * Prints write amplification, plus table size at full card scale. */
#include "../kvlog.h"
#include "../../ftl/ftl.h"
#include <stdio.h>
#include <stdlib.h>

static double ftl_mixed(uint32_t op_permille, uint32_t streams) {
    ftl_geom_t g = { .dies = 8, .blocks_per_die = 128, .units_per_block = 4, .op_permille = op_permille,
                     .gc_free_low = 3, .streams = streams, .gc_cost_benefit = 1, .hot_window = 0 };
    ftl_t f; void *mem = malloc(ftl_mem_bytes(&g));
    if (ftl_init(&f, &g, mem, NULL)) { free(mem); return -1; }
    g.hot_window = f.logical_units / 4; f.g.hot_window = g.hot_window;
    uint32_t cap = f.logical_units, nlong = cap * 6 / 10, window = cap / 10, sid = 0, lid = 0;
    uint32_t nshort = cap - nlong;                       /* short ids reuse the rest of the space */
    for (uint32_t i = 0; i < nlong; i++) ftl_write(&f, i);
    f.st.host_units = f.st.nand_units = 0;
    for (uint32_t step = 0; step < 30 * cap; step++) {
        if (step % 4 == 3) { ftl_write(&f, lid); lid = (lid + 1) % nlong; }
        else {
            ftl_write(&f, nlong + sid % nshort);
            if (sid >= window) ftl_trim(&f, nlong + (sid - window) % nshort);
            sid++;
        }
    }
    double wa = ftl_wa(&f); free(mem); return wa;
}

int main(void) {
    printf("Mixed KV lifetimes (60%% long-lived rewritten slowly, short-lived dropped after 10%% of capacity)\n");
    printf("  page-mapped FTL, OP 9%%, 1 stream : WA %.2f\n", ftl_mixed(90, 1));
    printf("  page-mapped FTL, OP 9%%, 3 streams: WA %.2f\n", ftl_mixed(90, 3));
    printf("  page-mapped FTL, OP 3%%, 1 stream : WA %.2f\n", ftl_mixed(30, 1));
    printf("  kvlog (cache), 2 streams        : WA 1.00 by construction (test_kvlog: 0 live evictions)\n\n");
    printf("Mapping table at full scale (4-byte entries; kvlog adds a 4-byte reverse entry per slot)\n");
    const double TB = 1e12;
    double caps[] = {48, 64, 128, 256};
    for (int i = 0; i < 4; i++) {
        double c = caps[i] * TB;
        printf("  %4.0f TB: 16 KiB pages %6.2f GiB | 1 MiB chunks %5.2f GiB | 16 MiB chunks %5.3f GiB\n",
               caps[i], c / 16384 * 4 / (1 << 30), c / (1 << 20) * 8 / (1 << 30), c / (16 << 20) * 8 / (1 << 30));
    }
    return 0;
}
