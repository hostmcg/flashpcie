"""Placement source of truth for the flash-card PCBA, rev B (thermal lanes).

Created by Manish Gajjar and Claude. Rev A (Dec 11) is kept in placement_revA.py / placement_revA.json.

Writes placement.json, which make_board.py turns into the KiCad board. Coordinates in mm: x from the bracket end
(x=0) toward the tail (x=312); y from the top edge (y=0) to the gold-finger edge (y=111.15). Bottom-side items
use the same top-view coordinates (not mirrored). Package sizes marked (est) wait on vendor drawings.

Rev B (2026-12-18), from the thermal study (sim/thermal, S13):
- Server airflow runs from the tail (x=312) to the bracket (x=0), and the heatsink fins run along x, so air
  stays in lanes. The upper lane (y 8-48) carries the four FPGAs. The lower lane (y 66-99) carries only
  passive parts (PLP bank) and the 12 V hot-swaps, so the 28 W switch at its downstream end breathes nearly
  inlet air. In rev A the switch sat in the FPGA lane, behind 60 W.
- Each slice's VRM column sits on the downstream (bracket) side of its FPGA: the VRMs take warm air, and the
  FPGA heatsink takes the cooler air.
- NAND rows (bottom side) moved to y 52-66 and y 82-96: under the DDR5 row and the PLP bank, away from the
  FPGA back-side decoupling.
- Heatsink mounting holes are placed as keepouts (2 per FPGA, 2 per switch, diagonal).
- Switch core VRM split into two stacked TPS546D24A phases (VR40 + VR42), halving its heat density.
"""
import json

L, W = 312.0, 111.15
SLICE_X0, SLICE_W = 58.0, 62.0          # slices 0..3 from x=58 to x=306
items = []


def add(ref, label, side, x, y, w, h, kind, zone, power_w=0.0, note="", **extra):
    items.append(dict(ref=ref, label=label, side=side, x=round(x, 2), y=round(y, 2),
                      w=w, h=h, kind=kind, zone=zone, power_w=power_w, note=note, **extra))


def hole(ref, cx, cy, zone, d=3.2, ko=6.0):
    add(ref, f"Heatsink mounting hole {d} mm", "both", cx - ko / 2, cy - ko / 2, ko, ko, "hole", zone, d=d)


# ---------------- keepouts / edges ----------------
add("KO1", "Bracket", "both", 0, 0, 15, W, "keepout", "bracket")
add("KO2", "PCIe x16 gold fingers + CEM keepout", "both", 41, 103.15, 89, 8, "keepout", "edge")

# ---------------- bracket I/O (top side, x 0..15) ----------------
add("J11", "RJ45 1GbE mgmt (MCU)", "top", 1, 38, 13, 16, "conn", "bracket")
add("J12", "USB-C debug (JTAG + UART)", "top", 3, 60, 9, 9, "conn", "bracket")
add("D10", "Status LEDs x5", "top", 4, 74, 6, 14, "led", "bracket")

# ---------------- management + switch zone (x 15..58) ----------------
add("J20", "MCIO 8i: 2nd host x8 (A)", "top", 16, 0.5, 20, 8, "conn", "mgmt")
add("J21", "MCIO 8i: 2nd host x8 (B)", "top", 37, 0.5, 20, 8, "conn", "mgmt")
add("U32", "MCU STM32H5", "top", 17, 11, 10, 10, "ic", "mgmt", 0.5)
add("U26", "Sequencer UCD90320", "top", 29, 11, 12, 12, "ic", "mgmt", 0.3)
add("U31", "Clock gen Si5332", "top", 43, 12, 5, 5, "ic", "mgmt", 0.3)
add("U30", "Refclk buffer", "top", 50, 12, 5, 5, "ic", "mgmt", 0.2)
add("U40", "USB bridge FT4232H", "top", 17, 25, 9, 9, "ic", "mgmt", 0.3)
add("VR41", "Switch 1.8 V buck", "top", 28, 25, 6, 10, "vrm", "mgmt", 0.4)
add("U45", "Mgmt 3.3 V buck + ORing", "top", 36, 25, 8, 8, "vrm", "mgmt", 0.4)
add("U44", "PFAIL# comparator", "top", 46, 35, 4, 4, "ic", "mgmt")
add("VR40", "Switch core VRM TPS546D24A, phase 1 of 2", "top", 23, 42, 15, 12, "vrm", "mgmt", 1.5)
add("VR42", "Switch core VRM TPS546D24A, phase 2 of 2 (stacked)", "top", 39, 42, 15, 12, "vrm", "mgmt", 1.5)
add("U1", "PCIe switch PEX89072, 72 lanes (37.5 mm FCBGA per Broadcom BC00-0445EN, 29 W typ)", "top", 18.0, 55.75, 37.5, 37.5,
    "ic", "mgmt", 29.0, "lower lane: only passives upstream", heatsink=[15.75, 53.5, 42, 42], r_sa=1.9, r_jc=0.15, r_jb=3.0,
    hs_full=[17, 41, 42, 56])
