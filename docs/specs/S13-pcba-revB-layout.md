# S13 PCBA rev B: thermal placement, JLCPCB rules, power pours, routing constraints

**Created by Manish Gajjar and Claude, 2026-12-18.** Status: DRAFT v0.1. Follows S12.

**Decisions taken on 2026-12-18:**
- Routing waits for the ball maps.
- JLCPCB FR-4 is for the **prototype only**.
- Routing style is Manhattan with 45° chamfered corners.
- Cooling is designed for server airflow, running from the card tail to the bracket.

| Output | File |
|---|---|
| Placement rev B (rev A kept) | `hw/kicad/placement.py`, `placement.json`, `placement_revA.*` |
| Board: 14 layers, stackup, pours, holes, fingers, net classes, rules | `hw/kicad/make_board.py` → `flash-card.kicad_pcb/.kicad_pro/.kicad_dru` |
| Pour plan (one source for the board and the IR solver) | `hw/kicad/pours.py` |
| JLCPCB order + stackup + impedances | `hw/jlcpcb/fab-spec.toml` |
| Routing gate (Manhattan, side by side, equal length) | `hw/kicad/check_routing.py` |
| Thermal model + study | `sim/thermal/thermal.py`, `run.sh`, `results/` |
| DC IR drop on the pours | `sim/pdn/ir_drop.py`, `results/ir_drop.json` |
| Pictures | `hw/kicad/renders/placement_revB.png`, `power_layers_revB.png`, `sim/thermal/results/*.png` |

## 1. Thermal placement

**Model** (`sim/thermal/thermal.py`). It is a compact model for comparing floorplans, not sign-off CFD.
- **Grid:** 2 mm.
- **PCB:** in-plane conduction from 0.43 mm of copper.
- **Air:** top-side air advected from the tail at 18 CFM (S9, 155 W). Fins along x keep the air in lanes; the lateral eddy diffusivity is cut to 5 % inside the fins.
- **Backplate:** an aluminium backplate on gap pads under the NAND, with 15 % of the airflow.
- **Heatsinks:** junction, case, heatsink and air networks on the FPGAs and the switch.

**What rev B changes:**
- Air enters at the tail and every part heats it. In rev A the 28 W switch sat in the FPGA lane, behind 60 W of FPGAs.
- Rev B keeps the four FPGAs in the upper lane (y 8–48). The lower lane (y 66–99) carries only the PLP bank and the hot-swaps, so the switch at its downstream end breathes nearly inlet air.
- Each slice's VRM column moved to the bracket side of its FPGA. The VRMs take the warm air and the FPGA heatsink gets the cool air.
- The switch core VRM is split into two stacked TPS546D24A phases (VR40 + VR42).
- The NAND rows (bottom side) moved under the DDR5 row and the PLP bank.
- The 12V-2x6 input stage (U28 hot-swap, U42 ORing) sits under J1, fed by a five-layer copper strip along the tail edge.

**Cooling package:**
- **Base:** heatsinks on the FPGAs and the switch only.
- **Full:** one heatsink per slice over the FPGA, its VRMs and its DDR5 (thermal pads), plus a switch heatsink over its VRMs and a finned backplate.

Worst part temperature, with margin to its limit in brackets:

| Case (35 °C inlet unless noted) | FPGA (100) | Switch (105, EST) | NAND case (70) | DDR5 case (85) | VRM (105) |
|---|---|---|---|---|---|
| Rev A, base | 84.8 (+15) | **113.1 (−8)** | 98.1 (−28) | 97.1 (−12) | 129.2 (−24) |
| Rev B, base | 85.2 (+15) | 99.4 (+6) | 94.6 (−25) | 95.4 (−10) | 116.6 (−12) |
| Rev A, full package | 68.4 (+32) | 90.3 (+15) | 70.3 (−0.3) | 71.0 (+14) | 108.4 (−3) |
| **Rev B, full package** | 71.1 (+29) | **84.1 (+21)** | **71.4 (−1.4)** | 71.8 (+13) | **91.1 (+14)** |
| Rev B, full, 45 °C inlet | 81.1 (+19) | 94.1 (+11) | 81.4 (−11) | 81.8 (+3) | 101.1 (+4) |
| Rev B, full, 25 % airflow under the card | 71.2 (+29) | 84.8 (+20) | 70.6 (−0.6) | 71.2 (+14) | 91.5 (+14) |
| Rev B, full, mixing ×0.3 / ×3 | 71.2 / 70.8 | 84.3 / 83.8 | 71.5 / 71.2 | 71.9 / 71.5 | 91.2 / 90.8 |

