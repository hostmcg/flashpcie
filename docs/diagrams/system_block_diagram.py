#!/usr/bin/env python3
"""System block diagram of the flash card (prototype rev B, Dec 19 2026) -> system-block-diagram.svg.

Sources: S1 (blocks), S2/S3/S5/S6 (slice internals), S7/S12 (power, PLP), S8 (clocks, management), P1 4.2 (switch
port map), S13 (rev B + Dec 19 addendum). Regenerate after any of those change:
    python3 docs/diagrams/system_block_diagram.py   (writes the .svg next to this file; rsvg-convert makes the PNG)
"""
import pathlib
from xml.sax.saxutils import escape

W, H = 1700, 1090
INK, MUTED, LINE = "#111827", "#4b5563", "#9ca3af"
PCIE, PWR, MGMT, MEM = "#1d4ed8", "#b45309", "#6b7280", "#111827"
FPGA_BG, PWR_BG, BOX = "#eef4ff", "#fff7ed", "#ffffff"
out = []


def box(x, y, w, h, title, lines=(), fill=BOX, stroke="#cbd5e1", title_size=13, size=11.5, bold_title=True, r=6,
        title_color=INK):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" '
               f'stroke-width="1.2"/>')
    ty = y + 19
    if title:
        out.append(f'<text x="{x + 10}" y="{ty}" font-size="{title_size}" font-weight="{700 if bold_title else 400}" '
                   f'fill="{title_color}">{escape(title)}</text>')
        ty += 6
    for ln in lines:
        ty += size + 4
        out.append(f'<text x="{x + 10}" y="{ty}" font-size="{size}" fill="{MUTED}">{escape(ln)}</text>')


def region(x, y, w, h, label, fill, stroke):
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" '
               f'stroke-width="1.4"/>')
    out.append(f'<text x="{x + 12}" y="{y + 22}" font-size="14" font-weight="700" fill="{INK}">{escape(label)}</text>')


def wire(pts, color, width=2.0, dash=None, label=None, lx=None, ly=None, anchor="middle", arrow=True, both=False):
    d = "M " + " L ".join(f"{px} {py}" for px, py in pts)
    da = f' stroke-dasharray="{dash}"' if dash else ""
    mk = ""
    if arrow:
        mid = {PCIE: "p", PWR: "w", MGMT: "g", MEM: "m"}[color]
        mk = f' marker-end="url(#a{mid})"' + (f' marker-start="url(#s{mid})"' if both else "")
    out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{da}{mk}/>')
    if label:
        out.append(f'<text x="{lx}" y="{ly}" font-size="11" font-weight="600" fill="{color}" '
                   f'text-anchor="{anchor}">{escape(label)}</text>')


# ------------------------------------------------------------------ title
out.append(f'<text x="30" y="40" font-size="22" font-weight="700" fill="{INK}">Moonlight: x16 NVMe flash card with near-flash '
           f'compute, system block diagram</text>')
out.append(f'<text x="30" y="62" font-size="13" fill="{MUTED}">FPGA prototype, PCBA rev B (Dec 19, 2026). 4 identical '
           f'slices behind a Gen5 switch; 384 TLC dies, 48 TB usable. Production replaces the switch and FPGAs with one '
           f'SoC (stage 3).</text>')

# ------------------------------------------------------------------ host column
region(30, 90, 200, 820, "Host server", "#f9fafb", "#d1d5db")
box(42, 120, 176, 92, "CEM x16 slot", ["REFCLK 100 MHz", "PERST#, WAKE#", "PRSNT1#/2#"])
box(42, 340, 176, 110, "PCIe root port", ["Gen5 x16 today", "Gen6 x16 at stage 2+", "NVMe driver: 4 ctrl", "(1 per slice, proto)"])
box(42, 650, 176, 84, "BMC", ["SMBus: NVMe-MI", "temp, power, FRU"])
box(42, 800, 176, 96, "Slot power", ["+12 V, 5.5 A (66 W)", "+3.3 V (9.9 W)", "3.3 Vaux"])
box(30, 940, 200, 96, "PSU cable", ["12V-2x6 aux connector", "on the card tail", "slices + PLP, ≤ 250 W"],
    fill="#f9fafb", stroke="#d1d5db")

# ------------------------------------------------------------------ switch column
box(300, 110, 260, 110, "Clocks", ["Slot refclk to switch (common clock)", "Gen5 HCSL fanout to 4 FPGAs",
                                    "Programmable clock gen per slice", "(fabric, EMIF, HPS refs)"])
