# S21 KV-native flash layout, card optimizations and capacity plan

Status: v0.1, Dec 26, 2026. Firmware core built and host-tested (`fw/kvlog`, 8 tests, 7/7 mutants killed). Interface and RTL changes are proposals, not approved by Mike. All capacity, power and endurance figures are arithmetic or targets; nothing is measured on flash.

## 1. Why a different flash layout

A KV cache is not a disk. Data arrives in large chunks, is written once, is read back whole and is dropped oldest-first. Missing data costs a recompute, not data loss. A disk-style FTL pays for things a cache does not need:

| Disk-style FTL cost | Why a cache doesn't need it |
| --- | --- |
| A 4–16 KiB mapping table in DRAM that grows with capacity | KV moves in ~1–40 MB chunks |
| Garbage collection that copies live data (write amplification above 1) | Old data can be dropped, not kept |
| 7–28 % spare area to make garbage collection work | No copies, so only bad-block and open-block spare is needed |
| Every write is persisted | 76–78 % of blocks are not read again within the hour (S20) |

## 2. Design (`fw/kvlog`)

- **Chunk mapping.** The host (the Moonlight NIXL back end) keeps the prefix-hash index and gives each chunk a dense chunk id. The card keeps 4 bytes per chunk id and 4 bytes per physical chunk slot. Chunk size is a power-of-two number of 16 KiB units (64 = 1 MiB).
- **Append-only streams.** Each lifetime class (up to 4) has its own open superblock, so chunks that die together sit together.
- **Eviction without copying.** When free superblocks run out, the victim is a closed superblock with no live chunk if one exists, else the oldest closed superblock. Its live chunks are dropped and read back as clean misses. Nothing is ever relocated, so flash writes equal host writes.
- **Wear levelling for free.** Free superblocks are taken in order of lowest erase count; FIFO reuse keeps erase counts within 1 of each other.
- **Admission.** Lifetime 0 means single use: the write is skipped.
- **Correct or clean miss.** A dropped or evicted chunk never returns another chunk's location (checked by `kv_check`).

## 3. Host-test results (`cd fw/kvlog && make test`, scaled geometry)

| Test | Result |
| --- | --- |
| Mapping, rewrite moves the chunk, drop misses, bad ids refused | Pass |
| Admission: lifetime 0 writes nothing | Pass |
| Log wrapped 3x past capacity | Write amplification exactly 1.00; oldest chunks are clean misses; newest 4,032 of 4,032 hit |
| Empty superblock erased before the oldest full one | Pass: nothing live lost |
| Wear after 20 wraps | Erase counts 18–19 across 128 superblocks |
| Bad superblocks | Never used; excluded from capacity |
| Mixed lifetimes (60 % long-lived, rest dropped soon after) | 1 stream: 31,104 live chunks evicted. 2 streams: 0 evicted, every erase was of an empty superblock |
| Table size, same geometry | 76x smaller than the page-mapped FTL (154 KiB vs 11,637 KiB) |

Mutation check: 7 deliberate bugs (empty-first off, admission off, rewrite keeps old copy, eviction leaves a stale map entry, no wear-aware allocation, streams ignored, miscounted writes): all 7 caught.

Same mixed workload on the existing page-mapped FTL (`tools/kv_point`): write amplification 1.95 (OP 9 %, 1 stream), 1.44 (3 streams), 1.97 (OP 3 %). kvlog: 1.00.

**Honest limit.** A host that evicts whole erase units in order on ordinary drives also reaches write amplification of about 1.0 (S20). kvlog's own gains are the small table (DRAM no longer grows with capacity), the smaller spare area, and the place to add short-retention programming later. It is not a moat by itself (M5 section 6a).

## 4. Mapping table at full scale

| Card capacity | 16 KiB pages (4 B/entry) | 1 MiB chunks (8 B/chunk) | 16 MiB chunks |
| --- | --- | --- | --- |
| 48 TB | 10.9 GiB | 0.34 GiB | 0.02 GiB |
| 64 TB | 14.6 GiB | 0.45 GiB | 0.03 GiB |
| 128 TB | 29.1 GiB | 0.91 GiB | 0.06 GiB |
| 256 TB | 58.2 GiB | 1.82 GiB | 0.11 GiB |

