#!/usr/bin/env python3
"""Build flash-card.kicad_pcb (rev B) from placement.json, pours.py and hw/jlcpcb/fab-spec.toml.

Created by Manish Gajjar and Claude (rev A Dec 11, rev B 2026-12-18). Run from hw/kicad/ with KiCad 7's Python:
  python3 placement.py && python3 make_board.py

Writes:
  flash-card.kicad_pcb   14-layer board: JLC141611-2313A stackup, named layers, outline, slice markers,
                         placement blocks (courtyard + fab text, both sides), heatsink holes (NPTH footprints),
                         PCIe x16 edge fingers (placeholder pads), every power/ground pour as a filled zone
  flash-card.kicad_pro   net classes (PCIe 85 ohm, NAND, DDR5, power) and net-name patterns
  flash-card.kicad_dru   JLCPCB limits + length/skew/coupling rules per package and link (gen_rules.py)
  drc.rpt                KiCad DRC on what exists today (pours, holes, fingers, outline)
Footprints for the ICs replace the placement blocks when the vendor ball maps arrive (routing is on hold).
"""
import json
import pathlib
import sys
import tomllib

import pcbnew

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pours  # noqa: E402
import gen_rules  # noqa: E402

FAB = tomllib.loads((HERE.parents[0] / "jlcpcb" / "fab-spec.toml").read_text())
MM = pcbnew.FromMM
P = json.loads((HERE / "placement.json").read_text())
L, W = P["board"]["L"], P["board"]["W"]
OUT = HERE / "flash-card.kicad_pcb"
b = pcbnew.BOARD()
b.SetCopperLayerCount(14)
NAMES = {"F.Cu": "L1.TOP", "In1.Cu": "L2.GND", "In2.Cu": "L3.SIG-H", "In3.Cu": "L4.SIG-V", "In4.Cu": "L5.GND",
         "In5.Cu": "L6.PWR-A", "In6.Cu": "L7.PWR-B", "In7.Cu": "L8.GND", "In8.Cu": "L9.PWR-C", "In9.Cu": "L10.GND",
         "In10.Cu": "L11.SIG-H", "In11.Cu": "L12.SIG-V", "In12.Cu": "L13.GND", "B.Cu": "L14.BOT"}
LID = {}
for std, nm in NAMES.items():
    lid = b.GetLayerID(std)
    LID[std] = lid
    b.SetLayerName(lid, nm)
ds = b.GetDesignSettings()
ds.SetBoardThickness(MM(round(sum(l["mm"] for l in FAB["stackup"]["layers"]), 3)))


def seg(layer, a, c, width=0.12):
    s = pcbnew.PCB_SHAPE(b)
    s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(pcbnew.VECTOR2I(MM(a[0]), MM(a[1])))
    s.SetEnd(pcbnew.VECTOR2I(MM(c[0]), MM(c[1])))
    s.SetLayer(layer)
    s.SetWidth(MM(width))
    b.Add(s)


def rect(layer, x, y, w, h, width=0.12):
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    for a, c in zip(pts, pts[1:]):
        seg(layer, a, c, width)


def text(layer, x, y, t, size, mirror=False):
    tx = pcbnew.PCB_TEXT(b)
    tx.SetText(t)
    tx.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    tx.SetLayer(layer)
    tx.SetTextSize(pcbnew.VECTOR2I(MM(size), MM(size)))
    tx.SetMirrored(mirror)
    b.Add(tx)


nets = {}


def net(name):
    if name not in nets:
        ni = pcbnew.NETINFO_ITEM(b, name)
        b.Add(ni)
        nets[name] = ni
    return nets[name]


# ---- outline, slice markers, placement blocks
rect(pcbnew.Edge_Cuts, 0, 0, L, W, 0.1)
x0, sw = P["board"]["slice_x0"], P["board"]["slice_w"]
for s in range(4):
    rect(pcbnew.Cmts_User, x0 + s * sw, 0, sw, W - 9, 0.08)
    text(pcbnew.Cmts_User, x0 + s * sw + sw / 2, W - 12, f"Slice {s}", 2.0)