**Conclusions:**
1. Rev B with the full package is the best floorplan:
   - switch margin goes from +15 to +21 °C;
   - VRM margin goes from −3 to +14 °C;
   - FPGAs lose 3 °C but keep +29 °C.
   Lane mixing changes the results by less than 1 °C.
2. Without the full package, both revisions fail on NAND, DDR5 and VRMs. About 59 W has no heatsink: NAND 34 W, VRM losses 17 W, DDR5 8 W. Heatsinks on the FPGAs and switch alone cannot cool the card.
3. **NAND is the binding limit.** It reaches 71 °C at a 35 °C inlet and 81 °C at 45 °C, against a 70 °C case limit (typical; the vendor value is under NDA). The heat leaves through the backplate, and that path barely changes with more airflow. Decision for Mike:
   - **(a)** a NAND part rated to an 85 °C case (recommended);
   - **(b)** a backplate heat pipe to the main fin stack in production;
   - **(c)** firmware throttling of NAND program bandwidth on the TMP464 reading.

## 2. JLCPCB stackup and rules (`hw/jlcpcb/fab-spec.toml`)

**Stackup:** JLC141611-2313A, 14 layers, 1.58 mm finished, 1 oz outer and 1 oz inner, FR-4 TG170. 2 oz inner returns no 14-layer, 1.6 mm stackup on JLCPCB.

Layers:
- L1 top
- L2 GND
- L3/L4 signal (dual stripline)
- L5 GND
- **L6/L7 power**
- L8 GND
- **L9 power**
- L10 GND
- L11/L12 signal (dual stripline)
- L13 GND
- L14 bottom (NAND)

**Impedance**, from JLCPCB's own calculator on this stackup:

| Use | Layer / reference | Width / gap |
|---|---|---|
| PCIe 85 Ω diff | inner (L3 ref L2+L5) | 3.98 / 5.0 mil |
| PCIe 85 Ω diff | outer (L1 ref L2) | 5.2 / 5.0 mil |
| NAND 50 Ω SE | inner | 3.85 mil |
| DDR5 40 Ω SE | inner | 6.21 mil |
| DQS/CK/RE 80 Ω diff | inner | 4.64 / 5.0 mil |
| General 50 Ω SE | outer | 5.25 mil |

Referencing L3 to L2 and L4 instead (L4 solid) would need 2.82 mil for 85 Ω. That is under JLCPCB's 3.5 mil minimum, which is why the signal layers are paired as dual striplines.

**Rules (`flash-card.kicad_dru`, 242 rules):**
- JLCPCB limits:
  - 3.5 mil track and space;
  - 0.2/0.4 mm vias (POFV via-in-pad);
  - 0.1 mm annular ring, 0.25 mm hole to hole, 0.3 mm to the edge.
- Layer-specific widths and gaps for each net class.
- No arcs on high-speed nets.
- P/N uncoupled length ≤ 3 mm.
- Skew: 0.05 mm within each PCIe pair; 0.5 mm per PCIe link.
- **0.25 mm skew across every data and control net of the two channels of each NAND package** (24 groups).
- 0.25 mm per DDR5 byte; 0.5 mm for CA to CK.

**Not available at JLCPCB:**
- Back-drill: the Gen5 entry stays on L1, L11, L12 and L14 to keep stubs short.
- Low-loss laminate.

Production moves to a Megtron 6-class fab (S12 §7).

## 3. Power pours ("more copper, no droop")

Plane layers L6, L7 and L9 carry every rail as a solid pour from regulator to load, with 0.5 mm splits:
- **VCCL and the switch core** use two layers (L6 + L7) over the BGA.
- **The 12 V bus** is a 33 mm-wide strip along the lower lane (L6), with a drop per slice (L6 + L7).
- **The aux input** uses five layers along the tail edge.

**DC IR drop on these shapes** (`sim/pdn/ir_drop.py`; 0.5 mm cells, via-stitched layers, full load):

| Rail | Layers | Current | Worst drop | After remote sense | Budget | Copper loss |
|---|---|---|---|---|---|---|
| VCCL (each slice) | L6+L7 | 20 A | 9.5 mV | **0.6 mV** | 6 mV | 0.17 W |
| P0V8_SW | L6+L7 | 25 A | 5.4 mV | **0.6 mV** | 6 mV | 0.12 W |
| P1V1 | L6 | 4 A | 7.3 mV | — | 10 mV | 0.03 W |
| P1V2 | L7 | 5 A | 4.3 mV | — | 12 mV | 0.02 W |
| P2V5 | L9 | 5 A | 4.9 mV | — | 40 mV | 0.02 W |
| P1V0 / P1V8 | L9 | 3 / 2 A | 1.0 / 0.5 mV | — | 8 / 15 mV | <0.01 W |
| P12V_AUX bus | L6+L7 | 11.4 A | 27.6 mV | — | 120 mV | 0.23 W |
| P12V_AUX_IN strip | 5 layers | 11.5 A | 16.5 mV | — | 120 mV | 0.19 W |