box(300, 260, 260, 230, "PCIe switch", ["Broadcom PEX89072, Gen5, 72 lanes",
                                         "37.5 mm FCBGA, 29 W typ", "",
                                         "Up A: x16 to the edge", "Down 0-3: x8 each to slices",
                                         "    (x4 active at stage 0)", "x16: 2x MCIO 8i (2nd host / exp.)",
                                         "x8: spare"], fill="#f0f6ff", stroke=PCIE, title_color=PCIE)
box(300, 520, 260, 66, "2x MCIO 8i (J20, J21)", ["Second x16 host link or expansion", "(DNP on proto)"])
box(300, 630, 260, 250, "Board management MCU", ["Arm Cortex-M on 3.3 Vaux",
                                                  "NVMe-MI basic (v0) over SMBus",
                                                  "PMBus: all VRs, hot-swaps, PLP",
                                                  "FPGA config: nCONFIG, DONE, QSPI mux",
                                                  "PFAIL# broadcast to 4 slices",
                                                  "Temp sensors: inlet, outlet,",
                                                  "    switch, per-slice FPGA + NAND",
                                                  "FRU/VPD EEPROM, LEDs",
                                                  "USB debug: JTAG chain, UARTs, SWD",
                                                  "1GbE mgmt (RJ45 on bracket)"])

# ------------------------------------------------------------------ slice 0 detail
region(630, 90, 1040, 510, "Slice 0 (slices 1-3 identical)", "#fbfcff", "#c7d2fe")
region(645, 122, 692, 466, "Agilex 5 E-Series 065A FPGA (B32A)", FPGA_BG, "#93c5fd")
c1, c2, c3 = 658, 878, 1118
cw1, cw2, cw3 = 205, 225, 205
r1, r2, r3, r4 = 152, 262, 372, 482
rh = 96
box(c1, r1, cw1, rh, "PCIe GTS hard IP", ["Gen4 x4 now; x8 routed", "endpoint + DMA (B1)", "MSI-X"])
box(c1, r2, cw1, rh, "HPS: Arm cores", ["FTL firmware (C99)", "GC: greedy, reserve, die mask", "telemetry, NVMe log pages"])
box(c1, r3, cw1, rh, "SDM: config + security", ["AS x4 from QSPI flash", "nCONFIG / DONE to MCU", "remote update via MCU"])
box(c1, r4, cw1, 92, "Sensors + I/O (HVIO 3.3 V)", ["on-die temp, I2C to MCU", "PFAIL# in, LEDs, UART"])
box(c2, r1, cw2, rh, "NVMe front end", ["admin + I/O queues, PRP lists", "≤ 128 KiB, 8 blocks in flight",
                                        "vendor ops C1 C2 C3, FDP (planned)"])
box(c2, r2, cw2, rh, "Slice datapath", ["per-die 4 KiB buffers", "log-structured L2P map, 16 KiB IU",
                                        "write allocator, GC copy/erase"])
box(c2, r3, cw2, rh, "LDPC ECC", ["encode / hard + soft decode", "sized to the slice link",
                                  "(IP make/buy: C1)"])
box(c2, r4, cw2, 92, "Feature control (S11)", ["build x SKU x host bits", "Set/Get Features C0h/C1h, lock"])
box(c3, r1, cw3, rh, "Near-flash vector engine", ["F1 filter: 8 lanes, SELECT/BITMAP", "F3 KV gather / scatter",
                                                  "F4 MXFP8 E4M3 quant / dequant"])
box(c3, r2, cw3, rh, "EMIF: DDR5 hard controller", ["x32 + ECC, one IO96B bank", "DDR5-3600, 14.4 GB/s peak",
                                                    "L2P table + write buffer"])
box(c3, r3, cw3, rh, "NAND controller x12 ch", ["lun_sched: per-die queues,", "4 independent plane reads",
                                                "nand_seq: ONFI SDR + NV-DDR"])
box(c3, r4, cw3, 92, "NAND PHY (HSIO 1.2 V)", ["3 IO96 banks, ~252 pins", "DQS training (pending pin data)"])
# outside the FPGA
ox, ow = 1372, 286
box(ox, 140, ow, 92, "Slice VRMs", ["TPS546D24A: VCCL 0.8 V, 20 A", "2x LTM4686 + bucks: 1.0 to 2.5 V",
                                    "remote sense, PMBus"], stroke=PWR, title_color=PWR)
