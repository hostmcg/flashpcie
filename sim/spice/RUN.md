# Flash card: schematic + SPICE of the power network

**Created by Manish Gajjar and Claude, 2026-12-18.**
- Project: flash-card (x16 NVMe card, 4× Agilex 5 behind a PEX89072). This is not fpga-pcb.
- Method: the lab's fpga-pcb flow.
- Simulator: ngspice-42 (cloud VM). The decks also run on the Mac's ngspice-47.
- Repo: the flash-card repo (cloud, not pushed); commit hash in `COMMIT`.

## What this run did

1. Reviewed how fpga-pcb is designed. Summary: S12 §1.
2. Planned the full board: S12 §2-4. The plan covers:
   - flow gates;
   - sheet structure;
   - a 14-layer 1.57 mm stackup;
   - power planes;
   - net classes.
3. Wrote the power tree once, in `hw/power/tree.py`. It holds:
   - rails, loads and tolerances;
   - capacitor banks and copper;
   - regulator data.
4. Created the schematic:
   - `hw/schematic/netlist.py`, the source: 533 symbols, 518 nets, 0 unconnected pins, 0 single-pin nets.
   - Generated KiCad 7 sheets in `schematic/kicad/`.
   - Exported with `kicad-cli`. **The netlist matches the source on all 2,177 connected pins.**
5. Ran 17 ngspice decks:
   - 8 rails;
   - whole-card power-up;
   - 3 topologies for 12 V current sharing;
   - 4 PLP hold-up cases;
   - PLP recharge.

## Results (numbers in `results/summary.json`; plots in `results/*.png`)

- **Rails:**
  - All 8 are inside their windows at the balls, at full load with a 50 % load step, after pass 2.
  - On pass 1, P1V0 failed: 0.9725 V against a 0.975 V floor.
  - On pass 1, P1V2 and P0V8_SW were over their Z targets.
  - Pass 2 added capacitors. Pass-1 numbers are in `results/rails_pass1.md` and `summary_pass1.json`.
- **12 V:**
  - S7's common bus overloads the slot. It reaches 6.25 A, above the 5.5 A CEM limit, once the slot is ≥ 11.94 V with the aux at 12.00 V.
  - Without ORing, the aux back-feeds the host at −11.9 A.
  - **The split domains pass:** 2.4-2.8 A from the slot over ±8 %.
- **Power-up:**
  - Every slice passes G1 → G2A → G2B at 90 %, with a 210 µs margin.
  - Ramps 0.86-0.95 ms; monotonic; first-to-last 3.1-3.4 ms (CvP limit 10 ms).
  - Slot inrush 1.55 A.
  - All rails are good 69 ms after 12 V. The LTM4686 turn-on is 39 ms of that.
- **PLP hold-up:**

  | Case | Hold-up | Margin |
  |---|---|---|
  | 35 V (S7 as written) | 47.2 ms | 1.89× |
  | 30 V derated | 33.9 ms | 1.35× |
  | 30 V end of life | **27.2 ms** | **1.09×, marginal** |
  | 30 V EOL with a 90 W flush | 36.3 ms | 1.45× |

  - PFAIL# asserts in 9.5 µs.
  - The bus holds at ≥ 10.14 V.
  - Reverse current is 0.
  - Recharge takes 0.41 s.

## Reproduce

```
python3 hw/power/tree.py                                   # rail table
python3 hw/schematic/netlist.py --json hw/schematic/netlist.json
python3 hw/schematic/kicad_sch.py hw/schematic/netlist.json hw/schematic/kicad
cd hw/schematic/kicad && kicad-cli sch export netlist --format kicadxml -o ../out/flash-card.xml flash-card.kicad_sch
kicad-cli sch export pdf -o ../out/flash-card-schematic.pdf flash-card.kicad_sch && cd ../../..
python3 hw/schematic/kicad_sch.py --check hw/schematic/netlist.json hw/schematic/out/flash-card.xml   # MATCH
python3 sim/spice/gen.py sim/spice/decks && sim/spice/run_all.sh && python3 sim/spice/post.py
```

In the lab folder, the same scripts are laid out as `hw/`, `sim/` and `docs/`. Run them from that folder: the repo-relative paths still hold.

## Model notes

- **Regulators:** averaged current-mode buck (PI plus current loop, no switching).
  - Soft start and init timers are linear RC integrators, so the DC operating point converges.
  - Input power = P_out / η.
- **Hot-swap:** LM25066I with gate dV/dt from 22 µA into Cg, insertion delay, current-limit regulation, and the FET body diode. The power limit and fault timer are not modelled.
- **ORing:** LM5050-1 modelled as a forward-regulating ideal diode with no reverse current.
- **Loads:** constant-power loads with VIN_ON/VIN_OFF hysteresis.
- **PLP:** the LM5146 is armed after PG_AUX and runs in diode emulation.
- **Bug found and fixed during the run:** the integrator anti-windup clamp had the wrong sign at the lower limit. It made the backup buck's integrator run away (seen in plp case A). Fixed before any reported number.
- **Not modelled:** package and die capacitance (Z above about 20 MHz is pessimistic), switching edges, temperature, extracted copper. The post-layout mesh run is S12 step 9.
