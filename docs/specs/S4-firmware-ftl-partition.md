# S4 Firmware / FTL partition spec (prototype)

Status: DRAFT v0.1, Dec 11, 2026. One FTL instance per FPGA: 12 channels x 8 dies = 96 dies, 12 TB user.

## 1. Where firmware runs

| Option | Cores | License | Note |
| --- | --- | --- | --- |
| **A. Agilex 5 SoC variant (HPS)** | 2x Cortex-A76 + 2x Cortex-A55 | Free (part of device) | Recommended. Hard cores, no fabric cost. Bare metal or Zephyr on A55s for the FTL; A76 for management/GC. |
| B. Agilex 5 FPGA-only + Nios V soft cores | 2-4x Nios V/g | Auto-fetched no-cost license | Fallback if the SoC variant costs too much or doesn't fit the package plan. |

Choosing the SoC variant changes the part number in SC1. The board and pins are otherwise the same.

## 2. Hardware fast path vs firmware

The goal is to keep firmware out of the per-I/O path so IOPS aren't limited by the cores.

| Function | Hardware (RTL) | Firmware |
| --- | --- | --- |
| Host read: L2P lookup, NAND op, ECC, DMA, CQE | ✔ fully in HW | — |
| Host write: buffer in DRAM, CQE once PLP-safe | ✔ | — |
| Stripe builder: writes buffered data to open superblocks | ✔ | Picks open superblocks |
| L2P update on write | ✔ | Batched notification |
| Admin commands, Identify, SMART logs | — | ✔ |
| Block allocation, superblock open/close | — | ✔ |
| Garbage collection policy | Data mover (copy via DRAM) in HW | ✔ victim selection |
| Wear leveling, bad-block management | — | ✔ |
| Read-disturb / retention scrub | HW scan engine | ✔ scheduling |
| Read-retry policy (vendor tables) | Sequencer microcode (S3) | ✔ table selection |
| Journal + L2P checkpoints, power-loss flush | ✔ flush engine | ✔ orchestration |
| TRIM (Dataset Management) | — | ✔ |

## 3. Data layout

- **Superblock:** one erase block from each of the 96 dies. Writes stripe across all 12 channels.
- **Mapping unit:** 16 KiB by default (S5).
- **Die-failure protection (v1):** XOR parity across channels within a superblock (RAIN), about 1/12 overhead if 1 parity per channel row.

**Correction to P0.1:** 1 Tb dies are 137.4 GB each, so 384 dies give **~52.8 TB raw**. At 48 TB user that's **~10% over-provisioning**, a healthy amount. With RAIN on, OP drops to about 1.6%, so RAIN needs either 44 TB user or the extra banks.

## 4. ⚠ Endurance: the biggest product risk found so far

KV-cache offload is write-heavy. At the full 16 GB/s write rate:

| Item | Value |
| --- | --- |
| Writes per day at 16 GB/s, 24/7 | ~1.38 PB |
| Drive writes per day (48 TB) | ~29 DWPD |
| TLC endurance (typical enterprise, ~3,000 P/E, to confirm under NDA) | ~132 PB total at 1.2 WA |
| **Time to wear-out at full-rate writes** | **~3 months** |

Typical enterprise TLC is rated around 1-3 DWPD. Options:

1. **pSLC partition for KV-cache:** run part of the TLC as SLC. About 1/3 the capacity, roughly 10-20x the endurance. Example: 16 TB pSLC hot tier plus 32 TB TLC capacity tier.
2. **Workload duty-cycle assumption:** 16 GB/s is the peak, not the average. Need the expected average write rate.
3. **Rate-limit writes by wear budget:** firmware throttle with SMART reporting.
4. **Higher-endurance NAND** (enterprise TLC bins, or SLC/MLC for a hot tier).

This needs your input: what's the expected average write rate and service life? It may change the NAND choice (SC5), the capacity story, and the PR brief.

### Resolution (Dec 11): 1 DWPD

Mike set the endurance target at **1 drive write per day**. Service life: **5 years** (confirmed Dec 11).

| Item | Value |
| --- | --- |
| Average write rate | ~0.56 GB/s (3.5% of the 16 GB/s peak) |
| Written over 5 years | ~87.6 PB |
| NAND P/E needed at WA 1.2 / 1.5 / 2.0 | ~2,000 / ~2,500 / ~3,300 |
| Life at 3,000 P/E, WA 1.2 | ~7.5 years |

Consequences:
- **No pSLC tier is needed.** Plain TLC meets 1 DWPD.
- 16 GB/s stays a burst rate; firmware tracks the wear budget and reports it via SMART.
- NAND selection (SC5) requires **≥3,000 P/E at the vendor's retention spec**, which covers write amplification up to ~1.8.
- FP8/LZ4 (S6) and TRIM add margin by cutting bytes written.

### Measured write amplification (R4 FTL skeleton, Dec 12)

Greedy GC, 16 KiB units, ~10% OP, steady state (`fw/ftl`, `make test`):

| Workload | WA | P/E needed for 1 DWPD x 5 yrs |
| --- | --- | --- |
| Sequential overwrite | 1.00 | ~1,660 |
| KV-cache log (write chunks, trim oldest) | 1.00 | ~1,660 |
| 80/20 hot/cold random, no stream separation | 6.60 | ~11,000 |
| Uniform random | 6.30 | ~10,500 |
| Uniform random at 28% OP | 2.52 | ~4,200 |

**Finding:** 1 DWPD for 5 years holds for KV-cache and other log-structured or large-block writes. It does **not** hold for small random overwrites at 10% OP on 3,000 P/E TLC. Options:
1. Specify 1 DWPD for sequential / large-block workloads, with a lower rating for random ones.
2. Add hot/cold stream separation to the FTL. That's the next R4 step, and it typically cuts 80/20 WA to ~2-3.
3. Raise OP for random-write SKUs. 28% OP gets WA to 2.5, at ~41 TB usable.

## 5. Open items

1. ~~Endurance strategy~~ Resolved: 1 DWPD for 5 years, TLC, ≥3,000 P/E.
2. HPS SoC variant vs Nios V (section 1).
3. RAIN in v1: accept the capacity hit or use the extra banks.
4. Workload spec for the endurance rating: KV-cache only, or general random writes too (see measured WA).
