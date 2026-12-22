# S12 Full PCB design plan, schematic, and power-network SPICE

**Created by Manish Gajjar and Claude, 2026-12-18.** Status: DRAFT v0.1.

**Inputs:**
- P1 placement (`hw/kicad/placement.json`)
- S7 power tree
- S8 clocks
- S11 feature control
- the review of `fpga-pcb-lab` on Mike's Mac

**Outputs:**
- `hw/power/tree.py`
- `hw/schematic/`
- `sim/spice/`

## 1. What we take from fpga-pcb(-lab)

The fpga-pcb board (Artix-7 M.2 dev card, Greg Diamos with Claude Code) is generated, not hand-drawn. The lab
folder on Mike's Mac adds read-only reviews and SPICE runs on top of it.

| fpga-pcb practice | How the flash card uses it |
|---|---|
| The schematic is a Python netlist (`tools/pcb/netlist.py`) built from the pin map, the vendor package file and `bom.csv`. Nothing is typed twice | `hw/schematic/netlist.py` is the schematic source. Rails, loads and capacitor banks come from `hw/power/tree.py` |
| KiCad 7 in a container (pcbnew Python) does placement, fanout and planes. A custom C++ PathFinder router runs 4 seeds; then pours, DRC and JLCPCB export | Same KiCad 7.0.11. `hw/kicad/placement.py` → `make_board.py` already does the floorplan. Real `.kicad_sch` sheets are generated so the design opens in KiCad, and are checked back against the source |
| ngspice-47 on R-L meshes extracted from the routed copper. Regulators are averaged models with datasheet numbers. Checks: DC drop, Z(f) at the balls, load step, power-up order, all judged against the vendor documents | ngspice on the power tree. The copper is lumped from the placement until the board is routed; it moves to extracted meshes after routing (step 9). Checks are judged against Agilex 5 821801/813161, the CEM spec and DDR5 |
| Each run gets a folder with `RUN.md`, inputs, outputs and the numbers. Repo changes are made on a worktree | This run is `fpga-pcb-lab/runs/2026-12-18-flash-card-schematic-spice/`, and the same files are in the flash-card repo |

## 2. Design flow (each step has a check that must pass)

| # | Step | Tool | Gate |
|---|---|---|---|
| 1 | Requirements, placement, power tree | `placement.py`, `tree.py` | No duplicate refs (fixed this run: VR10 and U34 were used twice) |
| 2 | Schematic source | `hw/schematic/netlist.py` | 0 unconnected pins, 0 single-pin nets, no duplicate refs |
| 3 | KiCad sheets | `kicad_sch.py` → `hw/schematic/kicad/*.kicad_sch` | `kicad-cli sch export netlist` matches the source pin for pin (`--check`) |
| 4 | Power SPICE (pre-layout) | `sim/spice/gen.py`, `run_all.sh`, `post.py` | Every rail inside its window at the balls; sequencing rules; PLP hold-up ≥ 1.2× the flush window |
| 5 | Pin-accurate symbols | Agilex 5 pin-out file; Broadcom and NAND (NDA); JEDEC DDR5 ballout; LTM4686 LGA map | Each functional symbol is replaced and step 3 still matches |
| 6 | Footprints + board netlist | KiCad libraries plus vendor CAD | Every part has a footprint; courtyard check against placement |
| 7 | Fanout, planes, routing | pcbnew Python + router (fpga-pcb `fastroute` or Freerouting). PCIe Gen5 and DDR5 are routed by hand or under constraints | KiCad DRC 0 errors, 0 unconnected |
| 8 | SI | PCIe Gen5 channel (S-params from the field solver), DDR5 timing budget, ONFI NV-DDR3 | Eye and insertion-loss limits per CEM 5.0 / JEDEC |
| 9 | Post-layout PDN SPICE | Mesh extraction as in the lab's `models/gen.py`, applied to the routed board | Same gates as step 4, using the real copper |
| 10 | Thermal (S9), DFM, fab outputs | Gerbers, IPC-356, BOM/CPL | Fab review: 14 layers, back-drill, via-in-pad |

## 3. Schematic structure