box(ox, r2, ow, rh, "DDR5: 3 x16 parts, 32 Gb", ["2 data + 1 ECC = x32 + ECC", "8 GiB per slice, 32 GiB per card",
                                                 "fly-by row under the FPGA"])
box(ox, r3 - 6, ow, 118, "NAND: 6 TLC packages (bottom side)", ["16 dies each = 96 dies, 1 Tb dies",
                                                                "12 channels x 8 dies", "13.2 TB raw, 12 TB usable",
                                                                "board routed to 4800 MT/s rules",
                                                                "thermal pads to the backplate"])
box(ox, r4 + 14, ow, 78, "MCIO 4i (J30)", ["x4 expansion from the FPGA GTS", "(DNP on proto)"])

# ------------------------------------------------------------------ slices 1-3
for k in range(3):
    x = 630 + k * 352
    box(x, 630, 336, 120, f"Slice {k + 1}", ["Agilex 5 065A, 12 NAND ch, 96 dies, 12 TB",
                                             "DDR5 x32 + ECC, 8 GiB", "PCIe x8 to switch (x4 active)",
                                             "own VRMs, QSPI, temp sensor"], fill=FPGA_BG, stroke="#93c5fd")

# ------------------------------------------------------------------ power row
region(300, 905, 1370, 150, "Power and power-loss protection", PWR_BG, "#fdba74")
box(315, 940, 200, 102, "Slot input", ["LM25066 hot-swap, ≤ 66 W", "-> switch domain only",
                                       "VR40 + VR42: 0.8 V, 25 A"], stroke=PWR, title_color=PWR)
box(530, 940, 220, 102, "Aux input", ["hot-swap + LM5050 ORing", "-> 12 V slice bus (L6 pour)",
                                      "IR drop ≤ 27.6 mV at full load"], stroke=PWR, title_color=PWR)
box(765, 940, 260, 102, "PLP bank", ["LTC3643 charger, 30 V (derated)", "28 x 470 µF polymer (13.2 mF)",
                                     "recharge to 95 %: 0.52 s"], stroke=PWR, title_color=PWR)
box(1040, 940, 260, 102, "Backup on input loss", ["PFAIL# in 9.5 µs; LM5146 holds bus", "hold-up 34.5 ms at end of life",
                                                  "vs 25 ms flush window (1.38x)"], stroke=PWR, title_color=PWR)
box(1315, 940, 340, 102, "Card power (prototype estimate)", ["~153 W: 4 slices x ~30 W + switch zone ~34 W",
                                                              "envelope 150-250 W (S7)",
                                                              "all 8 rails pass SPICE: DC, Z(f), step"],
    stroke=PWR, title_color=PWR)

# ------------------------------------------------------------------ wires
# PCIe
wire([(218, 395), (300, 395)], PCIE, 3.2, label="Gen5 x16", lx=259, ly=378, both=True)
wire([(560, 300), (600, 300), (600, 200), (c1, 200)], PCIE, 2.6, label="x8", lx=616, ly=193, both=True)
wire([(560, 450), (605, 450), (605, 612), (1488, 612)], PCIE, 2.2, arrow=False)
out.append(f'<path d="M 560 450 L 572 444 L 572 456 z" fill="{PCIE}"/>')
for k in range(3):
    x = 630 + k * 352 + 168
    wire([(x, 612), (x, 630)], PCIE, 2.2)
