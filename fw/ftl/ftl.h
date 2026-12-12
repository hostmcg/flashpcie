/* ftl.h - flash translation layer core (R4 skeleton), one instance per FPGA.
 *
 * Page-mapped FTL with a 16 KiB mapping unit (S5). Superblocks span one erase
 * block on every die (S4), so writes stripe across all channels. Up to three
 * write streams keep data of different temperature apart: host-hot (rewritten
 * recently), host-cold, and GC relocations. GC victim choice is greedy (fewest
 * valid units) or cost-benefit (free space x age). Allocation picks the free
 * superblock with the lowest erase count (static wear leveling comes later). Pure C99, no OS, no heap after init: runs on the Agilex 5 HPS and on
 * the host for unit tests.
 */
#ifndef FTL_H
#define FTL_H
#include <stdint.h>
#include <stddef.h>

#define FTL_UNMAPPED 0xFFFFFFFFu

typedef struct {
    uint32_t dies;              /* dies per FPGA (96 on the prototype)        */
    uint32_t blocks_per_die;    /* erase blocks per die                        */
    uint32_t units_per_block;   /* 16 KiB units per erase block                */
    uint32_t op_permille;       /* over-provisioning, e.g. 100 = 10%           */
    uint32_t gc_free_low;       /* start GC when free superblocks drop to this */
    uint32_t streams;           /* 1: one stream; 2: host + GC; 3: hot + cold + GC */
    uint32_t gc_cost_benefit;   /* 0: greedy victim; 1: cost-benefit           */
    uint32_t hot_window;        /* rewrite within this many host writes = hot  */
} ftl_geom_t;

typedef struct {
    uint64_t host_units;        /* units written by the host                   */
    uint64_t nand_units;        /* units programmed (host + GC relocation)     */
    uint64_t erases;            /* superblock erases                           */
    uint64_t gc_runs;
} ftl_stats_t;

typedef struct {
    ftl_geom_t g;
    uint32_t   sb_count;        /* superblocks = blocks_per_die                */
    uint32_t   units_per_sb;    /* dies * units_per_block                      */
    uint32_t   logical_units;   /* exported capacity in units                  */
    uint32_t  *l2p;             /* logical unit -> physical unit               */
    uint32_t  *p2l;             /* physical unit -> logical unit (reverse map) */
    uint32_t  *valid;           /* valid units per superblock                  */
    uint32_t  *erase_count;     /* per superblock                              */
    uint8_t   *state;           /* FREE / OPEN / CLOSED / BAD                  */
    uint32_t  *closed_at;       /* host-write clock when each superblock closed */
    uint32_t  *last_write;      /* host-write clock of each unit's last write  */
    uint32_t   open_sb[3], wp[3]; /* per stream: open superblock, write pointer */
    uint32_t   free_sbs;
    ftl_stats_t st;
} ftl_t;

enum { SB_FREE = 0, SB_OPEN = 1, SB_CLOSED = 2, SB_BAD = 3 };
enum { ST_HOT = 0, ST_COLD = 1, ST_GC = 2 };

/* Bytes of memory ftl_init needs for this geometry (put it in DRAM). */
size_t ftl_mem_bytes(const ftl_geom_t *g);
/* mem must be ftl_mem_bytes() long. bad[] marks retired superblocks (may be NULL). */
int  ftl_init(ftl_t *f, const ftl_geom_t *g, void *mem, const uint8_t *bad);
int  ftl_write(ftl_t *f, uint32_t lun);       /* map a host write of one unit   */
uint32_t ftl_read(const ftl_t *f, uint32_t lun);  /* physical unit or UNMAPPED  */
void ftl_trim(ftl_t *f, uint32_t lun);
int  ftl_check(const ftl_t *f);               /* 0 if all invariants hold       */
double ftl_wa(const ftl_t *f);                /* write amplification so far     */

#endif