Nine sheets: the root plus eight sub-sheets. The four slice sheets are generated as flat copies with their own refs and net names (`*_S0..S3`). Nets that cross sheets are global labels.

| Sheet | Contents | Parts |
|---|---|---|
| `01_power_input` | 12V-2x6 J1; 2× LM25066I hot-swap (U27 slot, U28 aux) with sense resistors, FETs, timers, UV/OV and PGD dividers; TVS; LM5050-1 ORing (U42) on the aux path; TLV3012 PFAIL# comparator (10.78 V falling); TPS62933 management 3.3 V, ORed with slot 3.3 V (LM66100 ×2) | 57 |
| `02_plp` | LTC3643 bank charger (1 A input limit, CAP set to 29.8 V); 22 × 470 µF 35 V polymer bank; LM5146 backup buck (bank → P12V_AUX at 10.24 V, diode emulation, enabled when armed); charger off on PFAIL# | 55 |
| `03_mgmt` | UCD90320: 30 monitors, 31 PG inputs, 14 enables; STM32H5 MCU (PFAIL# fan-out, nCONFIG/CONF_DONE, aux SENSE0/1); Si5332; 100 MHz HCSL buffer; FT4232H; FRU EEPROM on 3.3 Vaux; RJ45, USB-C, debug header | 22 |
| `04_switch` | PCIe x16 edge (power and sideband pins numbered per CEM, lanes as buses); PEX89072; VR40 TPS546D24A 0.8 V and VR41 1.8 V; switch config flash; 2× MCIO 8i | 31 |
| `10..13_slice*` | Agilex 5 065A; VR{s}0 TPS546D24A VCCL with SmartVID PMBus from the SDM and remote sense at the VCCL sense balls; VR{s}1/2 LTM4686; VR{s}3 TPS62933; 5× DDR5 x16; 6× 16-die NAND; QSPI; TMP464; MCIO 4i; decoupling banks | 92 each |

Totals:
- 533 symbols; 1,872 placements once each capacitor bank is expanded to its parts;
- 518 nets.
- KiCad's exported netlist matches the source on all 2,177 connected pins.

**How far it goes.** Pin-accurate:
- LM25066I (SNVS824C);
- LM5146 (SNVSBV0A);
- LTC3643;
- TPS546D24A, except its PVIN/PGND/SW pin groups;
- the edge-finger power and sideband pins.

Functional, pins named and numbered by name; layout cannot start until they are replaced:
- Agilex 5 (needs the pin-out file);
- PEX89072 and NAND (NDA);
- DDR5 (JEDEC ballout);
- LTM4686 (LGA map);
- the small TI parts (TPS62933, LM5050-1, LM66100, TLV3012, UCD90320).

Interface bundles (a DDR5 channel, a NAND channel, QSPI) are one pin and one net each until then. Decoupling arrays are bank symbols whose `Qty` field comes from `tree.py`.

## 4. Board plan

**Stackup (plan; check with the fab):**
- 14 layers, 1.57 mm (the CEM edge thickness, so no stepped fingers), low-loss laminate (Megtron 6 / IT-988G class) for Gen5.
- **L1** components + PCIe/DDR breakout;
- **L2** GND;
- **L3** PCIe Gen5 stripline;
- **L4** GND;
- **L5** DDR5 / NAND;
- **L6** PWR: VCCL islands under each FPGA + P12V strip;
- **L7** GND;
- **L8** GND;
- **L9** PWR: 1.0/1.1/1.2/1.8/2.5 V islands + P12V strip;
- **L10** DDR5 / NAND;
- **L11** GND;
- **L12** NAND;
- **L13** GND;
- **L14** NAND packages + under-BGA decoupling.
- Back-drill the Gen5 vias.

**Power planes:**
- P12V_AUX runs as two 1 oz strips about 15 mm wide along the VRM band (L6 + L9). The bus DC drop from U28 to slice 0 is under 20 mV.
- VCCL is a solid island on L6 under each FPGA, extended to its VRM, plus part of L8. The lumped estimate is 2.8 mV copper drop at 20 A, and the remote sense removes it at the sense ball.

**Net classes:**

| Class | Rule |
|---|---|
| PCIe Gen5 | 85 Ω diff, length-matched within pairs, AC caps at the TX |
| DDR5 | 40 Ω SE / 80 Ω diff; byte-lane matching per the Agilex 5 EMIF guidelines |
| ONFI NV-DDR3 | 50 Ω SE, DQ/DQS matched per channel |
| Power | Width set by current, with a via count per amp: VCCL needs about 80 via pairs |

Placement stays as in P1. This run fixed duplicate reference designators:
- switch VRM → VR40;
- USB bridge → U40;
- QSPI → U50–U53;
- temperature sensors → U54–U57.

## 5. Power tree (`python3 hw/power/tree.py`)

| Rail | V | I typ / max | Group | Regulator | Tolerance at the balls | For load steps | Z target |
|---|---|---|---|---|---|---|---|
| VCCL | 0.80 (SmartVID 0.70-0.90) | 12 / 20 A | G1 | VR{s}0 TPS546D24A | ±3.0 % | 16 mV | 1.6 mΩ |
| P1V0 | 1.00 | 2 / 3 A | G1 | VR{s}2 LTM4686 ch1 | ±2.5 % | 15 mV | 10.0 mΩ |
| P1V8 | 1.80 | 1.2 / 2 A | G2A | VR{s}3 TPS62933 | ±2.5 % (VCCEHT_GTS) | 27 mV | 27.0 mΩ |
| P2V5 | 2.50 | 3 / 5 A | G2A | VR{s}1 LTM4686 ch0 | ±5 % (NAND VCC; vendor TBD) | 100 mV | 40.0 mΩ |
| P1V2 | 1.20 | 3 / 5 A | G2B | VR{s}1 LTM4686 ch1 | ±3.0 % | 24 mV | 9.6 mΩ |
| P1V1 | 1.10 | 2.5 / 4 A | G2B | VR{s}2 LTM4686 ch0 | ±3.0 % (DDR5 1.067-1.166 V) | 22 mV | 11.0 mΩ |
| P0V8_SW | 0.80 | 18 / 25 A | — | VR40 TPS546D24A | ±3.0 % (EST) | 16 mV | 1.3 mΩ |
| P1V8_SW | 1.80 | 1 / 2 A | — | VR41 TPS62933 | ±5 % (EST) | 72 mV | 72 mΩ |
| P3V3_MGMT | 3.30 | 0.8 / 2 A | — | U45 TPS62933 | ±5 % | 132 mV | 132 mΩ |

How the allowance is split: tolerance minus ±0.5 % VR accuracy minus ±0.5 % ripple = what is left for load steps. The step is 50 % of I_max.

**Sources:**
- Agilex 5 PCB guidelines Table 23/24 (821801);
- Power Management UG (813161);
- Device Data Sheet (813918);
- LM25066I SNVS824C;
- TPS546D24A SLUSDN0A;
- LTM4686;
- LTC3643;
- LM5146 SNVSBV0A;
- DDR5 module datasheets quoting JEDEC.

## 6. SPICE results (`sim/spice/results/`)

### 6.1 Rails at full load: DC, Z(f), 50 % load step (100 ns edges)

| Rail | Load | Copper drop (sensed out) | Z peak ≤ 20 MHz / target | Step droop | Ripple p-p | Worst case vs window | Verdict |
|---|---|---|---|---|---|---|---|
| VCCL | 20 A, 10 A step | 2.8 mV | 1.54 / 1.6 mΩ | 7.5 mV | 1.5 mV | 0.788-0.812 in 0.776-0.824 | pass |
| P1V0 | 3 A, 1.5 A step | 4.4 mV | 9.60 / 10.0 mΩ | 6.3 mV | 4.3 mV | 0.987-1.014 in 0.975-1.025 | pass |
| P1V8 | 2 A, 1 A step | 3.5 mV | 22.0 / 27.0 mΩ | 16.4 mV | 1.8 mV | 1.774-1.826 in 1.755-1.845 | pass |
| P2V5 | 5 A, 2.5 A step | 12.5 mV | 8.5 / 40.0 mΩ | 14.0 mV | 14.9 mV | 2.466-2.534 in 2.375-2.625 | pass |
| P1V2 | 5 A, 2.5 A step | 7.2 mV | 6.8 / 9.6 mΩ | 10.5 mV | 8.2 mV | 1.179-1.221 in 1.164-1.236 | pass |
| P1V1 | 4 A, 2 A step | 4.6 mV | 5.1 / 11.0 mΩ | 7.4 mV | 7.6 mV | 1.083-1.117 in 1.067-1.133 | pass |
| P0V8_SW | 25 A, 12.5 A step | 3.5 mV | 1.55 / 1.3 mΩ (over 16.8-20 MHz) | 9.6 mV | 1.5 mV | 0.786-0.814 in 0.776-0.824 | pass; Z watch item |
| P1V8_SW | 2 A, 1 A step | 3.5 mV | 55 / 72 mΩ | 41 mV | 1.8 mV | 1.749-1.851 in 1.710-1.890 | pass |

**Pass 1 vs pass 2.** Pass 1 used the first capacitor counts:
- **P1V0 failed:** 13.5 mΩ at 14-75 kHz, 15.4 mV droop and 14 mV ripple, giving 0.9725 V against a 0.975 V floor.
- P1V2 was over its target at 25-53 kHz.
- P0V8_SW was over its target at 2.5-20 MHz.

Pass 2 changes, now in `tree.py` and the schematic:
- 1× 470 µF polymer each on P1V0, P1V2 and P1V1;
- P1V0 100 µF parts from 2 to 4;
- 20 more 1 µF under VCCL;
- 40 × 4.7 µF + 20 × 1 µF under the switch.

### 6.2 12 V current sharing: why the slot gets its own domain

The slot is swept from 10.8 to 13.2 V (the CEM ±8 % window; the sweep runs 11.04 to 12.96 V) with the aux at 12.00 V, at 152 W total load.

| Topology | Slot current | Result |
|---|---|---|
| S7 as written: one bus, no ORing | −11.9 A (aux back-feeds the host slot) to +6.25 A (slot current limit) | **Fail.** The slot exceeds 5.5 A once it is above 11.94 V, and the LM25066I TIMER trips in 0.42 ms |
| S7 + ORing on both inputs | 0 A up to 11.8 V, then 6.25 A once the slot is above 11.95 V | **Fail** (over 5.5 A) |
| **Split (adopted):** the slot feeds only the switch domain | 2.4-2.8 A over the whole window | **Pass** |

### 6.3 Power-up (whole card, 4 slices × 6 rails, averaged models)

- **Inputs:**
  - Slot input peak is 1.55 A; it settles at 1.53 A.
  - Aux input settles at 12.1 A. Inrush is set by the gate dV/dt: 22 nF gives 1 V/ms.
  - Slot PG at 18.2 ms, aux PG at 24.9 ms (12 V valid at 6 ms).
- **Each slice:**
  - G2A starts 210 µs after the last G1 rail reaches 90 %; G2B starts 210 µs after G2A.
  - Ramps 0.86-0.95 ms, inside 0.2-100 ms.
  - All rails monotonic; overshoot ≤ 0.2 %.
  - First-to-last rail takes 3.1-3.4 ms, inside the 10 ms CvP limit.
  - DDR5 VPP comes before VDD, and NAND VCC before VCCQ.
- **Timing:** all rails are good **69 ms after 12 V is valid**. 39 ms of that is the LTM4686 turn-on time, which the sequencer waits out so the slice's ramps stay inside the CvP 10 ms limit. That leaves about 31 ms before PERST# (at ≥ 100 ms) for the FPGAs to begin configuration.

### 6.4 PLP hold-up after input loss (abrupt: 12 V → 0 in 50 µs)

| Case | Bank | Hold-up after PFAIL# (bus ≥ 9.0 V) | vs 25 ms flush window | Verdict |
|---|---|---|---|---|
| A: S7 as written | 35 V on 35 V parts, 10.3 mF | 47.2 ms | 1.89× | pass, but at 100 % of the cap rating |
| B: derated | 30 V (86 %) | 33.9 ms | 1.35× | pass |
| C: derated, end of life | 30 V, C −20 %, ESR ×2 | 27.2 ms | 1.09× | **marginal** |
| D: as C, flush shed to 90 W | 30 V, EOL | 36.3 ms | 1.45× | pass |

**Dec 19 update (28 caps, S13 addendum):** with CPLP3 grown to 6 caps and CPLP4 (2 caps) added in slice 3, the bank is 28 x 470 µF (13.2 mF). SPICE: A 59.9 ms, B 42.9 ms, **C 34.5 ms (1.38x, pass)**, D 46.0 ms. Recharge to 95 % of 30 V takes 0.52 s.

**PLP takeover and recharge:**
- PFAIL# asserts 9.5 µs after the input crosses 10.8 V.
- LM5146 holds the bus at 10.14 V minimum with no gap. Reverse current into the failed input is 0 (LM5050-1).
- Bank recharge takes 0.41 s to 95 % of 30 V (0.56 s for 35 V).
- Hand checks agree:
  - Case B: ½·10.34 mF·(30.2² − 9.6²) / (120 W / 0.95) = 33.6 ms; SPICE gives 33.9 ms.
  - Case C: 26.8 ms; SPICE gives 27.2 ms.

## 7. Decisions for Mike

1. **12 V split (proposed, already drawn):** slot → switch only; 12V-2x6 → slices + PLP. One consequence: the card needs the aux connector to run the slices. The MCU reads SENSE0/1 and keeps the slices off if the aux is missing.
2. **PLP margin:**
   - (a) Shed the flush power to ≤ 90 W: gate FPGA compute and stop DDR refresh outside the buffers.
   - (b) Add about 6 caps (28 total) to restore 1.35× at end of life.
   - (c) Use 50 V-rated caps charged to 38 V on the LTC3643's 40 V limit; this needs a cap-size study.

   My recommendation is (a), keeping (b) as a layout reserve.
3. **Power-up time:** the LTM4686's 39 ms turn-on uses a third of the PERST# budget. Option: TPS546B24A / D24A-class bucks for the slice rails, about 1 ms init. That costs area and parts, and the PERST# margin would grow from about 31 ms to about 65 ms.
4. **Switch PDN:** P0V8_SW is over its Z target at 16.8-20 MHz. Broadcom's PDN guidance (NDA) decides whether more under-BGA caps are needed.

## 8. Limits of this run

- Averaged regulator models: no switching edges, no compensation from the parts' actual designs. The crossovers are design targets of 65 kHz (TPS546D24A) and 50 kHz (LTM4686).
- Ripple is computed analytically.
- Copper is lumped from placement distances until routing.
- No package or die capacitance, so Z above about 20 MHz is pessimistic.
- FPGA currents are S7 estimates until the Quartus PTC numbers exist. The switch numbers are estimates (NDA). NAND VCC is 2.5 V by assumption.
- The hot-swap power limit and fault timer are not modelled; the timer trip is computed (22 nF × 1.7 V / 90 µA = 0.42 ms).

## Dec 22 update: bank reduced to 20 caps (Mike's decision)

The bank is 20 x 470 µF (CPLP1 and CPLP2, 10 each; CPLP3 and CPLP4 removed) and the MCU/firmware caps flush power at 90 W after power fail. SPICE (`sim/spice/plp_sweep.py`, then the full deck set):

| Caps | 90 W flush, 30 V EOL | 120 W flush, 30 V EOL |
| --- | --- | --- |
| 16 | 26.6 ms (1.06x) | 19.9 ms (0.80x) |
| 18 | 29.8 ms (1.19x) | 22.4 ms (0.89x) |
| **20** | **33.0 ms (1.32x, pass)** | 24.8 ms (0.99x, fail) |
| 22 | 36.3 ms (1.45x) | 27.2 ms (1.09x) |

20 is the smallest bank that passes the 1.2x rule. The flush cap is therefore required, not optional: firmware must hold the four slices to about 22 W each during the flush. Other cases: 35 V 43.0 ms, 30 V derated 30.9 ms; recharge to 95 % of 30 V in 0.37 s; stored energy at EOL 3.4 J. IR drop, the 8 rails and the thermal results are unchanged (the caps are not heat sources).

**Dec 22: split 12 V domains approved by Mike.** Slot 12 V feeds the switch domain only; aux 12 V feeds the slices and PLP (SPICE: 2.4–2.8 A from the slot over ±8 %).
