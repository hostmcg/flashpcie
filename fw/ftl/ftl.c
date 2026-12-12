/* ftl.c - see ftl.h. NAND operations are implied: a returned physical unit is
 * where the caller programs data; erase/relocate calls hook in at the marked
 * points once the hardware queues (lun_sched) are wired in (R6). */
#include "ftl.h"
#include <string.h>

static uint32_t sb_of(const ftl_t *f, uint32_t ppa) { return ppa / f->units_per_sb; }

size_t ftl_mem_bytes(const ftl_geom_t *g) {
    uint64_t sbs = g->blocks_per_die, ups = (uint64_t)g->dies * g->units_per_block;
    uint64_t phys = sbs * ups;
    uint64_t logical = phys * 1000 / (1000 + g->op_permille);
    return (size_t)(logical * 4 + phys * 4 + sbs * (4 + 4 + 4 + 1) + logical * 4);
}

int ftl_init(ftl_t *f, const ftl_geom_t *g, void *mem, const uint8_t *bad) {
    memset(f, 0, sizeof *f);
    f->g = *g;
    f->sb_count = g->blocks_per_die;
    f->units_per_sb = g->dies * g->units_per_block;
    uint64_t phys = (uint64_t)f->sb_count * f->units_per_sb;
    uint32_t good = 0;
    for (uint32_t i = 0; i < f->sb_count; i++) good += !(bad && bad[i]);
    /* exported capacity comes from good superblocks only, minus OP */
    f->logical_units = (uint32_t)((uint64_t)good * f->units_per_sb * 1000 / (1000 + g->op_permille));
    if (g->streams < 1 || g->streams > 3 || g->gc_free_low < g->streams) return -1;
    if (good < g->gc_free_low + 2) return -1;
    uint8_t *p = mem;
    f->l2p = (uint32_t *)p;          p += (size_t)(phys * 1000 / (1000 + g->op_permille)) * 4;
    f->p2l = (uint32_t *)p;          p += (size_t)phys * 4;
    f->valid = (uint32_t *)p;        p += (size_t)f->sb_count * 4;
    f->erase_count = (uint32_t *)p;  p += (size_t)f->sb_count * 4;
    f->closed_at = (uint32_t *)p;    p += (size_t)f->sb_count * 4;
    f->last_write = (uint32_t *)p;   p += (size_t)(phys * 1000 / (1000 + g->op_permille)) * 4;
    f->state = p;
    memset(f->l2p, 0xFF, (size_t)f->logical_units * 4);
    memset(f->p2l, 0xFF, (size_t)phys * 4);
    memset(f->valid, 0, (size_t)f->sb_count * 4);
    memset(f->erase_count, 0, (size_t)f->sb_count * 4);   /* HW: load from metadata */
    memset(f->closed_at, 0, (size_t)f->sb_count * 4);
    memset(f->last_write, 0, (size_t)f->logical_units * 4);
    for (uint32_t i = 0; i < f->sb_count; i++) {
        f->state[i] = (bad && bad[i]) ? SB_BAD : SB_FREE;
        f->free_sbs += f->state[i] == SB_FREE;
    }
    for (int s = 0; s < 3; s++) { f->open_sb[s] = FTL_UNMAPPED; f->wp[s] = 0; }
    return 0;
}

/* free superblock with the lowest erase count (dynamic wear leveling) */
static uint32_t pick_free(const ftl_t *f) {
    uint32_t best = FTL_UNMAPPED;
    for (uint32_t i = 0; i < f->sb_count; i++)
        if (f->state[i] == SB_FREE && (best == FTL_UNMAPPED || f->erase_count[i] < f->erase_count[best]))
            best = i;
    return best;
}

static void invalidate(ftl_t *f, uint32_t ppa) {
    f->p2l[ppa] = FTL_UNMAPPED;
    f->valid[sb_of(f, ppa)]--;
}

/* map a logical stream to one of the configured open superblocks */
static int stream_slot(const ftl_t *f, int st) {
    if (f->g.streams == 1) return 0;
    if (f->g.streams == 2) return st == ST_GC ? 1 : 0;
    return st;
}

/* place one unit at the stream's write pointer; opens superblocks as needed */
static uint32_t place(ftl_t *f, uint32_t lun, int st) {
    int k = stream_slot(f, st);
    if (f->open_sb[k] == FTL_UNMAPPED || f->wp[k] == f->units_per_sb) {
        if (f->open_sb[k] != FTL_UNMAPPED) {
            f->state[f->open_sb[k]] = SB_CLOSED;
            f->closed_at[f->open_sb[k]] = (uint32_t)f->st.host_units;
        }
        f->open_sb[k] = pick_free(f);
        f->state[f->open_sb[k]] = SB_OPEN;
        f->free_sbs--;
        f->wp[k] = 0;
    }
    uint32_t ppa = f->open_sb[k] * f->units_per_sb + f->wp[k]++;
    f->p2l[ppa] = lun;
    f->l2p[lun] = ppa;
    f->valid[f->open_sb[k]]++;
    f->st.nand_units++;
    return ppa;
}

