# S17 CXL.mem memory mode (Moonlight-M): device back end

Status: v0.1, Dec 22, 2026. Owner of: the CXL Type 3 memory mode, in which the host sees part of Moonlight's flash as byte-addressable memory behind a DRAM page cache. RTL: `rtl/cxl/cxl_mem_ctrl.sv`. Tests: `sim/cocotb/test_cxl_mem_ctrl.py` (6 tests, all pass). Background: M1 section 6.

**Summary.** The back end is written and tested in simulation. It decodes CXL.mem requests against an HDM range, serves them from a set-associative page cache in the card's DRAM, fills misses from flash, writes dirty pages back on eviction, and flushes on command. It runs on hardware only where the FPGA has CXL hard IP: not on Agilex 5 (stages 0–1); yes on Versal Premium Gen 2 (stage 2) or Agilex 7 R-tile, through that vendor's CXL IP; and in the production chip if R10 is chosen.

## 1. Where it sits

| Layer | Provided by |
| --- | --- |
| CXL PHY, link and transaction layers, CXL.io, config space, HDM decoder registers | Vendor CXL IP (Versal Premium Gen 2 CXL controller, Agilex 7 R-tile) |
| M2S request decode, page cache, misses, write-backs, flush | `cxl_mem_ctrl` (this spec) |
| DRAM | The slice's DDR5 controller (S5) |
| Flash pages | The FTL and NAND path (S4, S3), one page request at a time |

The ports are a simplified view of the CXL.mem channels: M2S Req/RwD (MemRd, MemWr, MemWrPtl with byte enables) in; S2M DRS (data, poison) and S2M NDR (Cmp) out. A thin adapter maps them to the vendor IP's interface.

## 2. Behaviour

| Case | Response |
| --- | --- |
| Read, page cached | DRAM read, DRS with data |
| Write or partial write, page cached | DRAM write with byte enables, page marked dirty, NDR Cmp |
| Miss | Pick victim (round-robin per set); if dirty, write the page back to flash; fill the page from flash into DRAM; then serve as a hit |
| Address outside the HDM range, or mode disabled | Read: DRS with poison. Write: NDR, data dropped. Error counter +1. Flash untouched |
| Flash read fails on a fill | Read: DRS with poison. Write: NDR, data dropped. Page left uncached, so the next access retries flash |
| Write-back fails | Error counter +1 (the firmware must log it and take the page out of service) |
| `cfg_flush` | Write back every dirty page, then pulse `flush_done`. Hook for CXL Global Persistent Flush and for the power-fail path |

Statistics: hits, misses, write-backs, errors. The mode is gated by `cfg_enable`, which comes from the feature-control registers (S11).

## 3. Sizing at full scale

| Choice | Value | Why |
| --- | --- | --- |
| Cache page | 16 KiB (the FTL mapping unit) or 64 KiB | Matches flash page reads; keeps the tag store small |
| DRAM per slice | 8 GiB (S5), shared with the mapping table | The cache gets what the table leaves: about 4–5 GiB per slice at 48 TB |
| Tag store | ~300 K entries x ~32 bits ≈ 10 Mb at 16 KiB pages, 4.5 GiB | Too large for registers. v1 moves it to block RAM (16 KiB pages) or keeps tags in DRAM with a small tag cache (smaller pages) |
| Ways | 4–8 | Fewer conflict misses than 2 |

Miss cost: one NAND page read (tens of µs; placeholder until the datasheet) plus a DRAM write of the page. A CXL.mem access that misses stalls the CPU core for that long, so this mode suits data with high reuse (hot sets of KV-cache, embeddings, indexes) and not random access over the whole range. That is the same trade-off as Samsung CMM-H (M1 section 6).

## 4. Verification (Dec 22)

| Test | What it checks |
| --- | --- |
| `read_miss_then_hit` | Cold miss fills from flash; later reads of the same page are hits; one flash read |
| `random_read_write_with_evictions` | 3 seeds x 500 random MemRd/MemWr/MemWrPtl over 64 pages with an 8-slot cache: every read matches a byte-level golden model; hits + misses = requests; after a flush, flash equals the golden model |
| `out_of_range_and_disabled` | Poison or dropped write outside the range or with the mode off; flash untouched |
| `fill_failure_poisons_and_is_not_cached` | Failed fills poison reads, drop writes, are retried, and succeed once the media recovers |
| `flush_writes_back_dirty_pages_once` | Three dirty pages written back once; a second flush writes nothing |
| `write_back_failure_is_counted` | Failed write-back raises the error counter |

The stress test ran about 340 misses and 200 write-backs per seed. Three planted bugs (dirty bit never set, wrong write-back page address, poison never raised) were each caught. Lint: Verilator `-Wall` clean.

## 5. Next steps

1. Miss-status registers so hits are served while a miss is outstanding (v1).
2. Tag store in block RAM or DRAM for full-size caches.
3. Adapter to the Versal Premium Gen 2 CXL controller on the rev B board; check CXL support on that part first (S0 decision R10).
4. Connect to the FTL page port in `slice_top` and add an end-to-end test.
5. Hook `cfg_flush` to the power-fail sequence (S7) and to CXL GPF.