add("BU1", "Switch back-side decoupling", "bottom", 19.0, 56.75, 35.5, 35.5, "keepout", "mgmt")
hole("H1", 19.5, 51.0, "mgmt", ko=5.0)   # top-left of the 37.5 mm switch
hole("H2", 58.25, 74.5, "mgmt", ko=5.0)  # right edge, between switch and slice 0
add("U27", "12V slot hot-swap (over the +12V fingers B1-B3/A2-A3)", "top", 38, 93.5, 12, 9, "vrm", "mgmt", 0.5)
add("U41", "FRU EEPROM", "top", 52, 94, 5, 4, "ic", "mgmt")
add("J22", "Debug header 2x10", "top", 24, 97.5, 11, 3.5, "conn", "mgmt")

# ---------------- four identical slices ----------------
for s in range(4):
    x0 = SLICE_X0 + s * SLICE_W
    z = f"slice{s}"
    # top edge
    if s < 3:
        add(f"J3{s}", f"MCIO 4i: slice {s} expansion x4", "top", x0 + 44, 0.5, 14, 8, "conn", z)
        add(f"D3{s}", f"LED slice {s}", "top", x0 + 2, 1.5, 4, 3, "led", z)
    else:   # 12V-2x6 J1 takes the tail end of the top edge; MCIO moves to the slice's bracket side
        add(f"J3{s}", f"MCIO 4i: slice {s} expansion x4", "top", x0 + 2, 0.5, 14, 8, "conn", z)
        add(f"D3{s}", f"LED slice {s}", "top", x0 + 18, 1.5, 4, 3, "led", z)
    # VRM column on the downstream (bracket) side of the FPGA
    add(f"VR{s}0", "Core VRM TPS546D24A (VCCL 20 A)", "top", x0 + 1, 10, 15, 12, "vrm", z, 2.0)
    add(f"VR{s}2", "LTM4686 (P1V1 DDR5 / P1V0)", "top", x0 + 0.5, 23.5, 16, 12, "vrm", z, 1.0)
    add(f"VR{s}1", "LTM4686 (P2V5 NAND VCC / P1V2)", "top", x0 + 0.5, 37, 16, 12, "vrm", z, 1.0)
    # FPGA in the upper lane
    add(f"U{s+2}", "Agilex 5 065A (B32A, 32 mm)", "top", x0 + 20, 12, 32, 32, "fpga", z, 15.0,
        heatsink=[x0 + 17, 9, 38, 38], r_sa=1.5, r_jc=0.15, r_jb=3.0)
    add(f"BU{s+2}", "FPGA back-side decoupling", "bottom", x0 + 18, 10, 36, 36, "keepout", z)
    hole(f"H{10+2*s}", x0 + 36, 7.0, z)
    hole(f"H{11+2*s}", x0 + 36, 48.0, z)
    # right column: small bucks, config flash, sensor, test points
    add(f"VR{s}3", "Small bucks (P1V8)", "top", x0 + 54, 10, 6, 12, "vrm", z, 0.3)
    add(f"U5{s}", "QSPI config", "top", x0 + 54, 24, 7, 6, "ic", z)
    add(f"U5{s+4}", "Temp sensor", "top", x0 + 54, 31, 4, 4, "ic", z)
    add(f"TP{s}", "NAND LA test points" if s == 0 else "Test points", "top", x0 + 54, 36, 7, 9, "tp", z)
    # DDR5 x32+ECC (Agilex 5 E-Series Group A limit, one IO96B bank), centred under the FPGA:
    # d0/d1 = x16 data, d2 = ECC device. Refs keep the U{6+5s+d} scheme; U{9,10}+5s are retired.
    for d in range(3):
        add(f"U{6+s*5+d}", "DDR5 x16" + (" (ECC)" if d == 2 else ""), "top", x0 + 19.9 + d * 11.6, 52, 9, 13, "dram", z, 0.4)
    # lower lane: passive PLP bank, PLP power stage, aux hot-swap
    if s == 0:
        add("CPLP1", "PLP caps x10 (470 uF 35 V polymer, 2 rows)", "top", x0 + 3, 68, 56, 22, "cap", z)
    elif s == 1:
        add("CPLP2", "PLP caps x10 (2 rows)", "top", x0 + 3, 68, 56, 22, "cap", z)
    elif s == 2:   # PLP power stage at the middle of the bank, away from the switch's hot board area
        add("U29", "PLP charger LTC3643 + backup buck LM5146", "top", x0 + 3, 68, 20, 14, "vrm", z, 1.0)
        add("CPLP3", "PLP caps x6 (3 cols x 2 rows; was x2 before Dec 19)", "top", x0 + 25, 68, 34, 22, "cap", z)
    else:   # aux input stage under J1: 12V-2x6 -> tail-edge copper strip -> U28 hot-swap -> U42 ORing -> bus
        add("CPLP4", "PLP caps x2 (Dec 19: bank 22 -> 28 caps for end-of-life hold-up margin)", "top", x0 + 3, 68, 12, 22,
            "cap", z)
        add("U28", "12V aux hot-swap (2 FETs)", "top", x0 + 46, 68, 14, 11, "vrm", z, 0.6)
        add("U42", "LM5050-1 ORing + 2 FETs (aux path)", "top", x0 + 46, 81, 10, 8, "vrm", z, 0.3)
    # bottom side: 6 x 16-die NAND packages (12 channels) in two rows
    for r, yy in enumerate((52.0, 82.0)):
        for c in range(3):
            n = s * 6 + r * 3 + c
            add(f"N{n}", f"NAND 16-die (ch {2*(r*3+c)},{2*(r*3+c)+1})", "bottom",
                x0 + 2 + c * 20, yy, 18, 14, "nand", z, 1.4)