out.append(f'<text x="1006" y="606" font-size="11" font-weight="600" fill="{PCIE}" text-anchor="middle">x8 to each of slices 1-3</text>')
wire([(430, 490), (430, 520)], PCIE, 2.6, label="x16", lx=448, ly=510, both=True)
wire([(c3 + cw3, r4 + 46), (ox, r4 + 46)], PCIE, 2.0, label="x4", lx=1348, ly=r4 + 36, both=True)
wire([(c1 + cw1, r1 + 48), (c2, r1 + 48)], PCIE, 2.0, both=True)
# memory / NAND
wire([(c3 + cw3, r2 + 48), (ox, r2 + 48)], MEM, 2.0, both=True)
wire([(c3 + cw3, r3 + 48), (ox, r3 + 48)], MEM, 2.4, label="12 ch", lx=1348, ly=r3 + 38, both=True)
wire([(c2 + cw2, r2 + 30), (c3, r2 + 30)], MEM, 1.6, both=True)
wire([(c2 + cw2, r1 + 48), (c3, r1 + 48)], MEM, 1.6, both=True)
wire([(c2 + cw2 // 2, r1 + rh), (c2 + cw2 // 2, r2)], MEM, 1.6, both=True)
wire([(c2 + cw2 // 2, r2 + rh), (c2 + cw2 // 2, r3)], MEM, 1.6, both=True)
wire([(c2 + cw2, r3 + 48), (c3, r3 + 48)], MEM, 1.6, both=True)
wire([(c1 + cw1, r2 + 48), (c2, r2 + 48)], MEM, 1.6, both=True)
wire([(c3 + cw3 // 2, r3 + rh), (c3 + cw3 // 2, r4)], MEM, 1.6, both=True)
# clocks
wire([(218, 150), (300, 150)], MGMT, 1.6, dash="5 4", label="refclk, PERST#", lx=259, ly=142)
wire([(430, 220), (430, 260)], MGMT, 1.6, dash="5 4")
wire([(560, 128), (580, 128), (580, 80), (760, 80), (760, 90)], MGMT, 1.6, dash="5 4",
     label="refclk + clocks to 4 slices", lx=772, ly=84, anchor="start")
# management
wire([(218, 690), (300, 690)], MGMT, 1.6, dash="5 4", label="SMBus", lx=259, ly=682, both=True)
wire([(560, 800), (620, 800), (620, 776), (1650, 776)], MGMT, 1.6, dash="5 4")
out.append(f'<text x="1640" y="770" font-size="11" font-weight="600" fill="{MGMT}" text-anchor="end">I2C, nCONFIG/DONE, '
           f'PFAIL#, resets to all 4 slices</text>')
wire([(620, 776), (620, r4 + 46), (c1, r4 + 46)], MGMT, 1.6, dash="5 4")
wire([(548, 880), (548, 938)], MGMT, 1.6, dash="5 4", label="PMBus to all VRs", lx=556, ly=897, anchor="start")
# power
wire([(130, 896), (130, 922), (290, 922), (290, 991), (315, 991)], PWR, 2.2)
wire([(230, 1020), (290, 1020), (290, 1049), (640, 1049), (640, 1043)], PWR, 2.2)
wire([(750, 991), (765, 991)], PWR, 2.2)
wire([(1025, 991), (1040, 991)], PWR, 2.2)
wire([(640, 940), (640, 890), (1684, 890), (1684, 186), (1658, 186)], PWR, 2.2)
out.append(f'<text x="1676" y="884" font-size="11" font-weight="600" fill="{PWR}" text-anchor="end">12 V slice bus to '
           f'each slice\'s VRMs</text>')

# ------------------------------------------------------------------ legend
lx, ly = 1258, 30
for i, (c, lab, dash) in enumerate([(PCIE, "PCIe", None), (MEM, "memory, NAND, internal data", None),
                                    (MGMT, "clocks, management", "5 4"), (PWR, "power", None)]):
    xx = lx + (i % 2) * 210
    yy = ly + (i // 2) * 22
    da = f' stroke-dasharray="{dash}"' if dash else ""
    out.append(f'<line x1="{xx}" y1="{yy}" x2="{xx + 28}" y2="{yy}" stroke="{c}" stroke-width="2.6"{da}/>')
    out.append(f'<text x="{xx + 36}" y="{yy + 4}" font-size="12" fill="{INK}">{lab}</text>')

markers = []
for k, c in (("p", PCIE), ("w", PWR), ("g", MGMT), ("m", MEM)):
    markers.append(f'<marker id="a{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
                   f'orient="auto"><path d="M0 0 L10 5 L0 10 z" fill="{c}"/></marker>')
    markers.append(f'<marker id="s{k}" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" '
                   f'orient="auto"><path d="M10 0 L0 5 L10 10 z" fill="{c}"/></marker>')
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
       f'font-family="Inter, Helvetica, Arial, sans-serif">\n<defs>{"".join(markers)}</defs>\n'
       f'<rect width="{W}" height="{H}" fill="#ffffff"/>\n' + "\n".join(out) + "\n</svg>\n")
p = pathlib.Path(__file__).with_name("system-block-diagram.svg")
p.write_text(svg)
print(f"wrote {p} ({len(svg)} bytes)")