/* GC victim: greedy (fewest valid) or cost-benefit ((1-u)/(2u) x age, as in LFS) */
static uint32_t pick_victim(const ftl_t *f) {
    uint32_t v = FTL_UNMAPPED;
    double best = -1.0;
    for (uint32_t i = 0; i < f->sb_count; i++) {
        if (f->state[i] != SB_CLOSED) continue;
        double score;
        if (f->g.gc_cost_benefit) {
            double u = (double)f->valid[i] / f->units_per_sb;
            double age = (double)((uint32_t)f->st.host_units - f->closed_at[i]) + 1.0;
            score = u >= 1.0 ? 0.0 : (1.0 - u) / (2.0 * u + 1e-9) * age;
        } else {
            score = (double)(f->units_per_sb - f->valid[i]);
        }
        if (score > best || (score == best && f->erase_count[i] < f->erase_count[v])) { best = score; v = i; }
    }
    return v;
}

static void gc_one(ftl_t *f) {
    uint32_t v = pick_victim(f);
    if (v == FTL_UNMAPPED) return;
    f->st.gc_runs++;
    uint32_t base = v * f->units_per_sb;
    for (uint32_t u = 0; u < f->units_per_sb && f->valid[v]; u++) {
        uint32_t lun = f->p2l[base + u];
        if (lun == FTL_UNMAPPED) continue;
        invalidate(f, base + u);        /* HW: read unit, then program at new place */
        place(f, lun, ST_GC);
    }
    f->state[v] = SB_FREE;              /* HW: erase superblock v on every die */
    f->erase_count[v]++;
    f->free_sbs++;
    f->st.erases++;
}

int ftl_write(ftl_t *f, uint32_t lun) {
    if (lun >= f->logical_units) return -1;
    for (uint32_t tries = 0; f->free_sbs <= f->g.gc_free_low; tries++) {
        uint64_t before = f->st.erases;
        gc_one(f);
        /* no victim, or GC keeps relocating full superblocks: device is full */
        if (f->st.erases == before || tries > f->sb_count) return -2;
    }
    int st = ST_COLD;
    if (f->l2p[lun] != FTL_UNMAPPED) {
        invalidate(f, f->l2p[lun]);
        if ((uint32_t)f->st.host_units - f->last_write[lun] < f->g.hot_window) st = ST_HOT;
    }
    place(f, lun, st);
    f->st.host_units++;
    f->last_write[lun] = (uint32_t)f->st.host_units;
    return 0;
}

uint32_t ftl_read(const ftl_t *f, uint32_t lun) {
    return lun < f->logical_units ? f->l2p[lun] : FTL_UNMAPPED;
}

void ftl_trim(ftl_t *f, uint32_t lun) {
    if (lun < f->logical_units && f->l2p[lun] != FTL_UNMAPPED) {
        invalidate(f, f->l2p[lun]);
        f->l2p[lun] = FTL_UNMAPPED;
    }
}

double ftl_wa(const ftl_t *f) {
    return f->st.host_units ? (double)f->st.nand_units / (double)f->st.host_units : 0.0;
}

int ftl_check(const ftl_t *f) {
    uint64_t phys = (uint64_t)f->sb_count * f->units_per_sb;
    for (uint32_t l = 0; l < f->logical_units; l++) {
        uint32_t p = f->l2p[l];
        if (p != FTL_UNMAPPED && (p >= phys || f->p2l[p] != l)) return 1;   /* maps agree */
    }
    uint32_t free_seen = 0;
    for (uint32_t s = 0; s < f->sb_count; s++) {
        uint32_t n = 0;
        for (uint32_t u = 0; u < f->units_per_sb; u++) {
            uint32_t l = f->p2l[s * f->units_per_sb + u];
            if (l == FTL_UNMAPPED) continue;
            if (l >= f->logical_units || f->l2p[l] != s * f->units_per_sb + u) return 2;
            n++;
        }
        if (n != f->valid[s]) return 3;                                     /* counts */
        if (f->state[s] == SB_BAD && n) return 4;                           /* no data on bad */
        free_seen += f->state[s] == SB_FREE;
    }
    return free_seen == f->free_sbs ? 0 : 5;
}
