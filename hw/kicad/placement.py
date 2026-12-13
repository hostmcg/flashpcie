"""Placement source of truth for the flash-card PCBA (rev A floorplan).

Writes placement.json, which make_board.py turns into the KiCad board and the
review page draws from. Coordinates in mm: x from the bracket end (x=0) toward
the tail (x=312); y from the top edge (y=0) to the gold-finger edge (y=111.15).
Bottom-side items use the same top-view coordinates (not mirrored).
Package sizes marked (est) are to be replaced from vendor drawings.
"""
import json

L, W = 312.0, 111.15
SLICE_X0, SLICE_W = 58.0, 62.0          # slices 0..3 from x=58 to x=306
items = []


def add(ref, label, side, x, y, w, h, kind, zone, power_w=0.0, note=""):
    items.append(dict(ref=ref, label=label, side=side, x=round(x, 2), y=round(y, 2),
                      w=w, h=h, kind=kind, zone=zone, power_w=power_w, note=note))


# ---------------- keepouts / edges ----------------
add("KO1", "Bracket", "both", 0, 0, 15, W, "keepout", "bracket")
add("KO2", "PCIe x16 gold fingers (placeholder)", "both", 41, 103.15, 89, 8, "keepout", "edge")

# ---------------- bracket I/O (top side, at x 0..15) ----------------
# QSFP28 on the bracket dropped (decision Dec 12); slice 0 spare transceivers stay unrouted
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
add("U1", "PCIe switch PEX89072, 72 lanes (package est 35 mm)", "top", 19, 28, 35, 35, "ic", "mgmt", 28.0,
    "decided Dec 12; package size and power to confirm from Broadcom datasheet")
add("VR10", "Switch core VRM", "top", 17, 66, 14, 12, "vrm", "mgmt", 3.0)
add("U29", "PLP charger + discharge buck", "top", 34, 66, 20, 14, "vrm", "mgmt", 1.0)
add("U34", "USB bridge FT4232H", "top", 17, 81, 9, 9, "ic", "mgmt", 0.3)
add("U27", "12V slot hot-swap", "top", 30, 82, 12, 9, "vrm", "mgmt", 0.5)
add("U41", "FRU EEPROM", "top", 45, 83, 5, 4, "ic", "mgmt")
add("CPLP0", "PLP caps x4", "top", 17, 93, 40, 9, "cap", "mgmt")
add("J22", "Debug header 2x10", "top", 45, 89, 11, 3.5, "conn", "mgmt")
add("BU1", "Switch back-side decoupling", "bottom", 20, 29, 33, 33, "keepout", "mgmt")

# ---------------- four identical slices ----------------
for s in range(4):
    x0 = SLICE_X0 + s * SLICE_W
    z = f"slice{s}"
    # top-edge expansion connector (FPGA spare transceivers x4)
    add(f"J3{s}", f"MCIO 4i: slice {s} expansion x4", "top", x0 + 44, 0.5, 14, 8, "conn", z)
    add(f"D3{s}", f"LED slice {s}", "top", x0 + 3, 1.5, 4, 3, "led", z)
    # VRM band
    add(f"VR{s}0", "Core VRM TPS546D24A", "top", x0 + 2, 10, 15, 12, "vrm", z, 2.0)
    add(f"VR{s}1", "LTM4686 (NAND VCC/VCCQ)", "top", x0 + 19, 10, 16, 12, "vrm", z, 1.0)
    add(f"VR{s}2", "LTM4686 (DDR5 VDD / FPGA aux)", "top", x0 + 37, 10, 16, 12, "vrm", z, 1.0)
    add(f"VR{s}3", "Small bucks", "top", x0 + 55, 10, 6, 12, "vrm", z, 0.3)
    # FPGA + support
    add(f"U{s+2}", f"Agilex 5 065A (B32A, est 32 mm)", "top", x0 + 15, 28, 32, 32, "fpga", z, 15.0)
    add(f"U3{s+3}", "QSPI config", "top", x0 + 2, 32, 8, 6, "ic", z)
    add(f"U3{s+7}", "Temp sensor", "top", x0 + 2, 42, 4, 4, "ic", z)
    add(f"TP{s}", "NAND LA test points" if s == 0 else "Test points", "top", x0 + 51, 32, 9, 20, "tp", z)
    # DDR5 row
    for d in range(5):
        add(f"U{6+s*5+d}", "DDR5", "top", x0 + 3 + d * 11.6, 66, 9, 13, "dram", z, 0.4)
    # PLP caps or aux input
    if s < 3:
        add(f"CPLP{s+1}", "PLP caps x5 (35 V polymer)", "top", x0 + 3, 84, 56, 11, "cap", z)
    else:
        add("U28", "12V aux hot-swap", "top", x0 + 3, 84, 14, 11, "vrm", z, 0.5)
        add("CPLP4", "PLP caps x3", "top", x0 + 20, 84, 39, 11, "cap", z)
    # bottom side: NAND (6 x 16-die packages = 12 channels), FPGA shadow
    add(f"BU{s+2}", "FPGA back-side decoupling", "bottom", x0 + 13, 26, 36, 36, "keepout", z)
    for r, yy in enumerate((5, 84)):
        for c in range(3):
            n = s * 6 + r * 3 + c
            add(f"N{n}", f"NAND 16-die (ch {2*(r*3+c)},{2*(r*3+c)+1})", "bottom",
                x0 + 2 + c * 20, yy, 18, 14, "nand", z, 1.4)

add("J1", "12V-2x6 aux (top edge)", "top", SLICE_X0 + 3 * SLICE_W + 20, 0, 20, 7, "conn", "slice3")

json.dump(dict(board=dict(L=L, W=W, slice_x0=SLICE_X0, slice_w=SLICE_W), items=items),
          open("placement.json", "w"), indent=1)

# quick overlap check per side
def overlaps(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or
                a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])

bad = []
for side in ("top", "bottom"):
    its = [i for i in items if i["side"] in (side, "both") and i["kind"] != "keepout"
           or (i["side"] == side and i["kind"] == "keepout")]
    for i in range(len(its)):
        for j in range(i + 1, len(its)):
            a, b = its[i], its[j]
            if a["kind"] == "keepout" and b["kind"] == "keepout":
                continue
            if overlaps(a, b):
                bad.append((side, a["ref"], b["ref"]))
for i in items:
    if i["x"] + i["w"] > L + 0.01 or i["y"] + i["h"] > W + 0.01:
        bad.append(("outline", i["ref"], ""))
print(f"{len(items)} items, {len(bad)} overlaps")
for b in bad:
    print("  ", b)
