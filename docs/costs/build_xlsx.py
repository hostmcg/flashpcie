"""Build flash-card-drawings-costs.xlsx: a 'Drawings' sheet (cell drawings at
4 mm per cell from hw/kicad/placement.json, plus thermal and bandwidth bars)
and a 'Costs' sheet (BOM, R&D/NRE and stage-wise program cost, with formulas).
All prices are estimates as of Dec 2026; edit the yellow input cells."""
import json, math, os
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter as COL

HERE = os.path.dirname(os.path.abspath(__file__))
P = json.load(open(os.path.join(HERE, "../../hw/kicad/placement.json")))
B = P["board"]
wb = Workbook()

fill = lambda h: PatternFill("solid", fgColor=h.lstrip("#"))
thin = Side(style="thin", color="15181D")
KIND = {"fpga": "#9cc3f5", "nand": "#9fe0c4", "dram": "#cdb6f2", "vrm": "#f6c49a",
        "cap": "#f2dd8c", "conn": "#b9bec6", "ic": "#d9dde2", "led": "#e6e8eb",
        "tp": "#e6e8eb", "keepout": "#eeeeee"}
NAMES = {"fpga": "FPGA", "nand": "NAND", "dram": "DDR5", "vrm": "Power", "cap": "PLP caps",
         "conn": "Connector", "ic": "Logic", "led": "LED / test", "keepout": "Keepout"}

# ============================== Drawings ==============================
ws = wb.active
ws.title = "Drawings"
ws.sheet_view.showGridLines = False
MM = 4.0                                   # mm per cell
C0 = 2                                     # grid starts in column B
NC = math.ceil(B["L"] / MM)                # 78 columns
NR = math.ceil(B["W"] / MM)                # 28 rows
ws.column_dimensions["A"].width = 3
for c in range(C0, C0 + NC + 2):
    ws.column_dimensions[COL(c)].width = 1.9

r = 2
ws.cell(r, 2, "Drawings").font = Font(bold=True, size=16)
r += 1
ws.cell(r, 2, "Cell drawings at 4 mm per cell, built from hw/kicad/placement.json. "
              "Sheets can't hold images, so vector originals are listed below.").font = Font(size=10, color="5B6470")
r += 2
ws.cell(r, 2, "Drawing register").font = Font(bold=True, size=12)
reg = [
    "D1  Placement, top side: cell drawing below. Vector: hw/kicad/placement-top.svg. Source: hw/kicad/placement.py",
    "D2  Placement, bottom side (seen through the board from the top): cell drawing below. Vector: hw/kicad/placement-bottom.svg",
    "D3  Power by zone and part, top side: cell drawing below. Numbers: docs/specs/P1-pcba-placement-package.md section 3",
    "D4  Air temperature along the card (18 CFM, 35 °C inlet): bar drawing below",
    "D5  Gen4 → Gen6 bandwidth path: bar drawing below",
    "D6  KiCad board with both-side placement blocks: hw/kicad/flash-card.kicad_pcb (KiCad 7)",
    "D7  Interactive review page (top/bottom/power toggle, pin-out, interfaces): https://claude.ai/artifact/E9FbmBdEndXBYZfAcxVCQL",
]
for line in reg:
    r += 1
    ws.cell(r, 2, line).font = Font(size=10)
r += 1
ws.cell(r, 2, "Legend:").font = Font(size=10, bold=True)
c = 6
for k in ("fpga", "nand", "dram", "vrm", "cap", "conn", "ic", "keepout"):
    ws.cell(r, c).fill = fill(KIND[k])
    ws.cell(r, c + 1, NAMES[k]).font = Font(size=9)
    c += 8


def heat(d):
    t = min(1.0, d / 2.4)
    a, b, cc = (246, 220, 192), (212, 114, 42), (192, 57, 43)
    m = lambda p, q, u: tuple(round(p[i] + (q[i] - p[i]) * u) for i in range(3))
    rgb = m(a, b, t * 2) if t < .5 else m(b, cc, (t - .5) * 2)
    return "#%02x%02x%02x" % rgb


