# S9 Mechanical and thermal (prototype)

Status: DRAFT v0.3, Dec 20, 2026 (section 8: rev C cooling and the NAND package model). v0.2 Dec 19 (section 7). v0.1 Dec 11.

## 1. Mechanical envelope

| Item | Value |
| --- | --- |
| Form factor | PCIe CEM full-height, full-length: 312 x 111.15 mm |
| Width | Dual-slot (passive heatsink) |
| Bracket | Full-height; no I/O except a status LED and optional debug USB on proto |
| Edge thickness | 1.57 mm at gold fingers (constraint carried from P0.3 / K3) |
| Back side | Low-profile parts only (CEM secondary-side height limit, to confirm against the spec revision). NAND BGAs (~1.2-1.4 mm) OK; **PLP caps (~10 mm tall) must go on the primary side**. |
| Aux power | 12V-2x6 on the top edge near the tail end (passive-GPU convention) |
| Backplate | Full-length, with thermal pads to the bottom-side NAND |

## 2. Airflow and order of parts

Servers push air from the card's tail toward the bracket. Air heats as it passes each slice:

```
tail (cool air in) → slice 3 → slice 2 → slice 1 → slice 0 → switch → bracket (hot air out)
```

The switch, 29 W typ (Broadcom BC00-0445EN), sees the warmest air. Its junction temperature budget is a selection criterion in SC1.

## 3. Airflow required (passive)

Q (CFM) ≈ 1.76 x P (W) / ΔT (°C), with a 15 °C air rise across the card. Dual-slot cross-section is about 0.048 ft².

| Card power | Airflow | Face velocity |
| --- | --- | --- |
| 155 W (prototype) | ~18 CFM | ~380 LFM |
| 250 W (production max) | ~29 CFM | ~610 LFM |

- 380 LFM is typical of server PCIe slots.
- 610 LFM is GPU-slot class. **Production at 250 W only works in high-airflow GPU-style slots.** Worth stating in the product spec and PR brief.

## 4. Heatsinks

- **Prototype:** per-slice heatsinks, so we keep rework and probe access during bring-up.
- **Production:** one full-length fin stack with heat pipes and pedestals per hot part.
- **NAND:** keep case temperature below the vendor's limit (typically ~70 °C) for data retention. Bottom-side NAND conducts heat through the backplate.

## 5. Next steps

- CFD after placement (K4): Ansys Icepak / Simcenter FloTHERM, or OpenFOAM to stay license-free.
- Use thermal sensor locations from S8 to correlate CFD with bring-up measurements.

## 6. Open items

1. Target servers / slot airflow. Which platforms must the MVP run in?
2. Whether a blower (active) version is wanted for low-airflow servers.

## 7. Cooling-option sweep (Dec 19, 2026)

Run with `python3 sim/thermal/sweep.py hw/kicad/placement.json` on the rev B placement with the full cooling package. Results are in `sim/thermal/results/sweep.json`. Each option is a mechanical change that needs no vendor data. Temperatures are worst-case per class in °C; limits are NAND case 70, switch Tj 105 (estimate), FPGA Tj 100, DDR5 case 85, VRM 105.

| Option | NAND 35 °C | NAND 45 °C | Switch 45 °C | VRM 45 °C |
| --- | --- | --- | --- | --- |
| Baseline (rev B full package, 18 CFM) | 71.3 | 81.3 | 94.8 | 101.4 |
| A: baffle sends 25 % of the airflow under the card (was 15 %) | 70.2 | 80.2 | 95.4 | 101.9 |
| B: 2 mm aluminium backplate (or 1 mm copper) | 70.2 | 80.2 | 94.6 | 101.2 |
| C: 0.5 mm, 6 W/mK NAND gap pads | 70.7 | 80.7 | 94.5 | 101.2 |
| D: taller backplate fins (h 60 to 80 W/m²K) | 70.5 | 80.5 | 94.4 | 101.0 |
| E: 22 CFM airflow | 68.8 | 78.8 | 92.2 | 98.8 |
| **A+B+C+D (recommended package)** | **66.5** | **76.5** | 93.9 | 100.2 |
| A+B+C+D at 22 / 26 / 30 CFM | 64.1 / 62.5 / 61.2 | 74.1 / 72.5 / 71.2 | 91.2 / 89.4 / 88.1 | 97.6 / 95.8 / 94.5 |