text(pcbnew.Cmts_User, 160, W - 4.5, "AIRFLOW  <---  tail (x=312) to bracket (x=0)", 2.0)
for it in P["items"]:
    x, y, w, h = it["x"], it["y"], it["w"], it["h"]
    size = max(0.6, min(1.4, w / max(6, len(it["ref"]) * 1.2)))
    if it["kind"] == "keepout":
        rect(pcbnew.Dwgs_User, x, y, w, h)
        text(pcbnew.Dwgs_User, x + w / 2, y + h / 2, it["label"], 1.0)
        continue
    if it["kind"] == "hole":
        fp = pcbnew.FOOTPRINT(b)
        fp.SetReference(it["ref"])
        fp.SetValue("MountingHole_3.2mm_NPTH")
        fp.SetPosition(pcbnew.VECTOR2I(MM(x + w / 2), MM(y + h / 2)))
        pad = pcbnew.PAD(fp)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
        pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        pad.SetDrillSize(pcbnew.VECTOR2I(MM(it["d"]), MM(it["d"])))
        pad.SetSize(pcbnew.VECTOR2I(MM(it["d"]), MM(it["d"])))
        pad.SetLayerSet(pad.UnplatedHoleMask())
        pad.SetPosition(fp.GetPosition())
        fp.Add(pad)
        b.Add(fp)
        for lay in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            rect(lay, x, y, w, h, 0.05)
        continue
    top = it["side"] == "top"
    rect(pcbnew.F_CrtYd if top else pcbnew.B_CrtYd, x, y, w, h)
    text(pcbnew.F_Fab if top else pcbnew.B_Fab, x + w / 2, y + h / 2, it["ref"], size, mirror=not top)
    if it.get("heatsink"):
        hx, hy, hw, hh = it.get("hs_full") or it["heatsink"]
        rect(pcbnew.Dwgs_User, hx, hy, hw, hh, 0.2)
        text(pcbnew.Dwgs_User, hx + hw / 2, hy + 2, f"heatsink {it['ref']}", 1.0)

# ---- PCIe x16 edge fingers (PLACEHOLDER pads: replace with Connector_PCBEdge:BUS_PCIexpress_x16 from the
#      KiCad library, CEM-accurate positions and the key notch, before release)
EDGE_NETS = {("B", 1): "+12V_SLOT_IN", ("B", 2): "+12V_SLOT_IN", ("B", 3): "+12V_SLOT_IN",
             ("A", 2): "+12V_SLOT_IN", ("A", 3): "+12V_SLOT_IN", ("A", 9): "+3V3_SLOT", ("A", 10): "+3V3_SLOT",
             ("B", 8): "+3V3_SLOT", ("B", 10): "+3V3_AUX_SLOT"}
for p_ in (4, 12, 15, 18, 19, 22, 23, 26, 27, 30, 31, 34, 35, 38, 39, 42, 43, 46, 47, 50, 51, 54, 55, 58, 59, 62, 63,
           66, 67, 70, 71, 74, 75, 78, 79, 82):
    EDGE_NETS[("A", p_)] = "GND"
for p_ in (4, 7, 13, 16, 17, 20, 21, 24, 25, 28, 29, 32, 33, 36, 37, 40, 41, 44, 45, 48, 49, 52, 53, 56, 57, 60, 61,
           64, 65, 68, 69, 72, 73, 76, 77, 80):
    EDGE_NETS[("B", p_)] = "GND"
