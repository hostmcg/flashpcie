#!/usr/bin/env python3
"""DC IR drop of every power rail over its rev B pour shapes (hw/kicad/pours.py).

Created by Manish Gajjar and Claude, 2026-12-18.

  python3 sim/pdn/ir_drop.py [--cell 0.5] [--out sim/pdn/results]

Each rail's pours are rasterised per layer (0.5 mm cells). Cells conduct in-plane with the layer's sheet
resistance (JLC141611-2313A: 30 um inner, 35 um outer). Where two layers of the same net overlap they are joined
through a via grid (one 0.3 mm via per 2 x 2 mm, 18 um plating). The regulator output area is held at the set
voltage on every layer under it; each load draws its current uniformly over its area. Solves the sparse
Kirchhoff system and reports the drop at the worst load cell, the spread across each load, and the effective
copper resistance for the SPICE rail decks.
"""
import argparse
import json
import math
import pathlib
import sys

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hw" / "kicad"))
import pours  # noqa: E402

RHO = 1.72e-8
VIA_D, VIA_T, VIA_PITCH = 0.3e-3, 18e-6, 2.0          # m, m, mm
LAYER_Z = {n: i for i, n in enumerate(pours.LAYERS)}  # index for via length estimate (~0.113 mm per layer)


def rail_family(net):
    import re
    return re.sub(r"_S\d$", "", net)


def solve(net, spec, cell):
    zs = [z for z in pours.ZONES if z["net"] == net]
    layers = sorted({z["layer"] for z in zs}, key=lambda n: LAYER_Z[n])
    xs = [r[0] for z in zs for r in z["rects"]] + [r[2] for z in zs for r in z["rects"]]
    ys = [r[1] for z in zs for r in z["rects"]] + [r[3] for z in zs for r in z["rects"]]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    nx, ny = int(math.ceil((x1 - x0) / cell)), int(math.ceil((y1 - y0) / cell))
    masks = {}
    for lay in layers:
        m = np.zeros((nx, ny), bool)
        for z in zs:
            if z["layer"] != lay:
                continue
            for a, b, c, d in z["rects"]:
                i0, i1 = int(round((a - x0) / cell)), int(round((c - x0) / cell))
                j0, j1 = int(round((b - y0) / cell)), int(round((d - y0) / cell))
                m[i0:i1, j0:j1] = True
        masks[lay] = m
    # numbering
    idx = {}
    for lay in layers:
        for i, j in zip(*np.nonzero(masks[lay])):
            idx[(lay, i, j)] = len(idx)
    n = len(idx)
    rows, cols, vals = [], [], []

    def G(a, b, g):
        rows.extend((a, b, a, b)); cols.extend((a, b, b, a)); vals.extend((g, g, -g, -g))

    for (lay, i, j), k in idx.items():
        g = 1.0 / pours.SHEET[lay]                      # square cells: G = 1/Rsheet
        for di, dj in ((1, 0), (0, 1)):
            kk = idx.get((lay, i + di, j + dj))
            if kk is not None:
                G(k, kk, g)
    # vias between consecutive layers of the net where both exist
    per_cell = (cell / VIA_PITCH) ** 2
    for la, lb in zip(layers, layers[1:]):
        h = 0.113e-3 * abs(LAYER_Z[lb] - LAYER_Z[la])
        r_via = RHO * h / (math.pi * VIA_D * VIA_T)
        both = masks[la] & masks[lb]
        for i, j in zip(*np.nonzero(both)):
            G(idx[(la, i, j)], idx[(lb, i, j)], per_cell / r_via)
    A = sp.csr_matrix((vals, (rows, cols)), shape=(n, n)).tolil()
    b = np.zeros(n)

    def cells_in(rect):
        a, bb, c, d = rect
        out = []
        for (lay, i, j), k in idx.items():
            cx, cy = x0 + (i + 0.5) * cell, y0 + (j + 0.5) * cell
            if a <= cx <= c and bb <= cy <= d:
                out.append(k)
        return out

    load_cells = []
    for rect, amps in spec["loads"]:
        ks = cells_in(rect)
        if not ks:
            raise SystemExit(f"{net}: load {rect} touches no copper")
        for k in ks:
            b[k] -= amps / len(ks)
        load_cells.append((rect, amps, ks))
    src = cells_in(spec["src"])
    if not src:
        raise SystemExit(f"{net}: source {spec['src']} touches no copper")
    big = 1e6
    for k in src:                                       # Dirichlet via a stiff tie to V
        A[k, k] += big
        b[k] += big * spec["v"]
    V = spl.spsolve(A.tocsc(), b)
    res = dict(net=net, layers=layers, v=spec["v"], i_total=sum(a for _, a, _ in load_cells), loads=[])
    worst = 0.0
    for rect, amps, ks in load_cells:
        d = spec["v"] - V[ks]
        res["loads"].append(dict(rect=rect, amps=amps, drop_max_mV=float(d.max() * 1e3),
                                 drop_mean_mV=float(d.mean() * 1e3), spread_mV=float((d.max() - d.min()) * 1e3)))
        worst = max(worst, d.max())
    res["drop_worst_mV"] = float(worst * 1e3)
    if spec.get("sense"):
        sk = cells_in(spec["sense"])
        d_sense = spec["v"] - V[sk].mean()
        res["drop_after_sense_mV"] = float((worst - d_sense) * 1e3)   # what remote sense cannot remove
    i_tot = res["i_total"]
    d_mean = np.average([l["drop_mean_mV"] for l in res["loads"]], weights=[l["amps"] for l in res["loads"]])
    res["r_eff_mohm"] = float(d_mean / i_tot)
    res["p_loss_w"] = float(sum(a * l["drop_mean_mV"] * 1e-3 for (_, a, _), l in zip(load_cells, res["loads"])))
    fam = rail_family(net)
    res["budget_mV"] = pours.BUDGET_MV.get(fam)
    key = res.get("drop_after_sense_mV", res["drop_worst_mV"])
    res["verdict"] = "pass" if res["budget_mV"] is None or key <= res["budget_mV"] else "FAIL"
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cell", type=float, default=0.5)
    ap.add_argument("--out", default="sim/pdn/results")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    allres = {}
    print("| Rail | Layers | Current | Worst drop | After remote sense | Budget | R eff | Loss | Verdict |")
    print("|---|---|---|---|---|---|---|---|---|")
    for net, spec in pours.RAILS.items():
        r = solve(net, spec, a.cell)
        allres[net] = r
        aft = f"{r['drop_after_sense_mV']:.1f} mV" if "drop_after_sense_mV" in r else "—"
        print(f"| {net} | {'+'.join(x.replace('.Cu', '') for x in r['layers'])} | {r['i_total']:.1f} A | "
              f"{r['drop_worst_mV']:.1f} mV | {aft} | {r['budget_mV']} mV | {r['r_eff_mohm']:.3f} mΩ | "
              f"{r['p_loss_w']:.3f} W | {r['verdict']} |")
    (out / "ir_drop.json").write_text(json.dumps(allres, indent=1))


if __name__ == "__main__":
    main()
