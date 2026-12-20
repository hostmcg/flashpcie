# P1 PCBA placement package (rev A, prototype)

Status: DRAFT v0.1, Dec 12, 2026. **Rev A. Placement, bands and the thermal map are superseded by S13 (rev B, Dec 18) and its Dec 19 addendum.** Sections 4.1-4.3 (pin-out, switch port map, FPGA pin plan) still apply.
- Placement source: `hw/kicad/placement.py` → `placement.json` → `make_board.py` builds the KiCad board.
- Drawings: `hw/kicad/placement-top.svg` and `placement-bottom.svg`.
- Blocks are courtyard-sized placeholders until vendor footprints arrive. Sizes marked (est) are estimates.

## 1. Coordinates and zones

- Origin at the top-left corner, bracket end; x runs toward the tail, y down toward the gold fingers. Board 312 x 111.15 mm.
- Airflow: tail (x = 312) to bracket (x = 0).

| Zone | x (mm) | Contents |
| --- | --- | --- |
| Bracket | 0-15 | RJ45 1GbE management, USB-C debug, status LEDs (QSFP28 dropped Dec 12) |
| Management + switch | 15-58 | PCIe switch, MCU, sequencer, clocks, switch VRM, PLP charger/discharger, USB bridge, slot hot-swap, 4 PLP caps, 2x MCIO 8i on top edge |
| Slice 0-3 | 58-306, 62 mm each | Identical: FPGA, VRMs, 3x DDR5 (x32+ECC since Dec 19), PLP caps (top); 6 NAND packages (bottom); MCIO 4i on top edge |
| Tail | 306-312 | Clearance |

## 2. One slice (repeat x4, route once, replicate)

| Band (y, mm) | Top side | Bottom side |
| --- | --- | --- |
| 0-9 | MCIO 4i expansion (x+44), slice LED | — |
| 5-19 | — | NAND row A: 3 x 16-die packages (channels 0-5) |
| 10-22 | Core VRM, 2x LTM4686, small bucks | (under VRMs: NAND row A) |
| 26-62 | Agilex 5 B32A at x+15..47, y 28-60; QSPI and temp sensor at left; test points at right | FPGA decoupling keepout, 36 x 36 mm |
| 66-79 | 3x DDR5 (was 5) in a row facing the FPGA's memory bank | DDR5 decoupling |
| 84-98 | PLP caps (slice 3: 12 V aux hot-swap + caps) | NAND row B: 3 x 16-die packages (channels 6-11) |

**Decided Dec 12: 16-die NAND packages, 6 per slice (24 per card).** Forty-eight 8-die packages won't fit around the FPGA's back-side decoupling keepout. 2 Tb dies in the same footprints reach ~105 TB raw, so no separate "extra bank" footprints are needed. This becomes a selection rule for SC5.

## 3. Power and thermal map (prototype estimate)

| Zone | Power | Main loads |
| --- | --- | --- |
| Slice (each) | ~29.7 W | FPGA 15 W, NAND 8.4 W, VRM losses 4.3 W, DDR5 2 W |
| Management + switch | ~34.1 W | Switch ~28 W (est, 72-lane), VRM/PLP/MCU ~6 W |
| **Card** | **~153 W** | Within the 150-250 W envelope (S7) |

Air temperature along the card at 18 CFM (~380 LFM), with 35 °C inlet:

| Zone, in airflow order | Air in | Air out | Hottest part (estimate) |
| --- | --- | --- | --- |
| Slice 3 | 35.0 °C | 38.0 °C | FPGA Tj ~62 °C |
| Slice 2 | 38.0 | 40.9 | FPGA Tj ~65 °C |
| Slice 1 | 40.9 | 43.8 | FPGA Tj ~68 °C |
| Slice 0 | 43.8 | 46.7 | FPGA Tj ~71 °C |
| Switch zone | 46.7 | 50.0 | Switch Tj ~81 °C |

- Assumes about 1.8 °C/W junction-to-air for each FPGA with its heatsink, and 1.2 °C/W for the switch.
- NAND on the bottom side conducts through thermal pads to the backplate. Expected case temperature is ≤ 62 °C, under the ~70 °C retention limit.
- Highest power density: the switch, ~2.3 W/cm² over its package. Give it the tallest fin stack.
- CFD after placement freezes (S9).

## 4. Pin-out

### 4.1 PCIe edge connector (standard CEM x16; full lane table from the CEM spec)

| Function | Pins | Use on this card |
| --- | --- | --- |
| +12 V | A2, A3, B1, B2, B3 | Through U27 hot-swap to the 12 V bus (≤ 66 W) |
| +3.3 V | A9, A10, B8 | Management, sensors, clocks |
| 3.3 Vaux | B10 | MCU standby, so FPGA configuration can start before the host boots (S8) |
| PERST# | A11 | To switch and MCU |
| REFCLK+/- | A13 / A14 | To switch; fanned out to slices |
| SMBCLK / SMBDAT | B5 / B6 | MCU, NVMe-MI basic management |
| WAKE# | B11 | MCU (optional) |
| PRSNT1# / PRSNT2# | A1 / B81 | x16 presence strap |
| JTAG | A5-A8, B9 | Not connected; card JTAG is on the debug header |
| Lanes | PET0± at B14/B15, PER0± at A16/A17, and so on per CEM | To switch upstream port; lane reversal allowed |

### 4.2 Switch port map (PEX89072, 72 lanes, decided Dec 12)