**Feeding the extracted copper back into SPICE:**
- `tree.py` now reads `ir_drop.json`, so the SPICE rail decks use the extracted copper.
- The lower resistance removed damping. P1V0 rose to 13.3 mΩ at 3 MHz, against its 10 mΩ target.
- Adding 10 × 4.7 µF under the BGA on P1V0 and on P1V2 brings them to **7.8 and 6.4 mΩ**.
- All 8 rails pass their worst-case windows at the balls. Power-up and PLP results are unchanged from S12.

The split between rails *inside* each BGA is provisional until the ball maps arrive. The trunks are final for rev B.

## 4. Routing constraints for when routing starts

- **Style:** orthogonal runs; 45° corners chamfered with legs ≤ 0.5 mm; no arcs.
- **Layer directions:** L3/L11 horizontal, L4/L12 vertical. The dual-stripline pairs must cross at right angles, never run alongside each other.
- **P and N side by side** at the class gap the whole way, except ≤ 3 mm at the pins. Length-matching meanders go on the pair as a whole, in Manhattan steps.
- **Equal length:**
  - per NAND package: both channels, all data and control, ±0.25 mm;
  - per PCIe link: ±0.5 mm, with ±0.05 mm within each pair;
  - per DDR5 byte: ±0.25 mm.
- **Checking:** `check_routing.py` enforces all of this and exits non-zero on any violation. Its self-test caught diagonal runs, a pair running apart for 7.7 mm, and a 12 mm spread inside a package.

**Planning lengths** (placement Manhattan distance + 10 mm breakout; each slice is identical):

| NAND package | Row | Target length (all nets of both channels) |
|---|---|---|
| N0 / N1 / N2 | A (under DDR5) | 34 / 25 / 25 mm |
| N3 / N4 / N5 | B (under PLP bank) | 64 / 55 / 55 mm |

**PCIe loss estimates (prototype FR-4):**
- Switch to slice links (Gen4): about 60 mm (slice 0) to 250 mm (slice 3), roughly 9 dB at 8 GHz at the far end.
- Gen5 upstream (fingers to switch): ≤ 85 mm, roughly 5 dB at 16 GHz.
- Check both against the CEM 5.0 add-in-card budget once the switch package and pin-out are known.

## 5. DRC today

Zero clearance, short or hole errors. The remaining items are expected before footprints and routing:
- 82 pours have no pads on them yet;
- 77 finger pads are not yet tied to the planes (needs routing);
- placeholder silkscreen and fab text.

The edge-finger pads are placeholders. Before release, replace them with KiCad's `Connector_PCBEdge:BUS_PCIexpress_x16`, which has CEM positions and the key notch.

## 6. Open items

1. NAND temperature rating or extra cooling (§1).
2. Agilex 5 A5EC065A pin-out and B32A ball coordinates (public on docs.altera.com): download them to the lab folder.
3. PEX89072 and NAND ball maps (NDA).
4. CEM edge footprint and key notch.
5. Heatsink mounting-hole pattern from the chosen heatsink vendor (2 per FPGA, 2 per switch are placeholders).
6. Production fab and laminate.


## Addendum, Dec 19: DDR5 x32+ECC and the real switch package

**Decisions (Mike, Dec 19):**
- DDR5 is x32+ECC per FPGA: 3 x16 parts (2 data, 1 ECC), 32 Gb. 12 NAND channels are kept. Why: Agilex 5 E-Series Group A supports at most x32+ECC per interface, one per IO96B bank (S5 v0.2).
- Stay on the Broadcom PEX89072 until Microchip or Astera give clear data. Candidates on file: Microchip Switchtec PM50068 (Gen5, 68 lanes, x1-x16 bifurcation) and its Gen6 64-lane parts; Astera Scorpio PF50641L / PF60641L (64 lanes, 29 mm; port widths unpublished).