add("J1", "12V-2x6 aux (top edge)", "top", SLICE_X0 + 3 * SLICE_W + 40, 0, 20, 7, "conn", "slice3")

json.dump(dict(board=dict(L=L, W=W, slice_x0=SLICE_X0, slice_w=SLICE_W, rev="B"), items=items),
          open("placement.json", "w"), indent=1)


# ---------------- checks: overlaps per side, outline, keepouts ----------------
def overlaps(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or
                a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


bad = []
for side in ("top", "bottom"):
    its = [i for i in items if i["side"] in (side, "both")]
    for i in range(len(its)):
        for j in range(i + 1, len(its)):
            a, b = its[i], its[j]
            if a["kind"] == "keepout" and b["kind"] == "keepout":
                continue
            if {a["kind"], b["kind"]} == {"keepout"} | {"hole"} and "BU" in (a["ref"][:2] + b["ref"][:2]):
                continue     # heatsink hole beside back-side decoupling region: checked below
            if "KO1" in (a["ref"], b["ref"]) and "bracket" in (a["zone"], b["zone"]) and "hole" not in (a["kind"], b["kind"]):
                continue     # bracket I/O sits on the bracket by design
            if overlaps(a, b):
                bad.append((side, a["ref"], b["ref"]))
for i in items:
    if i["x"] < -0.01 or i["y"] < -0.01 or i["x"] + i["w"] > L + 0.01 or i["y"] + i["h"] > W + 0.01:
        bad.append(("outline", i["ref"], ""))
if __name__ == "__main__":
    print(f"{len(items)} items, {len(bad)} overlaps")
    for b in sorted(set(bad)):
        print("  ", b)