| Port | Width | Goes to | Stage 0 use |
| --- | --- | --- | --- |
| Upstream A | x16 | Edge connector | Gen5 host link |
| Downstream 0-3 | x8 each | Slice 0-3 FPGA | x4 active (Agilex 5 Gen4 x4); all 8 lanes routed for later stages |
| Upstream B / downstream | x16 | 2x MCIO 8i (J20/J21) | Second host link or external expansion (DNP connectors) |
| Spare | x8 | Unrouted | — |

Why 72 lanes: 48 lanes (PEX89048) can't carry x8 per slice and the second x16 at the same time. Cost: a larger package and a few more watts (BOM updated).

### 4.3 FPGA pin plan per slice (Agilex 5 065A, B32A; verify against Altera's pin-out file)

| Function | Pins (approx.) | Bank type | Faces |
| --- | --- | --- | --- |
| NAND ch 0-5 | ~126 | HSIO, 1.2 V | Top edge, toward NAND row A |
| NAND ch 6-11 | ~126 | HSIO, 1.2 V | Bottom edge, toward NAND row B |
| DDR5 x32 + ECC (Dec 19; x72 is not supported on E-Series) | one IO96B bank, 96 | HSIO + hard memory controller | Bottom edge, toward the DDR5 row |
| PCIe x8 (2x x4) to switch | 8 transceiver pairs + refclk | GTS transceivers | Left edge, toward the switch |
| Expansion x4 (MCIO 4i) | 4 transceiver pairs | GTS | Right/top, toward J3x |
| MCU link (I2C, IRQ, reset), LEDs | ~16 | HVIO, 3.3 V | Any |
| Config (QSPI, JTAG, nCONFIG/status) | SDM pins | SDM | Left |
| HPS UART console | 2 | HPS | To USB bridge via mux |

- **Total ≈ 390 of 504 user I/O, about 77%.** That's tight but fits.
- **Risk:** HSIO bank count and placement on B32A must hold 1.2 V NAND (~252 pins) plus DDR5. If the banks don't line up, the fallback is 10 NAND channels per FPGA. That's still ~8.5 GB/s at 1000 MT/s, above the 7.4 GB/s link.
- **Placement alignment rule:** rotate the FPGA (0/90/180/270°) so its HSIO banks face the NAND rows and the DDR5 row, and its transceiver side faces the switch. All four slices use the same rotation.

### 4.4 Off-PCIe interfaces (expansion and debug)

| Ref | Location | Interface | Use |
| --- | --- | --- | --- |
| J11 | Bracket | RJ45 1GbE (MCU MAC) | Out-of-band management: telemetry, firmware load, logs |
| J12 | Bracket | USB-C (FT4232H) | JTAG chain + MCU UART + muxed FPGA consoles |
| J20/J21 | Top edge | 2x MCIO 8i = x16 from switch | Second host link (R-HOST-2) or cabled expansion |
| J30-J33 | Top edge, per slice | MCIO 4i, 4 FPGA transceivers | Slice-to-slice or card-to-card peer link, CXL experiments, test |
| J22 | Top, mgmt zone | 2x10 debug header | JTAG, UARTs, MCU SWD, PMBus, power-fail line |
| J1 | Top edge, slice 3 | 12V-2x6 | Auxiliary power |
| TP0 | Slice 0 | NAND channel test points | Logic analyzer for NAND interface bring-up |

All expansion connectors are DNP by default. Populate per experiment.

## 5. Gen4 → Gen6 path

| Stage | Hardware | Host link | Card read BW | Board | Tools |
| --- | --- | --- | --- | --- | --- |
| 0 (rev A bring-up) | 4x Agilex 5, Gen4 x4 each | Gen5 x16 via switch | ~28-30 GB/s | Rev A | Free Quartus Pro |
| 1 | Same FPGAs, 2x Gen4 x4 endpoints each (8 lanes already routed) | Gen5 x16 | ~56 GB/s (host link limit) | Rev A, no respin | Free |
| 2 | Gen6 switch (Broadcom PEX90000 family) + Gen6 endpoints (AMD Versal Premium Gen 2), PAM4-grade stackup | Gen6 x16, + optional 2nd x16 | Link ~112 GB/s; NAND I/O on FPGA limits to ~80 GB/s | Rev B: new slice footprint, lower-loss material, retimers if needed | Paid Vivado |
| 3 | SoC (single controller, no switch) | Gen6 x16 (+ second x16) | ≥112 GB/s committed, ~224 GB/s with 2 links | Production board | ASIC flow |

Notes:
- Agilex 7 (Gen5) gives no gain over stage 1, since the Gen5 x16 host link is already full at ~56 GB/s. **Skip it.** Go from stage 1 straight to stage 2.
- Whether stage 1 works depends on Agilex 5 supporting two independent x4 endpoints. That's to be verified on the dev kit (R1).
- What rev A does now to protect the path:
  - x8 routed per slice.
  - Short, clean upstream lanes.
  - The MCIO x16 footprint.
  - Gen5-grade low-loss material.
  - The floorplan reused for rev B.

## 6. Decisions and open items

Decided Dec 12:
- Switch: PEX89072 (72 lanes).
- NAND: 16-die packages, 6 per slice.
- QSFP28: dropped.

Still open:
1. Agilex 5 B32A pin-out: confirm HSIO bank count and sides.
2. NAND package: 16-die BGA, 14 x 18 mm class (SC5 selection rule).
3. Exact CEM outline and finger geometry (PCI-SIG drawing).
