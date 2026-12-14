# P2 Performance model, all stages

Status: v0.1, Dec 14, 2026. Model: `sim/perf/perf_model.py`. Re-run it when the NAND datasheet arrives (SC5).

**Bottom line:**
- **Read:** 64 GB/s arrives at stage 2 if the NAND bus runs at 1600 MT/s or faster. Stage 3 reaches the Gen6 x16 link (~112-115 GB/s).
- **Write:** 16 GB/s depends on the NAND's per-die program rate. With 2-plane TLC at 35 MB/s per die it misses (13 GB/s); at 60 MB/s or more it meets with margin.
- **Random read:** the 25M IOPS Gen6 target is not met yet: 14.5M typical, 21.6M at best. Even with 4-6 independent planes, the plane efficiency measured in RTL (52%) falls short (section 4).

The last two become NAND selection rules.

## 1. Results (low / **typical** / high assumptions)

| Stage | Hardware | NAND MT/s | Seq read GB/s | bound by | Seq write GB/s | bound by | 4K rand read MIOPS | bound by |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 4 x Agilex 5, Gen4 x4 each | 800-1200 | 30 / **30** / 30 | FPGA links | 13 / **23** / 30 | NAND program, FPGA links | 5.3 / **7.2** / 7.2 | NAND array, FPGA links |
| 1 | same board, 2 x Gen4 x4 per FPGA | 1200-1600 | 52 / **56** / 57 | NAND bus, host link | 13 / **23** / 46 | NAND program | 5.3 / **11.7** / 12.9 | NAND array, NAND bus |
| 2 | rev B: Versal Premium Gen 2, Gen6 switch | 1600-2400 | 67 / **82** / 96 | NAND bus | 13 / **23** / 46 | NAND program | 5.3 / **14.5** / 17.0 | NAND array, NAND bus |
| 3 | SoC, single controller | 2400-3600 | 96 / **114** / 115 | NAND bus, host link | 13 / **23** / 46 | NAND program | 5.3 / **14.5** / 21.6 | NAND array, NAND bus |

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
| Random-read efficiency | Independent plane reads: 52% of planes/tR per die. One read per die: 80% of 1/tR | Measured in `test_lun_sched_ampi`: 8 dies x 4 planes, random reads, tR-bound case |
| Independent planes in the NAND | 2 / 4 / 6 | NAND selection (SC5) |
| Host link | Gen5 x16 55-57 GB/s; Gen6 x16 112-115 GB/s | P0.1 section 2 |
| FPGA link | Gen4 x4 = 7.4 GB/s each; stage 1 two per FPGA; stage 2 Gen5/6 x8 ~32 GB/s | P0.3 |
| LDPC decode | sized to the FPGA's link (8.1 GB/s per FPGA at stage 0) | S3 |

## 4. What this changes

1. **Write target needs ≥ 42 MB/s of sustained program per die.**
   - 16 GB/s spread over 384 dies needs 267 dies programming at once at 60 MB/s per die. P0.1's "about 130 dies" assumed ~120 MB/s per die, the high case here.
   - Add to the NAND selection rule (SC5): sustained TLC program ≥ 45 MB/s per die, all planes, without SLC cache. The rule already requires ≥ 3,000 P/E cycles.
   - Check write power (S7) with ~270 dies programming at once.
2. **Random-read target (≥ 25M IOPS on Gen6) needs independent plane reads and better scheduling.**
   - `lun_sched` now has independent plane reads (NPL slots per die, 78h per-plane status). It's feature bit 5 in S11, with its off mode tested.
   - Measured: 2.6x more random reads than one-per-die where tR is the limit. Where the bus is the limit it's 1.5x, capped by the bus.
   - That's 52% of the ideal (4 planes busy all the time). Two causes:
     - random requests pile up on some planes while others sit idle (one slot per plane);
     - status polling adds delay (first poll at tR, then every tR/8).
   - At that efficiency: 14.5M IOPS typical (4 planes, tR 55 us), 21.6M best (6 planes, tR 40 us). Reaching 25M needs both:
     - **NAND with 4-6 independent planes and tR ≤ 40 us** (SC5 rule);
     - **scheduler efficiency of 60%+**: a queue per plane instead of a single slot, and earlier ready detection (shorter first poll, or the vendor's per-plane ready signal). Next RTL step.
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
