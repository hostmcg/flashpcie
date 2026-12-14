/* slice_gc.h - garbage-collection firmware for one FPGA slice (R4/R6).
 *
 * Runs on the slice's HPS (Arm) and drives slice_top's firmware ports:
 *   free-block queues (fw_free_*), host allocation mask (alloc_mask),
 *   page copy and block erase commands (fw_cmd_*), and it listens to the
 *   map events (map_upd: LBA, new location, stale old location).
 *
 * Policy (same as the Python model and fw/ftl's greedy mode):
 *   - each die holds one erased reserve block back for GC copies;
 *   - when a die's queued free blocks drop to gc_low, take the die out of host
 *     allocation, wait for it to go idle, pick the closed block with the fewest
 *     valid pages, copy those pages to the same die, erase the block, give it back,
 *     and let the host use the die again.
 *
 * Interface style: a step machine. The caller (the HPS main loop, or the cocotb
 * test) calls gc_next() and carries out the returned action; for GC_COPY and
 * GC_ERASE it reports the completion with gc_on_cpl() before the next gc_next().
 * Every map event goes to gc_on_map(). No dynamic memory; sizes are compile-time.
 */
#ifndef SLICE_GC_H
#define SLICE_GC_H
#include <stdint.h>

#define GC_MAX_DIES  8
#define GC_MAX_BLKS  64
#define GC_MAX_PPB   16
#define GC_MAX_LBAS  16384           /* p2l stores lba + 1 in 16 bits */

enum { GC_NONE, GC_FREE, GC_MASK, GC_WAIT_IDLE, GC_COPY, GC_ERASE };
enum { GC_OP_COPY = 0, GC_OP_ERASE = 1 };

typedef struct {
    int32_t  kind;          /* GC_* */
    int32_t  die, blk, row; /* FREE: die, blk; WAIT_IDLE: die; COPY: die, row; ERASE: die, blk */
    uint32_t lba;           /* COPY: the LBA the page holds */
    uint32_t mask;          /* MASK: dies host writes may use */
} gc_act_t;

typedef struct {
    uint64_t copies, stale_copies, erases, gc_runs, fails, errors;
} gc_stats_t;

typedef struct {
    int      dies, blocks, ppb, low;
    uint32_t full_mask;
    int8_t   state[GC_MAX_DIES][GC_MAX_BLKS];          /* B_* below */
    int16_t  valid[GC_MAX_DIES][GC_MAX_BLKS];
    uint16_t p2l[GC_MAX_DIES][GC_MAX_BLKS * GC_MAX_PPB];  /* lba + 1, 0 = no valid page */
    uint32_t prog[GC_MAX_DIES];                         /* pages programmed (completed) */
    int16_t  q[GC_MAX_DIES][GC_MAX_BLKS];               /* queued free blocks, FIFO */
    int      q_rd[GC_MAX_DIES], q_n[GC_MAX_DIES];
    int      open_blk[GC_MAX_DIES], reserve[GC_MAX_DIES];
    uint8_t  stuck[GC_MAX_DIES];
    /* step machine */
    int      st, die, victim, used_reserve, row_i, pending, init_d, init_b;
    gc_stats_t s;
} gc_t;

int      gc_init(gc_t *g, int dies, int blocks, int ppb, int gc_low);  /* 0 ok */
gc_act_t gc_next(gc_t *g);
void     gc_on_map(gc_t *g, uint32_t lba, int die, int row, int old_valid, int old_die, int old_row);
void     gc_on_cpl(gc_t *g, int op, int fail, int stale);
int      gc_queued(const gc_t *g, int die);
int      gc_busy(const gc_t *g);
int      gc_check(const gc_t *g);    /* 0 if internal counts are consistent */
size_t   gc_sizeof(void);
#endif
