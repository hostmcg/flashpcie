# P2 Performance model, all stages

Status: v0.1, Dec 14, 2026. Model: `sim/perf/perf_model.py`. Re-run it when the NAND datasheet arrives (SC5).

**Bottom line:**
- **Read:** 64 GB/s arrives at stage 2 if the NAND bus runs at 1600 MT/s or faster. Stage 3 reaches the Gen6 x16 link (~112-115 GB/s).
- **Write:** 16 GB/s depends on the NAND's per-die program rate. With 2-plane TLC at 35 MB/s per die it misses (13 GB/s); at 60 MB/s or more it meets with margin.
- **Random read:** 25M IOPS is reached at stage 3 in the typical case (25.3M). It needs NAND with 4+ independent planes, NAND I/O of 3,200 MT/s or faster, and NV-DDR-speed command cycles. With these, the measured channel overhead is 0.54 us per read. Stage 2 gives 17.8M. With 2-plane NAND, every stage stays under 10M (section 4).

The last two become NAND selection rules.

## 1. Results (low / **typical** / high assumptions)

| Stage | Hardware | NAND MT/s | Seq read GB/s | bound by | Seq write GB/s | bound by | 4K rand read MIOPS | bound by |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 x Agilex 5, Gen4 x4 each | 800-1200 | 30 / **30** / 30 | FPGA links | 13 / **23** / 30 | NAND program, FPGA links | 7.2 / **7.2** / 7.2 | FPGA links |
| 1 | same board, 2 x Gen4 x4 per FPGA | 1200-1600 | 52 / **56** / 57 | NAND bus, host link | 13 / **23** / 46 | NAND program | 9.7 / **13.3** / 13.9 | NAND array, NAND bus, host link |
| 2 | rev B: Versal Premium Gen 2, Gen6 switch | 1600-2400 | 67 / **82** / 96 | NAND bus | 13 / **23** / 46 | NAND program | 9.7 / **17.8** / 20.5 | NAND array, NAND bus |
| 3 | SoC, single controller | 2400-3600 | 96 / **114** / 115 | NAND bus, host link | 13 / **23** / 46 | NAND program | 9.7 / **25.3** / 27.5 | NAND array, NAND bus |

Where a stage's binding limit changes between the low and high cases, the "bound by" column lists more than one limit.

## 2. Each limit, in GB/s

| Stage | Case | Host link | FPGA links | NAND bus | NAND array read | NAND program | LDPC |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | low | 55 | 30 | 35 | 168 | 13 | 32 |
| 0 | typ | 56 | 30 | 43 | 229 | 23 | 32 |
| 0 | high | 57 | 30 | 52 | 315 | 46 | 32 |
| 1 | low | 55 | 59 | 52 | 168 | 13 | 65 |
| 1 | typ | 56 | 59 | 59 | 229 | 23 | 65 |
| 1 | high | 57 | 59 | 67 | 315 | 46 | 65 |
| 2 | low | 112 | 128 | 67 | 168 | 13 | 112 |
| 2 | typ | 114 | 128 | 82 | 229 | 23 | 112 |
| 2 | high | 115 | 128 | 96 | 315 | 46 | 112 |
| 3 | low | 112 | - | 96 | 168 | 13 | 240 |
| 3 | typ | 114 | - | 123 | 229 | 23 | 240 |
| 3 | high | 115 | - | 136 | 315 | 46 | 240 |

## 3. What the model uses

| Input | Value | Source |
| --- | --- | --- |
| Geometry | 4 FPGAs x 12 channels x 8 dies = 384 dies; 16 KiB pages; 2 planes | S1, S3, P0.1 |
| Channel efficiency | page transfer / (transfer + 1 us per-op overhead) x 0.96 | 0.96 = bus utilization with 8 dies, measured on `lun_sched` in simulation |
| NAND I/O speed per stage | 0: 800-1200, 1: 1200-1600, 2: 1600-2400, 3: 2400-3600 MT/s | S3 bring-up plan; board routed to 4800 MT/s rules |
| tR (page read) | 75 / 55 / 40 us | Placeholder, typical 1 Tb TLC, pending datasheet |
| Program rate per die (all planes, sustained) | 35 / 60 / 120 MB/s | Placeholder: 2-plane older TLC to 4-6-plane current TLC |
| Random-read efficiency | Independent plane reads: 95% of planes/tR. One read per die: 94% of 1/tR | Measured in `test_lun_sched_ampi`: 8 dies x 4 planes, queue depth 128, steady state |
| Channel overhead per random read | 0.54 us besides data (0.82 us with SDR-speed command cycles): issue, 78h poll, 06h/E0h, tWHR | Measured, `ampi_512_fast_cmd`: 20 ns command cycles, 80 ns tWHR. To confirm against the NAND datasheet |
| Independent planes in the NAND | 2 / 4 / 6 | NAND selection (SC5) |
| Host link | Gen5 x16 55-57 GB/s; Gen6 x16 112-115 GB/s | P0.1 section 2 |
| FPGA link | Gen4 x4 = 7.4 GB/s each; stage 1 two per FPGA; stage 2 Gen5/6 x8 ~32 GB/s | P0.3 |
| LDPC decode | sized to the FPGA's link (8.1 GB/s per FPGA at stage 0) | S3 |