S19 asked for 32 GiB or more DRAM on the production chip, sized for a 16 KiB table at 128 TB. In KV-native mode 1–2 GiB covers 256 TB; the rest of the DRAM becomes a read/write staging buffer, or is not bought.

## 5. Card optimizations, in priority order

| # | Change | Effect | Status |
| --- | --- | --- | --- |
| 1 | KV-native layout (this spec) as a per-namespace mode, feature bit 16 | Table 76x smaller in test; write amplification 1.0; spare area 9 % to ~3 % (+3.2 TB on 52.8 TB raw) | Firmware core built |
| 2 | Interface: KEEP (id, lifetime), FETCH (list of ids, one DMA), DROP (ids). Proposed vendor opcodes 0xC4–0xC6, beside GATHER 0xC2 | Admission and lifetime reach the card; one command restores a whole prefix | Proposal |
| 3 | Reads cut through SRAM to PCIe, bypassing DRAM | Removes the on-card DRAM bandwidth limit at 114 GB/s (S19 item 4) | Proposal (RTL) |
| 4 | Program/erase suspend required (S11 bit 11) | Reads never wait behind writes; bounds the tail | Planned → required |
| 5 | 1,024 queue pairs | GPUs talk to the card directly (S16) | Proposal |
| 6 | Power target 100 W or less (from 250 W) | Today ~3x the energy per GB of four Micron 9650 drives (M4) | Needs the chip; NAND at 2,400 MT/s already planned |
| 7 | End-to-end checksum per chunk | Corruption returns a miss, never wrong data | Proposal |
| 8 | Short-retention, high-endurance programming | 2.0–3.8x endurance (Mayfly estimate); unmeasured on 3D TLC | Needs NAND partner and bench test T10 (S20) |
| 9 | AES-XTS per tenant, crypto-erase | Multi-tenant pools | Needs Mike to reopen the Dec 11 decision |

Drop: FP8 conversion on the card; card-to-card fabric for now (S18); CXL for GB300.

## 6. Capacity plan

| Lever | Card capacity | Catch |
| --- | --- | --- |
| KV-native layout (spare 9 % to 3 %) | 48 → 51 TB | Firmware only |
| 2 Tb TLC dies in the same 24 packages | ~96 TB | Vendor package availability; NAND bus loading |
| Production chip: 64 channels, 32 packages x 16 dies x 2 Tb | 128 TB (R7) | 32-vs-24-package board study (thermal, area) |
| 32-die packages with a bridge chip | ~192–256 TB | Package height against the bottom-side limit and pad (S14 option B) |
| QLC dies | ~+33 % bits | Lower endurance: cold or read-mostly data only |
| Drives on the card's MCIO ports (hybrid back end, M5) | +~1 PB (4 x 245 TB QLC) | Shares the same x16 host link; cold tier behind the raw-NAND hot tier |

Capacity does not add bandwidth: every option still goes through one x16 slot (~56 GB/s Gen5, 114 GB/s modelled Gen6). For KV cache, size capacity by hours of reuse; capacity beyond that pays for model weights, long agent histories and vector data.

## 7. Next steps

1. Run kvlog against the Mooncake traces from S20 (hit rate at chunk sizes of 1, 4 and 16 MiB).
2. Specify KEEP/FETCH/DROP in S2 and add feature bit 16 to S11 once Mike approves.
3. RTL: chunk-granular map option in `slice_top` (map width and unit size as parameters), SRAM cut-through read path.
4. Bench test T10 (short-retention programming) when a NAND partner and raw-flash bench exist.

## 8. Implementation status

- `fw/kvlog/kvlog.{c,h}`: core built. `make test`: 8 tests pass. Added to `sim/cocotb/run_all.sh` firmware tests.
- `fw/kvlog/tools/kv_point`: workload comparison with the page-mapped FTL and full-scale table sizes.
- Not yet in RTL; not yet driven by traces.