**Layout changes:**
- DDR5 row: 3 parts per slice, centred under the FPGA at x0+19.9 + 11.6 d. Refs U{6+5s+d}, d = 0-2; U{9,10}+5s are retired.
- Switch footprint corrected to 37.5 x 37.5 mm (Broadcom BC00-0445EN; rev B had assumed 35 mm), 29 W typ. U1 is now at (18.0, 55.75). Heatsink [15.75, 53.5, 42, 42].
- Switch heatsink holes moved: H1 at (19.5, 51.0), top-left; H2 at (58.25, 74.5), on the right edge between the switch and slice 0.
- P0V8_SW load and sense region shifted 2 mm to follow the package.
- P1V1 per slice: 3.0 A max (was 4.0 A).

**Results:**

| Check | Result |
| --- | --- |
| Placement | 119 items, 0 overlaps |
| IR drop | 27 rail instances pass; P0V8_SW 5.5 mV (0.6 mV at the sense point); P1V1 5.5 mV against 10 mV |
| SPICE | 8 rails pass; P1V1 Z 5.05 mΩ against a 14.7 mΩ target; PLP unchanged (case C still marginal) |
| Thermal, full package, 35 °C | FPGA 70.4, switch 84.8, NAND 71.3 (N3), DDR5 70.5, VRM 91.4 °C |
| Thermal, full package, 45 °C | NAND 81.3, switch 94.8, VRM 101.4 °C |
| KiCad DRC | 0 clearance, short or hole errors; expected items unchanged (82 isolated pours, 77 finger pads, silkscreen) |
| Schematic | 534 parts (was 550), KiCad netlist MATCH (2165 pins); BOM 135 lines, 1945 placements |

NAND temperature is still the binding limit; that decision is unchanged.

## Addendum 2, Dec 19: PLP margin and cooling options

**PLP bank 22 -> 28 caps (reversible):**
- The DDR5 change freed the lower lane of slices 2 and 3, which is also the coolest part of the card (the air inlet).
- CPLP3 grows from 2 to 6 caps (x0+25, 34 x 22 mm). The new CPLP4 (2 caps) sits at slice 3 x0+3. The PLP_BANK F.Cu pour is extended to slice 3.
- End-of-life hold-up rises from 27.2 ms (1.09x, marginal) to **34.5 ms (1.38x)** against the 25 ms flush window, without shedding flush power. Recharge to 95 % is 0.52 s (was 0.41 s).
- Cost: 6 polymer caps. The 90 W flush-shed option stays available in firmware as a second margin.

**Results after the change:** placement 120 items, 0 overlaps; IR drop 27 rail instances pass; SPICE 8 rails pass; DRC unchanged (0 clearance, short or hole errors); schematic 540 parts, KiCad netlist MATCH (2177 pins); BOM 135 lines, 1951 placements.

**Cooling options:** see S9 section 7. A bottom-air baffle, a 2 mm backplate, 0.5 mm 6 W/mK NAND pads and taller backplate fins bring NAND to 66.5 °C at 35 °C inlet. Nothing passive meets 70 °C at 45 °C inlet.

## Addendum 3, Dec 20: product name and rev C cooling

- **Product name:** Moonlight.
- **Thermal:** rev C cooling and the refined NAND package model (S9 section 8) keep NAND case at or below 70 °C up to 45 °C inlet (22 CFM). The placement is unchanged: moving or spreading the NAND rows was tested and gained nothing.
- **Mechanical work this creates:**
    - bottom duct;
    - copper ribbed backplate with standoffs on the existing mounting holes;
    - 0.5 mm pads.

## Dec 22 update: bank reduced to 20 caps (Mike's decision)

The bank is 20 x 470 µF (CPLP1 and CPLP2, 10 each; CPLP3 and CPLP4 removed) and the MCU/firmware caps flush power at 90 W after power fail. SPICE (`sim/spice/plp_sweep.py`, then the full deck set):

| Caps | 90 W flush, 30 V EOL | 120 W flush, 30 V EOL |
| --- | --- | --- |
| 16 | 26.6 ms (1.06x) | 19.9 ms (0.80x) |
| 18 | 29.8 ms (1.19x) | 22.4 ms (0.89x) |
| **20** | **33.0 ms (1.32x, pass)** | 24.8 ms (0.99x, fail) |
| 22 | 36.3 ms (1.45x) | 27.2 ms (1.09x) |

20 is the smallest bank that passes the 1.2x rule. The flush cap is therefore required, not optional: firmware must hold the four slices to about 22 W each during the flush. Other cases: 35 V 43.0 ms, 30 V derated 30.9 ms; recharge to 95 % of 30 V in 0.37 s; stored energy at EOL 3.4 J. IR drop, the 8 rails and the thermal results are unchanged (the caps are not heat sources).