def grid(title, top_row, side, mode):
    ws.cell(top_row, 2, title).font = Font(bold=True, size=12)
    sr = top_row + 1                            # scale row
    for mm in range(0, 301, 50):
        ws.cell(sr, C0 + int(mm / MM), f"{mm} mm").font = Font(size=8, color="5B6470")
    g0 = top_row + 2
    for rr in range(g0, g0 + NR):
        ws.row_dimensions[rr].height = 10.5
    # zone tint for power mode
    if mode == "pwr":
        zones = [(15, 43, 34.1)] + [(B["slice_x0"] + s * B["slice_w"], B["slice_w"], 30.2 if s == 3 else 29.7) for s in range(4)]
        for x, w, pw in zones:
            ca, cb = int(x / MM), math.ceil((x + w) / MM) - 1
            for rr in range(NR - 3):
                for cc in range(ca, cb + 1):
                    ws.cell(g0 + rr, C0 + cc).fill = fill("#fbeee2")
            lab = ws.cell(g0 + NR - 3, C0 + ca + 2, f"{pw} W")
            lab.font = Font(size=9, bold=True)
    owner = {}
    items = [i for i in P["items"] if i["kind"] == "keepout"] + [i for i in P["items"] if i["kind"] != "keepout"]
    for idx, it in enumerate(items):
        if it["kind"] == "keepout":
            if not (it["side"] == "both" or it["side"] == side) or mode == "pwr" and it["side"] != "both":
                continue
        elif mode == "pwr":
            if not (it["side"] == "top" and it["power_w"]):
                continue
        elif it["side"] != side:
            continue
        ca, cb = int(it["x"] / MM), max(int(it["x"] / MM), math.ceil((it["x"] + it["w"]) / MM) - 1)
        ra, rb = int(it["y"] / MM), max(int(it["y"] / MM), math.ceil((it["y"] + it["h"]) / MM) - 1)
        col = heat(it["power_w"] / (it["w"] * it["h"] / 100)) if mode == "pwr" else KIND.get(it["kind"], KIND["ic"])
        rb, cb = min(rb, NR - 1), min(cb, NC - 1)
        edge = Side(style="thin", color="5B6470")
        for rr in range(ra, rb + 1):
            for cc in range(ca, cb + 1):
                cell = ws.cell(g0 + rr, C0 + cc)
                cell.fill = fill(col)
                owner[(rr, cc)] = idx
                if it["kind"] != "keepout":          # outline each block so neighbours read apart
                    cell.border = Border(left=edge if cc == ca else None, right=edge if cc == cb else None,
                                         top=edge if rr == ra else None, bottom=edge if rr == rb else None)
        if it["kind"] != "keepout" and it["w"] >= 6:
            cell = ws.cell(g0 + ra, C0 + ca, it["ref"])
            cell.font = Font(size=7, bold=True)
            cell.alignment = Alignment(vertical="top")
    # board outline
    def add(cell, **kw):
        bd = cell.border
        sides = dict(left=bd.left, right=bd.right, top=bd.top, bottom=bd.bottom)
        sides.update(kw)
        cell.border = Border(**sides)
    for cc in range(NC):
        add(ws.cell(g0, C0 + cc), top=thin)
        add(ws.cell(g0 + NR - 1, C0 + cc), bottom=thin)
    for rr in range(NR):
        add(ws.cell(g0 + rr, C0), left=thin)
        add(ws.cell(g0 + rr, C0 + NC - 1), right=thin)
    # slice labels under the board
    for s in range(4):
        x = B["slice_x0"] + s * B["slice_w"]
        ws.cell(g0 + NR, C0 + int(x / MM) + 5, f"Slice {s}").font = Font(size=9, bold=True)
    ws.cell(g0 + NR, C0 + 4, "Switch + mgmt").font = Font(size=9, bold=True)
    ws.cell(g0 + NR + 1, C0, "Bracket at left · gold fingers along the bottom edge · airflow from the tail (right) to the bracket").font = Font(size=9, color="5B6470")
    return g0 + NR + 3


r = grid("D1  Placement, top side", r + 2, "top", "kind")
r = grid("D2  Placement, bottom side (x-ray view from top)", r + 1, "bottom", "kind")
r = grid("D3  Power, top side (part colour = W/cm²; zone totals include bottom-side NAND)", r + 1, "top", "pwr")


def bars(title, row, data, lo, hi, unit, colr):
    ws.cell(row, 2, title).font = Font(bold=True, size=12)
    row += 1
    start = C0 + 14
    span = 50
    for label, val, extra in data:
        ws.cell(row, 2, label).font = Font(size=10)
        n = max(1, round((val - lo) / (hi - lo) * span))
        for cc in range(n):
            ws.cell(row, start + cc).fill = fill(colr)
        ws.cell(row, start + n + 1, f"{val}{unit}{extra}").font = Font(size=10, bold=True)
        ws.row_dimensions[row].height = 15
        row += 1
    return row + 1


