# S7 Power tree and budget

Status: DRAFT v0.1, Dec 11, 2026; Dec 19 updates: DRAM row (12 parts), PLP bank now 28 x 470 µF (S13 addendum). Estimates until vendor tools/datasheets confirm: Quartus Power and Thermal Calculator (free) for the FPGAs; vendor data for NAND, DRAM and switch. Dec 22: PLP bank 20 caps + 90 W flush cap (see end).

## 1. Power budget

| Load | Prototype (4x Agilex 5, ~30 GB/s) | Production SoC (>112 GB/s) |
| --- | --- | --- |
| Controller(s) | 4 x ~15 W = 60 W | 60-90 W |
| PCIe switch | ~20 W | none (single SoC) |
| NAND, 384 dies + I/O | 25-40 W | 60-80 W |
| DRAM, 12 DDR5 parts (x32+ECC per FPGA, Dec 19; was 20) | 5-6 W | 7-9 W |
| Vector engine | Inside FPGA (counted above) | 30-50 W |
| MCU, clocks, sensors, fans-off | ~5 W | ~5 W |
| **Subtotal** | **~120-135 W** | **~170-240 W** |
| After ~88-90% VR efficiency | **~135-155 W** | **~190-265 W** |

Takeaways:
- The prototype sits at the low end of the 150-250 W envelope.
- **Production is near or over 250 W at the high end.** The vector engine and NAND power at full rate are the levers. Flagged for the SoC power target.

## 2. Input stage

- 12 V from two sources:
  - Slot: 5.5 A, 66 W.
  - One 12V-2x6 auxiliary connector at the card's back end. Covers 250 W with margin.
- 3.3 V slot rail (9.9 W) feeds only standby/management.
- Hot-swap / eFuse on each 12 V input: inrush limit per CEM, overcurrent, reverse-current blocking, PMBus current telemetry.
- 12 V is distributed along the card as a bus on 2-3 oz inner planes, split per slice.

## 3. Rails

Per slice (x4):

| Rail | Use | Est. current |
| --- | --- | --- |
| ~0.8 V core | FPGA core | 12-20 A |
| Transceiver rails (~1.0-1.1 V) | FPGA PCIe | 2-3 A |
| 1.2 V | NAND VCCQ + FPGA HSIO | 3-5 A |
| 1.8 V | FPGA aux, DDR5 VPP | 1-2 A |
| 1.1 V | DDR5 VDD/VDDQ (3 parts) | 2-3 A |
| 2.5 V or 3.3 V (vendor) | NAND VCC | 3-5 A peaks during program |

Common:

| Rail | Use |
| --- | --- |
| Switch core (~0.8-0.9 V) | ~20 A, plus switch analog rails |
| 3.3 V standby | MCU, QSPI config flash, sensors, clocks |

**Correction to P0.3:** with Agilex 5 (vs. a large FPGA), each slice's core regulator is ~12-20 A, not 30-40 A. That frees area on each slice.

## 4. Sequencing and control

- A PMBus sequencer/monitor is managed by the board MCU. It handles power-up order per the Agilex 5, DDR5 and NAND datasheets, power-good chaining, and fault shutdown.
- Each slice's rails come up together; slices can be staggered to limit inrush.
- Telemetry (voltage, current, temperature per rail) is exposed via SMBus/NVMe-MI (S8).

## 5. Power-loss protection (PLP)

| Item | Value |
| --- | --- |
| Flush window | ~25 ms (S5: 64 MiB write buffer per FPGA + journal) |
| Card power during flush (host link and compute shed) | ~120 W |
| Energy needed | ~3 J; **design for 6 J** (2x margin) |
| Storage | Boost to ~35 V, ½C(35² − 12²) = 6 J → C ≈ 11 mF |
| Parts | ~24 x 470 µF 35 V polymer aluminum caps, ~2,400 mm² (matches the P0.3 area budget) |

- Controller: a small boost charger (ADI LTC3643 class, to 40 V) charges the bank; a separate high-current synchronous buck (TI LM5146 class) discharges it into the 12 V bus on input loss. The flush draws ~6-10 A at 12 V, beyond what an all-in-one backup controller like the LTC3643 can deliver. Cap health is checked periodically (ESR/capacitance).
- Power-fail detect: comparator on 12 V input. The MCU interrupts all 4 FPGAs to flush.

## 6. Open items

1. FPGA power from the Quartus Power and Thermal Calculator, once RTL sizing exists (after R2/R3).
2. NAND vendor VCC (2.5 vs 3.3 V) and current profile, after the NDA (SC5).
3. Production power target vs 250 W: decide whether the vector engine gets its own power cap.
4. PLP confirmed in scope for the prototype (open decision in P0.1).

## Dec 22 update: bank reduced to 20 caps (Mike's decision)

The bank is 20 x 470 µF (CPLP1 and CPLP2, 10 each; CPLP3 and CPLP4 removed) and the MCU/firmware caps flush power at 90 W after power fail. SPICE (`sim/spice/plp_sweep.py`, then the full deck set):

| Caps | 90 W flush, 30 V EOL | 120 W flush, 30 V EOL |
| --- | --- | --- |
| 16 | 26.6 ms (1.06x) | 19.9 ms (0.80x) |
| 18 | 29.8 ms (1.19x) | 22.4 ms (0.89x) |
| **20** | **33.0 ms (1.32x, pass)** | 24.8 ms (0.99x, fail) |
| 22 | 36.3 ms (1.45x) | 27.2 ms (1.09x) |

20 is the smallest bank that passes the 1.2x rule. The flush cap is therefore required, not optional: firmware must hold the four slices to about 22 W each during the flush. Other cases: 35 V 43.0 ms, 30 V derated 30.9 ms; recharge to 95 % of 30 V in 0.37 s; stored energy at EOL 3.4 J. IR drop, the 8 rails and the thermal results are unchanged (the caps are not heat sources).
