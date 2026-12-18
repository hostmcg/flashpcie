#!/usr/bin/env python3
"""Routing-style gate for the flash card: Manhattan geometry, P/N side by side, equal length per package/link/byte.

Created by Manish Gajjar and Claude, 2026-12-18. Run on any routed revision (KiCad 7 Python):
  python3 hw/kicad/check_routing.py hw/kicad/flash-card.kicad_pcb

KiCad's DRC checks widths, gaps, uncoupled length and skew (flash-card.kicad_dru). This script checks what DRC
cannot express:
  1. Manhattan: every PCIe/NAND/DDR5 segment runs at 0 or 90 degrees; 45-degree segments are allowed only as
     corner chamfers no longer than [routing].corner_chamfer_max_mm; no arcs.
  2. Side by side: along each P/N pair, the centre-to-centre distance stays at width + gap (+/-10 %) except
     within [routing].pcie_uncoupled_max_mm near the pads.
  3. Equal length: per package (NAND), per link (PCIe), per byte (DDR5) groups, the spread of routed lengths
     (track + via barrel) within the fab-spec skew limit.
Exit code 1 on any violation.
"""
import collections
import fnmatch
import math
import pathlib
import re
import sys
import tomllib

import pcbnew

HERE = pathlib.Path(__file__).resolve().parent
FAB = tomllib.loads((HERE.parents[0] / "jlcpcb" / "fab-spec.toml").read_text())
R = FAB["routing"]
HS = ("*PCIE_*", "*MCIO_*", "*EXP_S*", "*REFCLK*", "*NAND_S*", "*DDR_S*")


def groups(name):
    g = []
    m = re.search(r"NAND_S(\d)_CH(\d+)_", name)
    if m and "_RB" not in name:
        s, c = int(m[1]), int(m[2])
        g.append((f"NAND pkg N{s*6 + c//2}", R["nand_package_skew_max_mm"]))
    m = re.search(r"((PCIE_UP|PCIE_S\d_DN|MCIO_[AB]|EXP_S\d))_(TX|RX)(\d+)_([PN])$", name)
    if m:
        g.append((f"{m[1]} link", R["pcie_link_skew_max_mm"]))
        g.append((f"{m[1]}_{m[3]}{m[4]} pair", R["pcie_pair_skew_max_mm"]))
    m = re.search(r"DDR_S(\d)_D(\d)_B(\d)_", name)
    if m:
        g.append((f"DDR5 S{m[1]} D{m[2]} byte {m[3]}", R["ddr5_byte_skew_max_mm"]))
    return g


def main(path):
    b = pcbnew.LoadBoard(path)
    thick = pcbnew.ToMM(b.GetDesignSettings().GetBoardThickness())
    seg_by_net = collections.defaultdict(list)
    length = collections.Counter()
    errs = collections.Counter()
    examples = collections.defaultdict(list)
    n_hs = 0
    for t in b.GetTracks():
        nm = t.GetNetname()
        hs = any(fnmatch.fnmatch(nm, p) for p in HS)
        if t.GetClass() == "PCB_VIA":
            length[nm] += thick * 0.5                 # average barrel used between layer pairs
            continue
        L_ = pcbnew.ToMM(t.GetLength())
        length[nm] += L_
        if not hs:
            continue
        n_hs += 1
        if t.GetClass() == "PCB_ARC":
            errs["arc"] += 1
            examples["arc"].append(nm)
            continue
        s, e = t.GetStart(), t.GetEnd()
        ang = math.degrees(math.atan2(e.y - s.y, e.x - s.x)) % 180
        if min(abs(ang - a) for a in (0, 90, 180)) < 0.5:
            pass
        elif min(abs(ang - a) for a in (45, 135)) < 0.5 and L_ <= R["corner_chamfer_max_mm"]:
            pass
        else:
            errs["non-Manhattan"] += 1
            examples["non-Manhattan"].append(f"{nm} {ang:.1f} deg {L_:.2f} mm")
        seg_by_net[nm].append((s, e, t.GetLayer(), pcbnew.ToMM(t.GetWidth())))
    # side by side
    for nm, segs in seg_by_net.items():
        if not nm.endswith("_P"):
            continue
        mate = seg_by_net.get(nm[:-2] + "_N")
        if not mate:
            continue
        w = segs[0][3]
        want = w + R.get("pair_gap_mm", 5.0 * 0.0254)
        apart = 0.0
        for s, e, lay, _ in segs:
            n = max(2, int(pcbnew.ToMM((e - s).EuclideanNorm()) / 0.25))
            for k in range(n):
                px = s.x + (e.x - s.x) * k / n
                py = s.y + (e.y - s.y) * k / n
                dmin = min(_pt_seg(px, py, a, c) for a, c, l2, _ in mate if l2 == lay) if any(
                    l2 == lay for *_x, l2, _w in mate) else 1e9
                if abs(pcbnew.ToMM(dmin) - want) > 0.1 * want:
                    apart += pcbnew.ToMM((e - s).EuclideanNorm()) / n
        if apart > R["pcie_uncoupled_max_mm"]:
            errs["pair apart"] += 1
            examples["pair apart"].append(f"{nm[:-2]} {apart:.2f} mm")
    # equal length groups
    gl = collections.defaultdict(dict)
    for nm, L_ in length.items():
        for g, lim in groups(nm):
            gl[(g, lim)][nm] = L_
    for (g, lim), m in gl.items():
        if len(m) > 1 and max(m.values()) - min(m.values()) > lim:
            errs["length group"] += 1
            examples["length group"].append(f"{g}: spread {max(m.values()) - min(m.values()):.3f} > {lim} mm")
    print(f"{path}: {n_hs} high-speed segments, {len(gl)} length groups checked")
    if n_hs == 0:
        print("no high-speed routing yet (routing on hold until the ball maps arrive): nothing to check")
    for k, v in errs.items():
        print(f"  {k}: {v}  e.g. {examples[k][:3]}")
    return 1 if errs else 0


def _pt_seg(px, py, a, c):
    ax, ay, cx, cy = a.x, a.y, c.x, c.y
    dx, dy = cx - ax, cy - ay
    if dx == dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else str(HERE / "flash-card.kicad_pcb")))