r = bars("D4  Air leaving each zone (bar 35–50 °C) and hottest part", r + 1,
         [("Slice 3", 38.0, " °C air · FPGA Tj ~62 °C"), ("Slice 2", 40.9, " °C air · FPGA Tj ~65 °C"),
          ("Slice 1", 43.8, " °C air · FPGA Tj ~68 °C"), ("Slice 0", 46.7, " °C air · FPGA Tj ~71 °C"),
          ("Switch zone", 50.0, " °C air · switch Tj ~81 °C")], 35, 50, "", "#d4722a")
r = bars("D5  Card read bandwidth by stage (bar 0–112 GB/s)", r,
         [("Stage 0: 4 × Agilex 5, Gen4 x4", 30, " GB/s · rev A, free Quartus"),
          ("Stage 1: 2 × x4 per FPGA", 56, " GB/s · rev A, Gen5 x16 host limit"),
          ("Stage 2: Gen6 switch + Versal Gen 2", 80, " GB/s · rev B; link 112, FPGA NAND I/O limits"),
          ("Stage 3: SoC", 112, " GB/s · production; ~224 with 2nd x16")], 0, 112, "", "#2f6fd6")
ws.freeze_panes = None

# ============================== Costs ==============================
cs = wb.create_sheet("Costs")
cs.column_dimensions["A"].width = 30
for col, w in zip("BCDEFG", (44, 11, 13, 15, 13, 60)):
    cs.column_dimensions[col].width = w
inp = fill("#fff4c2")
money = '"$"#,##0'
bold = Font(bold=True)
hdr_fill = fill("#f3f3f3")


def title(row, text, size=12):
    cs.cell(row, 1, text).font = Font(bold=True, size=size)


def header(row, cols):
    for i, h in enumerate(cols):
        c = cs.cell(row, 1 + i, h)
        c.font = bold
        c.fill = hdr_fill


title(1, "Flash card program cost model (estimates, Dec 2026)", 16)
cs.cell(2, 1, "Yellow cells are inputs. Prices are planning estimates to replace with quotes; sources in column G.").font = Font(size=10, color="5B6470")
A = {}
rows = [("nand_tb", "NAND price, $ per TB raw (enterprise TLC)", 110,
         "Est. TrendForce: NAND contract prices at historic highs, +15-20% QoQ in 4Q26; falls forecast from 1Q27"),
        ("tb_card", "Raw NAND per card, TB", 52.8, "384 x 1 Tb dies (docs/specs/S4)"),
        ("eng", "Engineer loaded cost, $ per month", 25000, "Bay Area fully loaded, est."),
        ("proto_n", "Prototype cards built (rev A)", 10, "Plan K7"),
        ("revb_n", "Rev B (Gen6) cards built", 6, "Stage 2"),
        ("vol", "Production volume, units", 10000, "Volume plan"),
        ("versal", "Versal Premium Gen 2 unit price, $", 15000, "Est.; no public price, ask AMD")]
for i, (k, lab, v, src) in enumerate(rows):
    rr = 4 + i
    cs.cell(rr, 1, lab)
    c = cs.cell(rr, 2, v)
    c.fill = inp
    c.number_format = money if v >= 100 and k not in ("vol",) else "#,##0.0" if isinstance(v, float) else "#,##0"
    cs.cell(rr, 7, src).font = Font(size=9, color="5B6470")
    A[k] = f"$B${rr}"
cs.cell(4, 2).number_format = money

