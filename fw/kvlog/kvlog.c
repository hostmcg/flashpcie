/* kvlog.c - KV-native flash layout (S21). See kvlog.h. */
#include "kvlog.h"
#include <string.h>

static size_t al8(size_t n) { return (n + 7u) & ~(size_t)7u; }

size_t kv_mem_bytes(const kv_geom_t *g) {
    size_t sbs = g->blocks_per_die;
    size_t slots = sbs * ((size_t)g->dies * g->units_per_block / g->chunk_units);
    return al8((size_t)g->id_space * 4) + al8(slots * 4) +
           3 * al8(sbs * 4) + al8(sbs);
}

int kv_init(kv_t *k, const kv_geom_t *g, void *mem, const uint8_t *bad) {
    if (!g->dies || !g->blocks_per_die || !g->units_per_block || !g->chunk_units ||
        !g->id_space || g->streams < 1 || g->streams > KV_MAX_STREAMS) return -1;
    uint32_t ups = g->dies * g->units_per_block;
    if (ups % g->chunk_units) return -1;
    memset(k, 0, sizeof *k);
    k->g = *g;
    k->sb_count = g->blocks_per_die;
    k->slots_per_sb = ups / g->chunk_units;
    k->slots = k->sb_count * k->slots_per_sb;
    uint8_t *p = mem;
    k->l2p = (uint32_t *)p;          p += al8((size_t)g->id_space * 4);
    k->p2l = (uint32_t *)p;          p += al8((size_t)k->slots * 4);
    k->live = (uint32_t *)p;         p += al8((size_t)k->sb_count * 4);
    k->erase_count = (uint32_t *)p;  p += al8((size_t)k->sb_count * 4);
    k->seq = (uint32_t *)p;          p += al8((size_t)k->sb_count * 4);
    k->state = p;
    memset(k->l2p, 0xFF, (size_t)g->id_space * 4);
    memset(k->p2l, 0xFF, (size_t)k->slots * 4);
    memset(k->live, 0, (size_t)k->sb_count * 4);
    memset(k->erase_count, 0, (size_t)k->sb_count * 4);
    memset(k->seq, 0, (size_t)k->sb_count * 4);
    for (uint32_t s = 0; s < k->sb_count; s++) {
        k->state[s] = (bad && bad[s]) ? KV_BAD : KV_FREE;
        if (k->state[s] == KV_FREE) k->free_sbs++;
    }
    if (k->free_sbs < g->streams + g->reserve_sbs + 1) return -1;
    for (uint32_t i = 0; i < KV_MAX_STREAMS; i++) { k->open_sb[i] = KV_NONE; k->wp[i] = 0; }
    return 0;
}

static void unmap(kv_t *k, uint32_t id) {
    uint32_t slot = k->l2p[id];
    if (slot == KV_NONE) return;
    k->live[slot / k->slots_per_sb]--;
    k->p2l[slot] = KV_NONE;
    k->l2p[id] = KV_NONE;
}

/* Erase one closed superblock: an empty one if any (no loss), else the oldest. */
static int evict_one(kv_t *k) {
    uint32_t victim = KV_NONE, oldest = KV_NONE;
    for (uint32_t s = 0; s < k->sb_count; s++) {
        if (k->state[s] != KV_CLOSED) continue;
        if (k->live[s] == 0 && (victim == KV_NONE || k->seq[s] < k->seq[victim])) victim = s;
        if (oldest == KV_NONE || k->seq[s] < k->seq[oldest]) oldest = s;
    }
    if (victim == KV_NONE) victim = oldest;
    if (victim == KV_NONE) return -1;
    if (k->live[victim] == 0) k->st.free_erases++;
    for (uint32_t i = 0; i < k->slots_per_sb; i++) {
        uint32_t slot = victim * k->slots_per_sb + i, id = k->p2l[slot];
        if (id != KV_NONE) { k->l2p[id] = KV_NONE; k->p2l[slot] = KV_NONE; k->st.evicted_live++; }
    }
    k->live[victim] = 0;
    k->erase_count[victim]++;
    k->st.erases++;
    k->state[victim] = KV_FREE;
    k->free_sbs++;
    return 0;
}

/* FIFO allocation: the free superblock erased longest ago (lowest erase count). */
static uint32_t take_free(kv_t *k) {
    uint32_t best = KV_NONE;
    for (uint32_t s = 0; s < k->sb_count; s++)
        if (k->state[s] == KV_FREE && (best == KV_NONE || k->erase_count[s] < k->erase_count[best]))
            best = s;
    if (best != KV_NONE) { k->state[best] = KV_OPEN; k->free_sbs--; }
    return best;
}

int kv_put(kv_t *k, uint32_t id, uint32_t life) {
    if (id >= k->g.id_space || life > k->g.streams) return -1;
    if (life == 0) { k->st.skipped++; return 1; }
    uint32_t st = life - 1;
    unmap(k, id);                                   /* a rewrite replaces the old copy */
    if (k->open_sb[st] == KV_NONE || k->wp[st] == k->slots_per_sb) {
        if (k->open_sb[st] != KV_NONE) { k->state[k->open_sb[st]] = KV_CLOSED; k->seq[k->open_sb[st]] = ++k->clock; }
        while (k->free_sbs <= k->g.reserve_sbs) if (evict_one(k)) return -1;
        k->open_sb[st] = take_free(k);
        if (k->open_sb[st] == KV_NONE) return -1;
        k->wp[st] = 0;
    }
    uint32_t sb = k->open_sb[st], slot = sb * k->slots_per_sb + k->wp[st]++;
    k->p2l[slot] = id;
    k->l2p[id] = slot;
    k->live[sb]++;
    k->st.host_chunks++;
    k->st.nand_units += k->g.chunk_units;
    return 0;
}

uint32_t kv_get(const kv_t *k, uint32_t id) {
    if (id >= k->g.id_space || k->l2p[id] == KV_NONE) return KV_NONE;
    return k->l2p[id] * k->g.chunk_units;
}

void kv_drop(kv_t *k, uint32_t id) {
    if (id < k->g.id_space && k->l2p[id] != KV_NONE) { unmap(k, id); k->st.dropped++; }
}

double kv_wa(const kv_t *k) {
    uint64_t host = k->st.host_chunks * k->g.chunk_units;
    return host ? (double)k->st.nand_units / (double)host : 0.0;
}

uint32_t kv_capacity_chunks(const kv_t *k) {
    uint32_t good = 0;
    for (uint32_t s = 0; s < k->sb_count; s++) good += k->state[s] != KV_BAD;
    return (good - k->g.reserve_sbs - k->g.streams) * k->slots_per_sb;
}

int kv_check(const kv_t *k) {
    uint32_t free_n = 0;
    for (uint32_t s = 0; s < k->sb_count; s++) {
        uint32_t n = 0;
        for (uint32_t i = 0; i < k->slots_per_sb; i++) {
            uint32_t slot = s * k->slots_per_sb + i, id = k->p2l[slot];
            if (id == KV_NONE) continue;
            if (id >= k->g.id_space || k->l2p[id] != slot) return 1;   /* maps disagree */
            if (k->state[s] == KV_FREE || k->state[s] == KV_BAD) return 2; /* data on free/bad */
            n++;
        }
        if (n != k->live[s]) return 3;                                     /* live count wrong */
        free_n += k->state[s] == KV_FREE;
    }
    if (free_n != k->free_sbs) return 4;
    for (uint32_t id = 0; id < k->g.id_space; id++)
        if (k->l2p[id] != KV_NONE && (k->l2p[id] >= k->slots || k->p2l[k->l2p[id]] != id)) return 5;
    return 0;
}