## 4. What this changes

1. **Write target needs ≥ 42 MB/s of sustained program per die.**
   - 16 GB/s spread over 384 dies needs 267 dies programming at once at 60 MB/s per die. P0.1's "about 130 dies" assumed ~120 MB/s per die, the high case here.
   - Add to the NAND selection rule (SC5): sustained TLC program ≥ 45 MB/s per die, all planes, without SLC cache. The rule already requires ≥ 3,000 P/E cycles.
   - Check write power (S7) with ~270 dies programming at once.
2. **Random-read target (≥ 25M IOPS on Gen6) is set by the NAND channel, not the dies.**
   - `lun_sched` has independent plane reads: one slot per plane, 78h per-plane status. It's feature bit 5 in S11, with its off mode tested.
   - At queue depth 128 it keeps 95% of planes/tR busy when the bus has room: 3.9x the reads of one-per-die.
   - Where the bus fills it's capped by the bus: 3.45x at 98% bus, 1.5x on longer pages.
   - Correction: an earlier figure of 52% came from timing a finite batch. The last reads finished on a few busy planes and stretched the run. The closed-loop, steady-state measurement replaces it.
   - Each 4 KiB random read costs the channel its data plus the command overhead. Measured overhead:
     - 0.82 us with SDR-speed command cycles;
     - **0.54 us with NV-DDR-speed command and address cycles.** `nand_seq` now has `t_cmd` for these.
   - With 0.54 us: 25.3M IOPS at stage 3 typical (3,200 MT/s, 4 planes, tR 55 us), 27.5M best, 17.8M at stage 2.
   - **25M needs:**
     - NAND I/O ≥ ~3,100 MT/s. The board is routed for 4,800.
     - Command cycles at NV-DDR speed.
     - NAND with 4+ independent planes and tR ≤ 55 us (SC5).
   - The overhead figure depends on the NAND's real tWHR and command timing. Confirm it against the datasheet.

3. **Stage 2 hits 64 GB/s only at ≥ 1600 MT/s NAND I/O** (67 GB/s at 1600, 82 at 2000).
   - The Versal I/O PHY has to train NV-DDR3 at 1600+ MT/s. That's the main stage-2 risk, more than PCIe.
4. **Stage 1 (56 GB/s) is limited by the Gen5 host link and the NAND bus at 1200-1600 MT/s.** The two are about equal, so there's no point pushing NAND I/O speed on stage 1.
5. **Stage 0 is limited by the FPGA links (30 GB/s) for reads.** Write is 13-30 GB/s depending on the NAND.

## 5. Not modelled yet

- Read retry and LDPC soft decode at end of life: they lower read throughput on worn NAND.
- Host queue depth.
- DRAM bandwidth for the map and write buffer.
- PCIe credit limits through the switch.
- Program/erase suspend for read latency.
- GC load. Sequential and KV-cache writes have write amplification ~1.0. Sustained random writes divide the write column by the measured write amplification (~1.9 at 45% spare, ~3.9-4.5 at 10%; S4, fw/gc).

## Dec 22 update: 64-channel production chip

Mike chose 64 NAND channels x 8 dies (512 dies, 64 TB) for stage 3. `sim/perf/perf_model.py` now has both rows:

| Stage 3 | NAND MT/s (low / typ / high) | Seq read GB/s | Seq write GB/s | 4K read MIOPS |
| --- | --- | --- | --- | --- |
| 48 channels (before) | 2,400 / 3,200 / 3,600 | 96 / **114** / 115 | 13 / **23** / 46 | 9.7 / **25.3** / 27.5 |
| **64 channels** | 1,800 / 2,400 / 3,200 | 100 / **114** / 115 | 18 / **31** / 61 | 13.0 / **27.3** / 28.1 |

Same read rate with the NAND interface 25 % slower; writes and random reads rise with the extra dies. At equal throughput each NAND package carries about a quarter less of the I/O and array power (32 packages instead of 24). That is an estimate until the production board is laid out and run through the thermal model.