# ---- Prototype BOM ----
r0 = 13
title(r0, "1. Prototype BOM per card (rev A, 4 x Agilex 5, build of 10)")
header(r0 + 1, ["Ref", "Item", "Qty/card", "Unit $ (est)", "Ext $/card", "", "Basis / source"])
proto = [
    ("U2-U5", "Agilex 5 E-Series 065A SoC FPGA (B32A)", 4, 1200, "Est.; get Altera quote (CNDA). Dev kit is £2,787 on DigiKey UK"),
    ("U1", "PCIe Gen5 switch, Broadcom PEX89072 (72 lanes)", 1, 750, "Decided Dec 12. Est.; Broadcom sampling, no distributor stock"),
    ("NAND", "TLC NAND, 16-die package (2.2 TB raw)", 24, None, "NAND $/TB input x 2.2 TB per package"),
    ("U6-U25", "DDR5 32 Gb x16 (Micron MT60B2G16HD)", 20, 45, "Est.; DigiKey stock 0, DRAM contract +10-15% 4Q26"),
    ("VR*0", "Core VRM TI TPS546D24A", 5, 6, "TI catalog, est."),
    ("VR*1-2", "ADI LTM4686 dual PMBus uModule", 8, 45, "Est."),
    ("VR*3", "Small bucks and LDOs", 1, 40, "Est., set"),
    ("U26", "Sequencers UCD90320 + LTC2977", 1, 45, "Est., set"),
    ("U27-U28", "Hot-swap LTC4282 + FETs, 2 inputs", 2, 18, "Est."),
    ("U29", "PLP charger LTC3643 + discharge buck", 1, 25, "Est."),
    ("C-PLP", "PLP caps 470 uF 35 V polymer", 24, 2, "Est."),
    ("U30-U31", "Clock generator + Gen5 buffer", 1, 25, "Est., set"),
    ("U32-U41", "MCU, USB bridge, QSPI x4, sensors, EEPROM", 1, 60, "Est., set"),
    ("J1,J11,J12", "12V-2x6, RJ45, USB-C, debug header", 1, 20, "Est., set"),
    ("J20-J33", "MCIO 8i x2 + MCIO 4i x4 (DNP by default)", 0, 100, "Set qty 1 to populate"),
    ("J10", "QSFP28 cage + connector (dropped Dec 12)", 0, 18, "Removed from rev A"),
    ("PASS", "Passives (~1,800 parts)", 1, 250, "Est."),
    ("PCB", "PCB 20-22 layer, Megtron 6 class, 312 x 111 mm", 1, 1200, "Est., qty 10 quick-turn"),
    ("ASSY", "Assembly + X-ray, BGA-heavy", 1, 800, "Est., qty 10"),
    ("MECH", "Heatsinks, backplate, bracket", 1, 250, "Est., proto machining"),
]
r = r0 + 2
pb_first = r
for ref, item, q, unit, src in proto:
    cs.cell(r, 1, ref); cs.cell(r, 2, item)
    qc = cs.cell(r, 3, q); qc.fill = inp
    uc = cs.cell(r, 4, unit if unit is not None else f"={A['nand_tb']}*2.2")
    if unit is not None:
        uc.fill = inp
    uc.number_format = money
    e = cs.cell(r, 5, f"=C{r}*D{r}"); e.number_format = money
    cs.cell(r, 7, src).font = Font(size=9, color="5B6470")
    r += 1
pb_last = r - 1
cs.cell(r, 2, "Total per prototype card").font = bold
t = cs.cell(r, 5, f"=SUM(E{pb_first}:E{pb_last})"); t.number_format = money; t.font = bold
PROTO_TOTAL = f"$E${r}"
cs.cell(r + 1, 2, "NAND share of card cost")
s = cs.cell(r + 1, 5, f"=E{pb_first + 2}/{PROTO_TOTAL}"); s.number_format = "0%"
cs.cell(r + 2, 2, "FPGAs + switch per card (replaced on rev B)")
fx = cs.cell(r + 2, 5, f"=E{pb_first}+E{pb_first + 1}"); fx.number_format = money
FPGA_SW = f"$E${r + 2}"

# ---- Production BOM ----
r0 = r + 5
title(r0, "2. Production BOM per card (SoC, at production volume)")
header(r0 + 1, ["Ref", "Item", "Qty/card", "Unit $ (est)", "Ext $/card", "", "Basis / source"])
prod = [
    ("SoC", "Flash controller SoC (Gen6 x16, NAND PHYs, vector engine)", 1, 450, "Est.: die + package + test at volume"),
    ("NAND", "TLC NAND, 16-die package", 24, None, "NAND $/TB input x 2.2 TB per package"),
    ("DRAM", "LPDDR5/DDR5, ~16 GB (16 KiB mapping)", 1, 160, "Est. at 2026 DRAM pricing"),
    ("PWR", "Power: VRMs, sequencing, hot-swap", 1, 110, "Est."),
    ("PLP", "PLP controller + caps", 1, 35, "Est."),
    ("CLK", "Clocks, MCU, flash, sensors, connectors", 1, 45, "Est."),
    ("PCB", "PCB (Gen6-grade, volume)", 1, 260, "Est."),
    ("ASSY", "Assembly and test", 1, 70, "Est."),
    ("MECH", "Heatsink, backplate, bracket", 1, 55, "Est."),
]
r = r0 + 2
pr_first = r
for ref, item, q, unit, src in prod:
    cs.cell(r, 1, ref); cs.cell(r, 2, item)
    qc = cs.cell(r, 3, q); qc.fill = inp
    uc = cs.cell(r, 4, unit if unit is not None else f"={A['nand_tb']}*2.2")
    if unit is not None:
        uc.fill = inp
    uc.number_format = money
    e = cs.cell(r, 5, f"=C{r}*D{r}"); e.number_format = money
    cs.cell(r, 7, src).font = Font(size=9, color="5B6470")
    r += 1
