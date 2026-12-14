/* Host test for slice_gc: a C model of slice_top's allocator (per-die free-block
 * queue, open block filled page by page, host writes rotating over dies in the
 * mask) driven by random overwrites, with the firmware's actions applied as the
 * hardware would. Checks the firmware's counts against the model's own map after
 * every step, that data never needs a page that isn't there, and reports WA. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../slice_gc.h"

#define MAXP (GC_MAX_BLKS * GC_MAX_PPB)
typedef struct {
    int dies, blocks, ppb;
    int q[GC_MAX_DIES][GC_MAX_BLKS], qr[GC_MAX_DIES], qn[GC_MAX_DIES];
    int open[GC_MAX_DIES], pg[GC_MAX_DIES];
    int32_t l2p[GC_MAX_LBAS];                    /* die * MAXP + row, -1 unmapped */
    uint32_t mask, wdie;
    uint64_t progs;
} hw_t;

static uint64_t rs = 88172645463325252ull;
static uint32_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return (uint32_t)rs; }

static int has_space(hw_t *h, int d) { return h->open[d] >= 0 || h->qn[d] > 0; }

static int alloc(hw_t *h, int d) {               /* next free row on die d */
    if (h->open[d] < 0) {
        h->open[d] = h->q[d][h->qr[d]]; h->qr[d] = (h->qr[d] + 1) % h->blocks; h->qn[d]--; h->pg[d] = 0;
    }
    int row = h->open[d] * h->ppb + h->pg[d]++;
    if (h->pg[d] == h->ppb) h->open[d] = -1;
    return row;
}

static void map(hw_t *h, gc_t *g, uint32_t lba, int d, int row) {
    int32_t old = h->l2p[lba];
    h->l2p[lba] = d * MAXP + row;
    h->progs++;
    gc_on_map(g, lba, d, row, old >= 0, old >= 0 ? old / MAXP : 0, old >= 0 ? old % MAXP : 0);
}

static int run_fw(hw_t *h, gc_t *g) {            /* apply actions until the firmware has none */
    for (int guard = 0; guard < 100000; guard++) {
        gc_act_t a = gc_next(g);
        switch (a.kind) {
        case GC_NONE: return 0;
        case GC_FREE: h->q[a.die][(h->qr[a.die] + h->qn[a.die]) % h->blocks] = a.blk; h->qn[a.die]++; break;
        case GC_MASK: h->mask = a.mask; break;
        case GC_WAIT_IDLE: break;                 /* this model is never busy between steps */
        case GC_COPY: {
            int32_t want = a.die * MAXP + a.row;
            int stale = h->l2p[a.lba] != want;
            if (!has_space(h, a.die)) { gc_on_cpl(g, GC_OP_COPY, 1, 0); break; }
            int row = alloc(h, a.die);
            if (stale) { h->progs++; gc_on_cpl(g, GC_OP_COPY, 0, 1); }
            else { map(h, g, a.lba, a.die, row); gc_on_cpl(g, GC_OP_COPY, 0, 0); }
            break;
        }
        case GC_ERASE:
            for (uint32_t l = 0; l < GC_MAX_LBAS; l++)
                if (h->l2p[l] >= 0 && h->l2p[l] / MAXP == a.die && (h->l2p[l] % MAXP) / h->ppb == a.blk) {
                    fprintf(stderr, "erasing die %d block %d that still holds LBA %u\n", a.die, a.blk, l);
                    return 1;
                }
            gc_on_cpl(g, GC_OP_ERASE, 0, 0);
            break;
        }
        if (gc_check(g)) { fprintf(stderr, "gc_check failed (%d)\n", gc_check(g)); return 1; }
    }
    fprintf(stderr, "firmware never went idle\n");
    return 1;
}

static int host_write(hw_t *h, gc_t *g, uint32_t lba) {
    for (int tries = 0; tries < 4; tries++) {
        for (int k = 0; k < h->dies; k++) {
            int d = (h->wdie + k) % h->dies;
            if ((h->mask >> d & 1) && has_space(h, d)) {
                map(h, g, lba, d, alloc(h, d));
                h->wdie = (d + 1) % h->dies;
                return run_fw(h, g);
            }
        }
        if (run_fw(h, g)) return 1;              /* let GC free something, then retry */
    }
    fprintf(stderr, "host write of LBA %u found no space\n", lba);
    return 1;
}

static double scenario(int dies, int blocks, int ppb, int lbas, int writes, int verbose) {
    static hw_t h; static gc_t g;
    memset(&h, 0, sizeof h);
    h.dies = dies; h.blocks = blocks; h.ppb = ppb;
    for (int d = 0; d < dies; d++) h.open[d] = -1;
    for (int l = 0; l < GC_MAX_LBAS; l++) h.l2p[l] = -1;
    if (gc_init(&g, dies, blocks, ppb, 1)) { fprintf(stderr, "gc_init failed\n"); exit(1); }
    if (run_fw(&h, &g)) exit(1);
    for (int l = 0; l < lbas; l++) if (host_write(&h, &g, (uint32_t)l)) exit(1);
    uint64_t p0 = h.progs;
    for (int i = 0; i < writes; i++) if (host_write(&h, &g, rnd() % (uint32_t)lbas)) exit(1);
    for (int l = 0; l < lbas; l++) if (h.l2p[l] < 0) { fprintf(stderr, "LBA %d lost\n", l); exit(1); }
    double wa = (double)(h.progs - p0) / writes;
    if (verbose)
        printf("  %d dies x %d blocks x %d pages, %d LBAs (%.0f%% spare): WA %.2f, %llu GC runs, %llu copies, %llu erases\n",
               dies, blocks, ppb, lbas, 100.0 * (dies * blocks * ppb - lbas) / lbas, wa,
               (unsigned long long)g.s.gc_runs, (unsigned long long)g.s.copies, (unsigned long long)g.s.erases);
    return wa;
}

int main(void) {
    printf("slice_gc host test\n");
    double tiny = scenario(2, 8, 4, 32, 20000, 1);          /* the RTL test's geometry */
    if (tiny < 2.0 || tiny > 2.5) { fprintf(stderr, "tiny WA %.2f outside the Python model's 2.0-2.5\n", tiny); return 1; }
    /* 8 dies x 64 blocks x 16 pages = 8192 pages, at the OP points fw/ftl reports */
    scenario(8, 64, 16, 5120, 400000, 1);                  /* 60% spare */
    scenario(8, 64, 16, 5650, 400000, 1);                  /* 45% spare */
    scenario(8, 64, 16, 6820, 400000, 1);                  /* 20% spare */
    printf("ALL PASS\n");
    return 0;
}
