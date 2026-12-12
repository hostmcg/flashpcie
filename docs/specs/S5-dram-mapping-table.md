# S5 DRAM and mapping-table spec (prototype)

Status: DRAFT v0.1, Dec 11, 2026. Per FPGA: 12 TB of NAND (48 TB / 4). Agilex 5 E-Series supports DDR5 components at up to 3600 MT/s.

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

**Board:** 5 DDR5 x16 component sites per FPGA (64-bit data + side-band ECC), one channel. Populate 32 Gb parts: 16 GiB data per FPGA, 64 GiB per card. That's enough for:
- 4 KiB IU at 48 TB, or
- 16 KiB IU at 80 TB with lots of room.

Availability of 32 Gb DDR5 x16 components to be checked in SC2. Fallback: 16 Gb parts (8 GiB/FPGA), which still covers 16 KiB IU at 80 TB.

## 3. Bandwidth check (it's not the constraint)

| Traffic per FPGA | Rate |
| --- | --- |
| Write buffer in + out (4 GB/s writes) | ~8 GB/s |
| L2P lookups at ~1.8 M IOPS x 64 B | ~0.12 GB/s |
| Reads | Cut-through NAND → ECC → PCIe in on-chip SRAM, no DRAM |
| DDR5-3600 x64 peak | 28.8 GB/s (~3x headroom at ~70% efficiency) |

## 4. Power-loss protection sets the write buffer size

The write buffer must be flushed to NAND on power loss. 64 MiB per FPGA at 4 GB/s takes about 16 ms. Adding program-latency tail and journal commit gives about 25 ms.

The L2P table itself is not flushed. It is rebuilt from periodic checkpoints plus the journal of changes. This keeps PLP energy small; S7 sizes it at ~6 J for the card.

## 5. Open items

1. Confirm the 16 KiB IU default against your target workloads. Anything heavy on small random writes would argue for 4 KiB.
2. 32 Gb DDR5 x16 availability (SC2).
3. Agilex 5 DDR5 component topology limits, 5 devices per channel (EMIF user guide).