cs.cell(r, 2, "Total per production card").font = bold
t = cs.cell(r, 5, f"=SUM(E{pr_first}:E{r - 1})"); t.number_format = money; t.font = bold
PROD_TOTAL = f"$E${r}"
cs.cell(r + 1, 2, "NAND share of card cost")
s = cs.cell(r + 1, 5, f"=E{pr_first + 1}/{PROD_TOTAL}"); s.number_format = "0%"
cs.cell(r + 2, 2, "Volume BOM spend (all units)")
v = cs.cell(r + 2, 5, f"={PROD_TOTAL}*{A['vol']}"); v.number_format = money

# ---- R&D / NRE by stage ----
r0 = r + 5
title(r0, "3. R&D and NRE by stage")
header(r0 + 1, ["Stage", "Item", "Category", "Cost $", "", "", "Basis / source"])
S01, S2, S3 = "Stage 0-1: FPGA proto (rev A)", "Stage 2: Gen6 (rev B)", "Stage 3: SoC"
eng = A["eng"]
nre = [
    (S01, "Engineering team: 3 FTE x 12 months", "People", f"=3*12*{eng}", "RTL/FPGA, firmware, HW/SI"),
    (S01, "Agilex 5 dev kits x2", "Hardware", 7000, "DigiKey UK £2,787 each; 47-week lead time listed"),
    (S01, "Prototype cards (rev A) x build qty", "Hardware", f"={PROTO_TOTAL}*{A['proto_n']}", "From table 1"),
    (S01, "Switch / NAND eval boards and samples", "Hardware", 10000, "Est."),
    (S01, "PCB NRE: tooling, stencils, test fixture", "Services", 25000, "Est."),
    (S01, "Layout contractor, ~8 weeks", "Services", 50000, "Est."),
    (S01, "SI/PI simulation service", "Services", 35000, "Est."),
    (S01, "Thermal CFD", "Services", 10000, "Est."),
    (S01, "Lab rental: PCIe analyzer + scope, 6 months", "Tools & IP", 72000, "Est. $12k/month"),
    (S01, "AWS build/sim VMs, 12 months", "Tools & IP", 9600, "Est.; offset by Activate credits"),
    (S01, "Quartus Prime Pro (Agilex 5)", "Tools & IP", 0, "No-cost license"),
    (S01, "PCI-SIG membership", "Compliance", 4000, "Est., annual"),
    (S2, "Engineering team: 4 FTE x 9 months", "People", f"=4*9*{eng}", "Gen6 port, SI, bring-up"),
    (S2, "Versal Premium Gen 2: 4 per card x rev B qty", "Hardware", f"=4*{A['revb_n']}*{A['versal']}", "Est. unit price in inputs"),
    (S2, "Rev B cards without FPGAs/switch", "Hardware", f"=({PROTO_TOTAL}-{FPGA_SW})*{A['revb_n']}", "From table 1"),
    (S2, "Gen6 switch samples (Broadcom PEX90000 class)", "Hardware", 15000, "Est."),
    (S2, "PCB NRE, Gen6-grade material", "Services", 40000, "Est."),
    (S2, "Layout (PAM4 rules)", "Services", 70000, "Est."),
    (S2, "SI/PI for PAM4 Gen6", "Services", 60000, "Est."),
    (S2, "Vivado licenses (Versal tier), 3 seats", "Tools & IP", 12000, "Est."),
    (S2, "Gen6 protocol analyzer rental, 6 months", "Tools & IP", 120000, "Est. $20k/month"),
    (S3, "Engineering team: 40 FTE avg x 24 months", "People", f"=40*24*{eng}", "Arch, RTL, DV, PD, FW, HW, test"),
    (S3, "Mask set (5/6 nm class)", "Hardware", 4000000, "Est."),
    (S3, "Test chip / MPW shuttle", "Hardware", 1000000, "Est."),
    (S3, "PCIe 6.0 controller + PHY IP", "Tools & IP", 3000000, "Est."),
    (S3, "DDR/LPDDR controller + PHY IP", "Tools & IP", 1200000, "Est."),
    (S3, "NAND (ONFI/Toggle) PHY IP", "Tools & IP", 800000, "Est."),
    (S3, "CPU cores + misc IP (LDPC, crypto-free)", "Tools & IP", 2500000, "Est."),
    (S3, "EDA tools, 2 years", "Tools & IP", 6000000, "Est. $3M/yr"),
    (S3, "Package design + ATE test development", "Services", 1500000, "Est."),
    (S3, "Silicon bring-up boards and validation", "Hardware", 1000000, "Est."),
    (S3, "Compliance: PCI-SIG, FCC/CE, UL", "Compliance", 300000, "Est."),
    (S3, "Production ramp NRE: fixtures, ATE programs", "Services", 500000, "Est."),
]
r = r0 + 2
n_first = r
for st, item, cat, cost, src in nre:
    cs.cell(r, 1, st); cs.cell(r, 2, item); cs.cell(r, 3, cat)
    c = cs.cell(r, 4, cost); c.number_format = money
    if not (isinstance(cost, str) and cost.startswith("=")):
        c.fill = inp
    cs.cell(r, 7, src).font = Font(size=9, color="5B6470")
    r += 1