Findings:
- **A+B+C+D meets the 70 °C NAND limit at 35 °C inlet with 3.5 °C margin.** It costs a sheet-metal baffle, a thicker backplate and a different pad. None of it changes the PCB.
- **No passive option meets 70 °C at 45 °C inlet,** even at 30 CFM (71.2 °C). An 85 °C-rated NAND part is the way to cover 45 °C inlets. NAND throttling is the fallback.
- The baffle takes air from the top side, so the switch and VRMs warm by about 0.5 °C. They keep 9-10 °C and ~4-5 °C margin at 45 °C.
- The model is a 2.5-D network, not CFD. Its trends are reliable; absolute numbers need the K4 CFD run and bring-up thermocouples (section 5).

## 8. Rev C cooling: NAND within 70 °C to 45 °C inlet (Dec 20, 2026)

**Result:** with the rev C stack, the hottest NAND case is 58.7 °C at 35 °C inlet and 18 CFM, and 66.7 °C at 45 °C inlet and 22 CFM. That is inside the 70 °C limit of a standard-temperature NAND part, so the 85 °C part is no longer needed. It stays an option for more margin.

**What changed in the model.** Section 7 set each NAND at the board temperature under it plus 1.4 K. That ignores the real path: a bottom-side BGA sends heat through its top case and the gap pad into the backplate, and the 70 °C limit is a case limit.

- The model now gives each package its own node, joined to the board through its balls (θJB 6 K/W) and to the backplate through its case (θJC 2 K/W) and the pad.
- Run `python3 sim/thermal/thermal.py <placement> --nand-model board` to reproduce the earlier numbers.
- θJB and θJC are generic 14 x 18 mm BGA values until the NAND datasheet arrives (SC5). Across 4-10 and 1-4 K/W, the NAND case at 45 °C and 22 CFM stays at 65.4-67.6 °C (`results/revC_nand_sensitivity.json`).

**What sets NAND temperature.** At 45 °C inlet on the rev B package, the hottest NAND sat 31.5 °C above inlet:

| Source | Contribution |
| --- | --- |
| NAND's own heat | ~9.5 °C |
| FPGAs, through the board | ~9.5 °C |
| Regulators | ~4.6 °C |
| Switch | ~4.1 °C |

The card's 152 W also warms 18 CFM of air by about 15 °C on its way to the bracket. So slice 0 (downstream) runs about 7 °C hotter than slice 3.

**Placement reorganization tested (no change adopted):**

| Layout option | Effect on hottest NAND, 45 °C |
| --- | --- |
| NAND rows moved down 14-16 mm, away from the DDR5/FPGA zone | -1 °C in the old model; +0.4 to +0.7 °C in the node model |
| NAND spread across the full slice width (21 mm pitch) | 0.0 °C |

With the node model, NAND heat leaves mainly through the backplate, so package position under each slice barely matters. Rev B placement stays: it also keeps the NAND channels shortest.

**Rev C stack (`--cooling revC`):**

1. Bottom-side duct (sheet-metal baffle) that carries 30 % of the slot airflow under the card (rev B: 15 %).
2. 1.5 mm copper backplate (was 1 mm aluminium), ribbed on its outer face (h ~100 W/m²K in the duct).
3. NAND gap pads: 0.5 mm, 6 W/mK (was 1 mm, 3 W/mK).
4. Airflow requirement: 18 CFM up to 40 °C inlet, 22 CFM at 45 °C.

| Inlet, airflow | NAND case | Switch Tj | FPGA Tj | DDR5 | Regulator |
| --- | --- | --- | --- | --- | --- |
| 35 °C, 18 CFM | 58.7 (+11.3) | 85.2 (+19.8) | 70.0 (+30.0) | 68.7 (+16.3) | 91.5 (+13.5) |
| 40 °C, 18 CFM | 63.7 (+6.3) | 90.2 (+14.8) | 75.0 (+25.0) | 73.7 (+11.3) | 96.5 (+8.5) |
| 45 °C, 18 CFM | 68.7 (+1.3) | 95.2 (+9.8) | 80.0 (+20.0) | 78.7 (+6.3) | 101.5 (+3.5) |
| 45 °C, 22 CFM | 66.7 (+3.3) | 92.5 (+12.5) | 77.4 (+22.6) | 76.3 (+8.7) | 98.8 (+6.2) |

°C, margin to limit in brackets.

**Trade-off and watch item:**
- Sending more air under the card warms the switch regulators VR40/VR42. They have the smallest margin at 45 °C inlet: 6.2 °C at 22 CFM.
- If CFD shows less, a third stacked switch phase (1.0 W per phase instead of 1.5 W) is the fix.

**To confirm:**
- ribbed backplate h and the 30 % duct split, by CFD (K4);
- the bottom-side clearance for the duct and ribs against the CEM secondary-side height limit (K1);
- θJB and θJC from the NAND datasheet.
