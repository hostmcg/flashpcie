/* slice_gc.c - see slice_gc.h */
#include <string.h>
#include "slice_gc.h"

enum { B_UNUSED, B_QUEUED, B_OPEN, B_CLOSED, B_RESERVE };
enum { S_INIT, S_INIT_MASK, S_IDLE, S_MASKED, S_PICK, S_COPY, S_ERASED, S_UNMASK };

static gc_act_t act(int kind, int die, int blk, int row, uint32_t lba, uint32_t mask) {
    gc_act_t a = { kind, die, blk, row, lba, mask };
    return a;
}

size_t gc_sizeof(void) { return sizeof(gc_t); }

int gc_init(gc_t *g, int dies, int blocks, int ppb, int gc_low) {
    if (dies < 1 || dies > GC_MAX_DIES || blocks < 3 || blocks > GC_MAX_BLKS ||
        ppb < 1 || ppb > GC_MAX_PPB || gc_low < 0 || gc_low > blocks - 3) return -1;
    memset(g, 0, sizeof(*g));
    g->dies = dies; g->blocks = blocks; g->ppb = ppb; g->low = gc_low;
    g->full_mask = (dies == 32) ? 0xFFFFFFFFu : ((1u << dies) - 1u);
    for (int d = 0; d < dies; d++) { g->open_blk[d] = -1; g->reserve[d] = blocks - 1; g->state[d][blocks - 1] = B_RESERVE; }
    g->st = S_INIT;
    return 0;
}

int gc_queued(const gc_t *g, int d) { return g->q_n[d]; }
int gc_busy(const gc_t *g) { return g->st != S_IDLE || g->pending; }

static void q_push(gc_t *g, int d, int b) {
    g->q[d][(g->q_rd[d] + g->q_n[d]) % g->blocks] = (int16_t)b;
    g->q_n[d]++;
    g->state[d][b] = B_QUEUED;
}

/* one more page programmed on die d: the hardware opens queued blocks in order */
static void programmed(gc_t *g, int d) {
    if (g->prog[d] % (uint32_t)g->ppb == 0) {
        if (g->open_blk[d] >= 0) g->state[d][g->open_blk[d]] = B_CLOSED;
        if (g->q_n[d] == 0) { g->s.errors++; g->open_blk[d] = -1; }
        else {
            int b = g->q[d][g->q_rd[d]];
            g->q_rd[d] = (g->q_rd[d] + 1) % g->blocks; g->q_n[d]--;
            g->open_blk[d] = b; g->state[d][b] = B_OPEN;
        }
    }
    g->prog[d]++;
}

void gc_on_map(gc_t *g, uint32_t lba, int die, int row, int old_valid, int old_die, int old_row) {
    if (old_valid) {
        g->valid[old_die][old_row / g->ppb]--;
        g->p2l[old_die][old_row] = 0;
        g->stuck[old_die] = 0;                 /* a page went stale: GC may make progress again */
    }
    programmed(g, die);
    g->valid[die][row / g->ppb]++;
    g->p2l[die][row] = (uint16_t)(lba + 1);
}

void gc_on_cpl(gc_t *g, int op, int fail, int stale) {
    g->pending = 0;
    if (fail) g->s.fails++;
    if (op == GC_OP_COPY) {
        g->s.copies++;
        if (stale) { g->s.stale_copies++; programmed(g, g->die); }   /* page used, nothing mapped */
    } else {
        g->s.erases++;
    }
}

gc_act_t gc_next(gc_t *g) {
    if (g->pending) return act(GC_NONE, 0, 0, 0, 0, 0);
    for (;;) {
        switch (g->st) {
        case S_INIT:                                      /* hand every die all but its reserve */
            if (g->init_d < g->dies) {
                int d = g->init_d, b = g->init_b;
                if (++g->init_b >= g->blocks - 1) { g->init_b = 0; g->init_d++; }
                q_push(g, d, b);
                return act(GC_FREE, d, b, 0, 0, 0);
            }
            g->st = S_INIT_MASK;
            continue;
        case S_INIT_MASK:
            g->st = S_IDLE;
            return act(GC_MASK, 0, 0, 0, 0, g->full_mask);
        case S_IDLE:
            for (int d = 0; d < g->dies; d++) {
                if (g->q_n[d] <= g->low && !g->stuck[d]) {
                    g->die = d; g->st = S_MASKED; g->s.gc_runs++;
                    return act(GC_MASK, 0, 0, 0, 0, g->full_mask & ~(1u << d));
                }
            }
            return act(GC_NONE, 0, 0, 0, 0, 0);
        case S_MASKED:
            g->st = S_PICK;
            return act(GC_WAIT_IDLE, g->die, 0, 0, 0, 0);
        case S_PICK: {
            int d = g->die, v = -1;
            for (int b = 0; b < g->blocks; b++)
                if (g->state[d][b] == B_CLOSED && (v < 0 || g->valid[d][b] < g->valid[d][v])) v = b;
            if (v < 0 || g->valid[d][v] >= g->ppb) {     /* nothing to reclaim yet */
                g->stuck[d] = 1; g->st = S_UNMASK;
                continue;
            }
            g->victim = v; g->row_i = v * g->ppb; g->used_reserve = 0; g->st = S_COPY;
            if (g->q_n[d] == 0 && g->reserve[d] >= 0) {  /* copies need somewhere to land */
                int r = g->reserve[d];
                g->reserve[d] = -1; g->used_reserve = 1;
                q_push(g, d, r);
                return act(GC_FREE, d, r, 0, 0, 0);
            }
            continue;
        }
        case S_COPY: {
            int d = g->die, end = (g->victim + 1) * g->ppb;
            while (g->row_i < end && g->p2l[d][g->row_i] == 0) g->row_i++;
            if (g->row_i < end) {
                int row = g->row_i++;
                g->pending = 1;
                return act(GC_COPY, d, 0, row, (uint32_t)(g->p2l[d][row] - 1), 0);
            }
            if (g->valid[d][g->victim] != 0) g->s.errors++;
            g->pending = 1; g->st = S_ERASED;
            return act(GC_ERASE, d, g->victim, g->victim * g->ppb, 0, 0);
        }
        case S_ERASED: {
            int d = g->die, v = g->victim;
            g->state[d][v] = B_UNUSED;
            g->st = S_UNMASK;
            if (g->used_reserve) { g->reserve[d] = v; g->state[d][v] = B_RESERVE; continue; }
            q_push(g, d, v);
            return act(GC_FREE, d, v, 0, 0, 0);
        }
        case S_UNMASK:
            g->st = S_IDLE;
            return act(GC_MASK, 0, 0, 0, 0, g->full_mask);
        default:
            g->st = S_IDLE;
            return act(GC_NONE, 0, 0, 0, 0, 0);
        }
    }
}

int gc_check(const gc_t *g) {
    if (g->s.errors) return 1;
    for (int d = 0; d < g->dies; d++)
        for (int b = 0; b < g->blocks; b++) {
            int n = 0;
            for (int p = 0; p < g->ppb; p++) n += g->p2l[d][b * g->ppb + p] != 0;
            if (n != g->valid[d][b] || n < 0 || n > g->ppb) return 2;
        }
    return 0;
}
