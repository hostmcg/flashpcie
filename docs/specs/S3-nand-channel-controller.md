# S3 NAND channel controller (prototype)

Status: DRAFT v0.1, Dec 11, 2026. 12 channels per Agilex 5 FPGA, 48 per card; TLC.

## 1. Key finding: the prototype doesn't need fast NAND I/O

Per FPGA, the host link carries about 7.4 GB/s (Gen4 x4). The NAND side only has to match that, plus the 10% margin, so about 8.1 GB/s:

| NAND I/O speed | Per channel (~85% eff.) | 12 channels | vs 8.1 GB/s need |
| --- | --- | --- | --- |
| 800 MT/s | 0.68 GB/s | 8.2 GB/s | Just meets |
| 1200 MT/s | 1.0 GB/s | 12.2 GB/s | 1.5x |
| 1600 MT/s | 1.36 GB/s | 16.3 GB/s | 2x |

**Plan:**

- Bring up at 800-1200 MT/s, where FPGA timing closure and PHY training are easy.
- Step to 1600+ only when the Gen5 upgrade (Agilex 7) needs it.
- The board is still routed to 4800 MT/s rules (R-NAND-2), so the layout is not the limit.

Die parallelism is not a constraint: 96 dies per FPGA, against about 6 needed at ~1.3 GB/s per die for reads, and about 30 for 4 GB/s of writes.

## 2. Pin budget per channel

| Signal | Pins |
| --- | --- |
| DQ[7:0] | 8 |
| DQS_t/c | 2 |
| RE_t/c | 2 |
| WE#, CLE, ALE, WP# | 4 |
| CE# (4 CE x 2 LUN = 8 dies) | 4 |
| R/B# (shared, open-drain) | 1 |
| **Total** | **~21** |

12 channels come to ~252 pins per FPGA, under the >500 GPIO of Agilex 5 E-Series, leaving room for DDR, QSPI and debug.

- VCCQ 1.2 V. NV-LPDDR4 (ONFI) or Toggle DDR, depending on the NAND vendor.
- **To verify:** Agilex 5 I/O standard compatibility with the chosen NAND interface's signaling and termination.

## 3. Architecture (per channel)

| Block | Function |
| --- | --- |
| `nand_phy_agx5` | Vendor-specific wrapper: DDR I/O, DQS-based capture, per-bit delay training, ZQ/VREF. Only piece that changes on port. |
| `nand_seq` | Microcoded sequencer. Op programs for read, program, erase, read status, get/set features, read parameter page, read retry. Microcode makes vendor differences (ONFI vs Toggle, per-vendor retry) a table change, not RTL. |
| `nand_timing` | Runtime-loaded timing registers (tWB, tR, tADL, etc.) from the ONFI parameter page or vendor table |
| `lun_queues` | One op queue per die (8 per channel). Interleaves ops so the bus stays busy while dies are in tR/tPROG. |
| `chan_fifo` | Data FIFOs, codeword-aligned to the ECC (I7) |
| `chan_stats` | Per-die busy time, retries, error counts for telemetry |

Supported ops:

- **v0:** reset, read ID, parameter page, page read, page program, block erase, status, get/set features.
- **v1:** multi-plane read/program, cache read, program/erase suspend-resume (read latency), read retry with vendor tables.

## 4. Op descriptor interface (from the scheduler, I7)

`{op, die, plane_mask, block, page, column, len, buf_id, priority, tag}`

The completion returns `{tag, status, ecc_corrected_bits, retry_count}`.

## 5. ECC

- TLC needs LDPC over its life, but fresh NAND on the prototype has a low raw bit error rate.
- **v0:** hard-decision LDPC (min-sum), our own RTL. Codeword 4 KiB plus parity, sized to the vendor's spare area.
- **v1:** soft-decision with read-retry assist, or licensed LDPC IP. This is the make/buy decision for C1.
- Throughput target: ≥8.1 GB/s decode per FPGA, about 4 decoder instances at 400 MHz (to size in synthesis).

## 6. Verification

- No vendor NAND model without the NDA (SC5), so we write a behavioral ONFI model in Python/cocotb. It covers timing checks, page registers, status/busy, and injected bit errors.
- Once the NDA lands, cross-check it against vendor timing.
- On the dev kit: one NAND package on an adapter or daughtercard for PHY training before the main board exists.

## 7. Open items

1. NAND vendor and interface, ONFI NV-LPDDR4 vs Toggle (SC5). This drives the PHY and microcode tables.
2. Agilex 5 I/O compatibility with NAND signaling (section 2).
3. Dev-kit NAND daughtercard for early PHY bring-up. Proposed as a small new PCBA task, to add to the plan if you agree.
