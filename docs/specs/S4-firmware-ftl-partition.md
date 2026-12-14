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

### Measured write amplification (R4 FTL, Dec 12, updated)

From `fw/ftl` (`make test`), at ~10% OP and steady state, with 16 KiB units. The superblock count matters, so two scales are shown. The real device has ~14,600 superblocks per FPGA; the 8,192-superblock run is the closer stand-in.

| Workload | 2,048 superblocks, greedy | 8,192 superblocks, greedy | 8,192 superblocks, 3 streams + cost-benefit | P/E for 1 DWPD x 5 yrs (best case) |
| --- | --- | --- | --- | --- |
| Sequential / KV-cache log | 1.00 | 1.00 | 1.00 | ~1,660 |
| 80/20 hot/cold random | 5.54 | 4.52 | 3.91 | ~6,500 |
| Uniform random | 5.28 | 4.47 | 4.47 | ~7,400 |
| Uniform random at 28% OP | 2.36 | — | — | ~3,900 |

**Finding (correcting my earlier estimate):** hot/cold stream separation with cost-benefit GC cuts 80/20 WA by ~13-15%. That's not the 2-3x drop I first expected. So for small random writes on 3,000 P/E TLC, 1 DWPD for 5 years isn't reachable at 10% OP. Options:
1. **Chosen Dec 12:** rate the card 1 DWPD for KV-cache / log-structured / large-block writes, and ~0.4 DWPD for random 16 KiB writes.
2. Offer a random-write SKU at ~28% OP (~41 TB usable). Its WA ~2.4 still needs ~3,900 P/E, i.e. higher-endurance TLC.
3. Keep the firmware gains anyway: 3 streams + cost-benefit GC are now in the FTL, and cost nothing for KV-cache.

Memory note: per-unit last-write stamps add ~2.7 GiB per FPGA as 32-bit values. Use 16-bit epochs in firmware (~1.4 GiB), or keep the reverse map in NAND page metadata.

## 5. Open items

1. ~~Endurance strategy~~ Resolved: 1 DWPD for 5 years, TLC, ≥3,000 P/E.
2. HPS SoC variant vs Nios V (section 1).
3. RAIN in v1: accept the capacity hit or use the extra banks.
4. ~~Workload spec for the endurance rating~~ Decided Dec 12: 1 DWPD for KV-cache / large-block, ~0.4 DWPD random.

## Slice GC firmware (fw/gc), Dec 14, 2026

`fw/gc/slice_gc.c` is the garbage collector that runs on each slice's HPS. It drives `slice_top`'s firmware ports:
- free-block queues;
- the host allocation mask;
- page copy and block erase;
- the map events.

Policy:
- greedy victim;
- one reserve block per die;
- GC on a die when its queued free blocks drop to 1, with the die masked from host writes while it's collected.

It is a step machine with no dynamic memory, so the same code runs on the HPS and in tests.

Verification:
- **Host test** (`make -C fw/gc test`): a C model of the slice allocator under random overwrites. It checks the firmware's counts after every step and that a block is never erased while it holds a valid page.
- **RTL test** (`test_slice_top.py::sustained_random_overwrite_with_gc`): the firmware is called through ctypes and drives the actual RTL. Every read matches the shadow copy, including a copy that loses a race with a host rewrite.

Write amplification, uniform random overwrites (host test). fw/ftl uses superblocks across dies, from `fw/ftl/tools/wa_point` at the same geometry:

| Geometry, spare | slice_gc (per-die blocks) | fw/ftl (superblocks) |
| --- | --- | --- |
| 8 dies x 64 blocks x 16 pages, 60% | 1.57 | 1.66 |
| same, 45% | 1.86 | 2.00 |
| same, 20% | 3.48 | 4.09 |
| 2 dies x 8 x 4 (the RTL test's), 100% | 2.25 (Python model 2.25) | n/a |

Per-die blocks are finer-grained GC victims than superblocks, so write amplification is 5-15% lower at the same spare space. The cost is more firmware bookkeeping per die.