fp = pcbnew.FOOTPRINT(b)
fp.SetReference("J0")
fp.SetValue("PCIe x16 edge (placeholder)")
fp.SetPosition(pcbnew.VECTOR2I(MM(41.0), MM(W)))
for side, lay in (("B", pcbnew.F_Cu), ("A", pcbnew.B_Cu)):   # B side = component (top) side in CEM
    for p_ in range(1, 83):
        xx = 42.0 + (p_ - 1) * 1.0 + (2.0 if p_ >= 12 else 0.0)
        pad = pcbnew.PAD(fp)
        pad.SetNumber(f"{side}{p_}")
        pad.SetAttribute(pcbnew.PAD_ATTRIB_CONN)
        pad.SetShape(pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(pcbnew.VECTOR2I(MM(0.7), MM(4.0)))
        ls = pcbnew.LSET()
        ls.AddLayer(lay)
        ls.AddLayer(pcbnew.F_Mask if lay == pcbnew.F_Cu else pcbnew.B_Mask)
        pad.SetLayerSet(ls)
        pad.SetPos0(pcbnew.VECTOR2I(MM(xx - 41.0), MM(-2.6)))      # footprint-relative (KiCad 7)
        pad.SetPosition(pcbnew.VECTOR2I(MM(xx), MM(W - 2.6)))
        fp.Add(pad)
        nm = EDGE_NETS.get((side, p_))
        if nm:
            pad.SetNet(net(nm))
b.Add(fp)

# ---- pours
for zd in pours.ZONES:
    for (ax, ay, cx, cy) in zd["rects"]:
        z = pcbnew.ZONE(b)
        z.SetLayer(LID[zd["layer"]])
        z.SetNet(net(zd["net"]))
        o = z.Outline()
        o.NewOutline()
        for px, py in ((ax, ay), (cx, ay), (cx, cy), (ax, cy)):
            o.Append(MM(px), MM(py))
        z.SetAssignedPriority(0 if zd["kind"] == "gnd" else 1)
        z.SetLocalClearance(MM(pours.CLEARANCE if zd["kind"] != "gnd" else 0.25))
        z.SetMinThickness(MM(0.2))
        z.SetThermalReliefGap(MM(0.25))
        z.SetThermalReliefSpokeWidth(MM(0.4))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL if zd["kind"] != "gnd" else pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
        z.SetZoneName(f"{zd['net']}@{NAMES[zd['layer']]}")
        b.Add(z)
pcbnew.SaveBoard(str(OUT), b)


# ---- stackup (KiCad 7's Python API cannot set it; written into (setup) as fpga-pcb's build.py does)
def write_stackup(path):
    rows, d = ['(layer "F.Mask" (type "Top Solder Mask") (thickness 0.015) (epsilon_r 3.8))'], 0
    for l in FAB["stackup"]["layers"]:
        if l["type"] == "copper":
            rows.append(f'(layer "{l["name"]}" (type "copper") (thickness {l["mm"]}))')
        else:
            d += 1
            rows.append(f'(layer "dielectric {d}" (type "{l["type"]}") (thickness {l["mm"]}) '
                        f'(material "{l["material"]}") (epsilon_r {l["er"]}) (loss_tangent 0.02))')
    rows += ['(layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.015) (epsilon_r 3.8))',
             '(copper_finish "ENIG")', "(dielectric_constraints yes)", "(edge_connector bevelled)"]
    t = path.read_text()
    assert "(stackup" not in t and t.count("(setup\n") == 1
    path.write_text(t.replace("(setup\n", "(setup\n    (stackup\n      " + "\n      ".join(rows) + "\n    )\n"))


write_stackup(OUT)
gen_rules.write(HERE)
b2 = pcbnew.LoadBoard(str(OUT))                  # loads flash-card.kicad_pro (net classes) and .kicad_dru
b2.BuildConnectivity()
pcbnew.ZONE_FILLER(b2).Fill(b2.Zones())
pcbnew.SaveBoard(str(OUT), b2)
pcbnew.WriteDRCReport(b2, str(HERE / "drc.rpt"), pcbnew.EDA_UNITS_MILLIMETRES, True)
filled = sum(1 for z in b2.Zones() if z.IsFilled())
area = {}
for z in b2.Zones():
    for lid in z.GetLayerSet().Seq():
        a = z.GetFilledArea() / 1e12 if hasattr(z, "GetFilledArea") else 0
        nm = z.GetNetname()
        area[nm] = area.get(nm, 0) + a
print(f"saved {OUT.name}: {len(P['items'])} placement items, {len(list(b2.Zones()))} zones ({filled} filled), "
      f"{len(nets)} nets, thickness {pcbnew.ToMM(b2.GetDesignSettings().GetBoardThickness()):.3f} mm")
(HERE / "copper_area.json").write_text(json.dumps({k: round(v, 1) for k, v in sorted(area.items())}, indent=1))