n_last = r - 1

# ---- Program cost by stage ----
r0 = r + 2
title(r0, "4. Program cost by stage")
cats = ["People", "Hardware", "Services", "Tools & IP", "Compliance"]
header(r0 + 1, ["Stage", "Months", "People", "Hardware", "Services", "Tools & IP", "Compliance"])
cs.cell(r0 + 1, 8, "Total").font = bold
cs.cell(r0 + 1, 8).fill = hdr_fill
cs.cell(r0 + 1, 9, "Cumulative").font = bold
cs.cell(r0 + 1, 9).fill = hdr_fill
cs.column_dimensions["H"].width = 15
cs.column_dimensions["I"].width = 15
r = r0 + 2
s_first = r
for st, months in ((S01, 12), (S2, 9), (S3, 24)):
    cs.cell(r, 1, st)
    mc = cs.cell(r, 2, months); mc.fill = inp
    for j, cat in enumerate(cats):
        c = cs.cell(r, 3 + j, f'=SUMIFS($D${n_first}:$D${n_last},$A${n_first}:$A${n_last},$A{r},$C${n_first}:$C${n_last},"{cat}")')
        c.number_format = money
    t = cs.cell(r, 8, f"=SUM(C{r}:G{r})"); t.number_format = money; t.font = bold
    cu = cs.cell(r, 9, f"=SUM($H${s_first}:H{r})"); cu.number_format = money
    r += 1
cs.cell(r, 1, "Program total").font = bold
cs.cell(r, 2, f"=SUM(B{s_first}:B{r - 1})")
for j in range(6):
    c = cs.cell(r, 3 + j, f"=SUM({COL(3 + j)}{s_first}:{COL(3 + j)}{r - 1})")
    c.number_format = money
    c.font = bold
cs.cell(r + 2, 1, "Notes").font = bold
notes = ["Stage 2 is optional: it proves Gen6 on FPGAs. Going from stage 1 straight to the SoC saves its cost but gives the SoC no Gen6 board-level rehearsal.",
         "NAND dominates unit cost, so the NAND price input moves card cost more than anything else. TrendForce forecasts prices falling from 1Q27.",
         "SoC NRE assumes a 5/6 nm class node and licensed PCIe 6.0 / memory PHYs; an older node cuts masks and tools but may miss Gen6 PHY availability.",
         "People costs assume a dedicated team; Claude-assisted spec, RTL and test work reduces but does not remove these FTEs."]
for i, n in enumerate(notes):
    cs.cell(r + 3 + i, 1, n).font = Font(size=10)
cs.freeze_panes = "A4"

if os.environ.get("ONLY") == "drawings":          # re-import just the drawings sheet
    wb.remove(cs)
    out = os.path.join(HERE, "flash-card-drawings.xlsx")
else:
    out = os.path.join(HERE, "flash-card-drawings-costs.xlsx")
wb.save(out)
print("saved", out)
