# S5 DRAM and mapping-table spec (prototype)

Status: DRAFT v0.2, Dec 19, 2026 (DDR5 cut to x32+ECC per FPGA, Mike's decision Dec 19). v0.1 Dec 11. Per FPGA: 12 TB of NAND (48 TB / 4). Agilex 5 E-Series supports DDR5 components at up to 3600 MT/s.

## 1. Mapping-table size: the indirection unit (IU) drives everything

| IU | Entries per FPGA (12 TB) | Entry size | L2P per FPGA | Card total | At 80 TB (20 TB/FPGA) |
| --- | --- | --- | --- | --- | --- |
| 4 KiB | 2.9 G | 4 B | ~11.2 GiB | ~45 GiB | ~25 GiB/FPGA (needs 33-bit entries) |
| 16 KiB | 0.73 G | 4 B | ~2.8 GiB | ~11 GiB | ~4.7 GiB/FPGA |

**Recommendation: 16 KiB IU as the default, with 4 KiB as a firmware option at 48 TB.**

- KV-cache offload writes large, mostly sequential blocks (16 KiB to MiB), so a 16 KiB IU costs almost nothing there.
- Small random 4 KiB writes get read-modify-write. The write buffer coalesces adjacent 4 KiB writes to soften this.
- 80 TB only fits in DRAM with 16 KiB, so it keeps the growth path open without a DRAM respin.

## 2. DRAM population per FPGA

| Item | Size (16 KiB IU) |
| --- | --- |
| L2P table | ~2.8 GiB |
| Write buffer (sized by PLP, see section 4) | 64 MiB |
| FTL metadata: valid counts, block info, journal | ~0.5 GiB |
| Firmware, vector-engine scratch | ~0.5 GiB |
| **Needed** | **~4 GiB** |

**Board (v0.2):** 3 DDR5 x16 components per FPGA: 2 for 32-bit data, 1 for ECC. One x32+ECC interface in one IO96B bank.

Why it changed from 5 parts (x64+ECC):
- Agilex 5 E-Series Group A supports DDR5 components only up to x32+ECC per interface, and one interface per IO96B bank.
- The B32A has 4 IO96 banks (384 HSIO pins). NAND needs ~252 HSIO pins at 1.2 V (12 channels x ~21). One bank for DDR5 leaves 3 banks (288 pins) for NAND. A second DDR5 interface would cut NAND to 8-9 channels.

Capacity with 32 Gb parts: 8 GiB data per FPGA, 32 GiB per card. That's enough for:
- 16 KiB IU at 48 TB (~4 GiB needed), and
- 16 KiB IU at 80 TB (~5.7 GiB needed).

What we lose:
- The 4 KiB IU option at 48 TB (~11.2 GiB) no longer fits. 16 KiB IU becomes the only mode.
- 16 Gb parts are no longer a safe fallback: 4 GiB per FPGA just covers the 48 TB need with no margin. **32 Gb x16 parts are now required** (SC2).
- BOM: 12 DDR5 parts per card instead of 20.

## 3. Bandwidth check (tighter at x32)

| Traffic per FPGA | Rate |
| --- | --- |
| Write buffer in + out (4 GB/s writes) | ~8 GB/s |
| L2P lookups at ~6.3 M IOPS per FPGA (P2 stage 3) x 64 B | ~0.4 GB/s |
| Reads | Cut-through NAND → ECC → PCIe in on-chip SRAM, no DRAM |
| **Total need** | **~8.4 GB/s** |
| DDR5-3600 x32 peak | 14.4 GB/s; ~10 GB/s at ~70% efficiency |

Headroom drops from ~3x to **~1.2x**. That's enough at the 16 GB/s card write target, but it is now a watch item:
- Measure DDR5 efficiency for this traffic mix on the dev kit (or in the EMIF simulation model) before rev A.
- If it falls short, the write path can stage part of each write in on-chip SRAM and send it straight to NAND, which halves the DRAM traffic for that part.

## 4. Power-loss protection sets the write buffer size

The write buffer must be flushed to NAND on power loss. 64 MiB per FPGA at 4 GB/s takes about 16 ms. Adding program-latency tail and journal commit gives about 25 ms.

The L2P table itself is not flushed. It is rebuilt from periodic checkpoints plus the journal of changes. This keeps PLP energy small; S7 sizes it at ~6 J for the card.

## 5. Open items

1. Confirm the 16 KiB IU default against your target workloads. Anything heavy on small random writes would argue for 4 KiB.
2. 32 Gb DDR5 x16 availability (SC2). Now required, not optional.
3. Agilex 5 EMIF: confirm x32+ECC with 3 x16 components (or 2 x16 + 1 x8 for ECC) and the DDR5-3600 rating for this topology (EMIF user guide).
4. DDR5 efficiency for the write-buffer traffic mix (section 3).
