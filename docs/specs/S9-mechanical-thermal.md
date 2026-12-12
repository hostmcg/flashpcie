# S9 Mechanical and thermal (prototype)

Status: DRAFT v0.1, Dec 11, 2026.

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

The switch, about 20 W, sees the warmest air. Its junction temperature budget is a selection criterion in SC1.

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
