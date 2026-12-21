#!/usr/bin/env python3
"""Steady-state board + airflow thermal model for the flash card (compact CFD substitute).

Created by Manish Gajjar and Claude, 2026-12-18.

  python3 sim/thermal/thermal.py <placement.json> [--inlet 35] [--cfm 18] [--mix 1e-3] [--tag name] [--out dir]

Grid: 2 mm cells over the 312 x 111 mm board. Four node layers, solved as one sparse linear system:
  B  the PCB (in-plane conduction from its copper),
  P  the aluminium backplate (thermal pads to the bottom-side NAND, convection to its outer air),
  A  air over the top side, flowing from the tail (x=312) to the bracket (x=0), upwind advection, lateral
     mixing between 2 mm lanes (eddy diffusivity `mix`, cut to 5 % inside heatsink fins, which channel the air),
  C  air over the backplate (15 % of the flow).
Parts with heatsinks (FPGA, switch) get a junction node J and a heatsink-base node H:
  J -(Rjc+Rtim)- H -(Rsa spread over the fin footprint)- air,  J -(Rjb spread over the footprint)- board.
Every other part puts its power into the board under its footprint (and from there to air).

Every parameter is in PARAMS and printed with the results; the ones that matter most (Rsa, airflow, mixing)
are swept in run.sh. This is a first-order model for comparing floorplans, not a sign-off CFD.
"""
import argparse
import json
import pathlib

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spl

PARAMS = dict(
    dx=2.0,                 # mm
    kt_board=0.134,         # W/K per square: 14 layers, 0.43 mm Cu total, ~80 % fill (390 W/mK)
    kt_plate=0.200,         # W/K per square: 1 mm aluminium backplate
    h_top=15.0,             # W/m2K, board/component surfaces to top air (forced, ~1.9 m/s)
    h_plate=25.0,           # W/m2K, backplate outer face to its air
    g_pad=3.0 / 1.0e-3,     # W/m2K: 1 mm gap pad, 3 W/mK, NAND to backplate
    g_gap=0.026 / 2.0e-3,   # W/m2K: 2 mm air gap board to backplate elsewhere
    top_frac=0.85,          # share of the slot airflow over the top side (heatsink side)
    ch_h=30e-3,             # m, top channel height (dual slot minus board)
    r_tim=0.08,             # K/W, heatsink TIM on a 32-35 mm lid/die
    # NAND package model (Dec 20). "board": T = board under it + P x 1 K/W (rev A/B, pessimistic: ignores the
    # case-to-backplate path). "node": each package is its own node, joined to the board through its balls
    # (r_jb) and to the backplate through its top case and the gap pad (r_jc + pad). The 70 C limit is a CASE
    # limit, so the reported T is the case: node minus P x r_jc share. r_jb / r_jc are generic 14x18 BGA
    # values until the NAND datasheet arrives (SC5); thermal sweep checks 4-10 and 1-4 K/W.
    nand_model="node",      # default since Dec 20 (rev C); "board" reproduces the rev A/B numbers
    r_jb_nand=6.0,          # K/W, junction to board through the balls (JEDEC theta-JB class value)
    r_jc_nand=2.0,          # K/W, junction to top case
)
# Rev C cooling (Dec 20): the mechanical stack that holds NAND case <= 70 C up to 45 C inlet (S9 section 8)
REVC = dict(kt_plate=0.58,          # 1.5 mm copper backplate (390 W/mK)
            g_pad=6.0 / 0.5e-3)     # 0.5 mm, 6 W/mK NAND gap pads
REVC_H_PLATE = 100.0                # ribbed backplate outer face in the ducted bottom channel
REVC_TOP_FRAC = 0.70                # bottom duct takes 30 % of the slot airflow
RHO_CP = 1.16 * 1005.0      # J/m3K air at ~40 C
CFM = 4.719e-4              # m3/s
LIMITS = {"fpga": 100.0, "switch": 105.0, "nand": 70.0, "dram": 85.0, "vrm": 105.0}


def full_package(P, pad_k=3.0, pad_t=1.0e-3):
    """Cooling package 'full': one heatsink per slice spanning the FPGA, its VRMs and its DDR5 (thermal pads on the
    VRMs and DRAMs), and the switch heatsink extended over its core VRM. Fin resistance scales with fin footprint
    (R ~ area^-0.8 from the 38 x 38 mm, 1.5 K/W reference), plus 0.1 K/W base spreading."""
    items = P["items"]
    for it in items:
        if it["kind"] == "fpga" or it["ref"] == "U1":
            if it["ref"] == "U1":
                mates = [m for m in items if m["ref"] in ("VR40", "VR42")]
            else:
                mates = [m for m in items if m["zone"] == it["zone"] and m["kind"] in ("vrm", "dram")
                         and m["side"] == "top"]
            box = [it] + mates
            x0 = min(b["x"] for b in box) - 1; y0 = min(b["y"] for b in box) - 1
            x1 = max(b["x"] + b["w"] for b in box) + 1; y1 = max(b["y"] + b["h"] for b in box) + 1
            it["heatsink"] = it.get("hs_full") or [x0, y0, x1 - x0, y1 - y0]
            x0, y0, w_, h_ = it["heatsink"]; x1, y1 = x0 + w_, y0 + h_
            it["r_sa"] = 1.5 * ((x1 - x0) * (y1 - y0) / (38 * 38)) ** -0.8 + 0.1
            it["pads"] = [[m["x"], m["y"], m["w"], m["h"], pad_k * m["w"] * m["h"] * 1e-6 / pad_t] for m in mates]
    return P


def solve(placement, inlet=35.0, cfm=18.0, mix=1e-3, params=PARAMS, package="base", h_plate=None, top_frac=None):
    p = dict(params)
    if h_plate:
        p["h_plate"] = h_plate
    if top_frac:
        p["top_frac"] = top_frac
    P = json.loads(pathlib.Path(placement).read_text())
    if package == "full":
        P = full_package(P)
    Lb, Wb = P["board"]["L"], P["board"]["W"]
    dx = p["dx"]
    nx, ny = int(round(Lb / dx)), int(round(Wb / dx))
    dy = Wb / ny
    area = dx * dy * 1e-6
    N = nx * ny
    iB, iP, iA, iC = 0, N, 2 * N, 3 * N
    items = P["items"]
    hs_items = [it for it in items if it["kind"] == "fpga" or it["ref"] == "U1"]
    nJ = len(hs_items)
    iJ, iH = 4 * N, 4 * N + nJ
    iNd = 4 * N + 2 * nJ                       # NAND nodes (node mode)
    nand_items = [it for it in items if it["kind"] == "nand"]
    node_mode = p.get("nand_model") == "node"
    n = iNd + (len(nand_items) if node_mode else 0)
    rows, cols, vals = [], [], []
    rhs = np.zeros(n)

    def G(a, b, g):              # conductance between unknowns a and b
        rows.extend((a, b, a, b)); cols.extend((a, b, b, a)); vals.extend((g, g, -g, -g))

    def idx(i, j):
        return j * nx + i

    def cells(x, y, w, h):
        i0, i1 = int(np.floor(x / dx)), int(np.ceil((x + w) / dx))
        j0, j1 = int(np.floor(y / dy)), int(np.ceil((y + h) / dy))
        return [(i, j) for i in range(max(i0, 0), min(i1, nx)) for j in range(max(j0, 0), min(j1, ny))]

    # masks
    pad = np.zeros((nx, ny), bool)
    fins = np.zeros((nx, ny), bool)
    for it in nand_items:
        if node_mode:
            break
        for i, j in cells(it["x"], it["y"], it["w"], it["h"]):
            pad[i, j] = True
    hs_cells = []
    for it in hs_items:
        hx, hy, hw, hh = it.get("heatsink") or [it["x"] + it["w"] / 2 - 19, it["y"] + it["h"] / 2 - 19, 38, 38]
        c = cells(hx, hy, hw, hh)
        hs_cells.append(c)
        for i, j in c:
            fins[i, j] = True
    # air mass flow per lane (W/K)
    q = cfm * CFM
    mcp_top = q * p["top_frac"] * RHO_CP / ny
    mcp_bot = q * (1 - p["top_frac"]) * RHO_CP / ny
    g_mix_open = RHO_CP * mix * (dx * 1e-3 * p["ch_h"]) / (dy * 1e-3)
    for j in range(ny):
        for i in range(nx):
            k = idx(i, j)
            if i + 1 < nx:
                G(iB + k, iB + idx(i + 1, j), p["kt_board"] * dy / dx)
                G(iP + k, iP + idx(i + 1, j), p["kt_plate"] * dy / dx)
            if j + 1 < ny:
                G(iB + k, iB + idx(i, j + 1), p["kt_board"] * dx / dy)
                G(iP + k, iP + idx(i, j + 1), p["kt_plate"] * dx / dy)
                gm = g_mix_open * (0.05 if (fins[i, j] or fins[i, j + 1]) else 1.0)
                G(iA + k, iA + idx(i, j + 1), gm)
                G(iC + k, iC + idx(i, j + 1), g_mix_open)
            G(iB + k, iA + k, p["h_top"] * area)                                  # board -> top air
            G(iB + k, iP + k, (p["g_pad"] if pad[i, j] else p["g_gap"]) * area)   # board -> backplate
            G(iP + k, iC + k, p["h_plate"] * area)                                # backplate -> its air
            # advection: air cell receives mcp*(T_upstream - T_self); upstream is i+1 (tail side)
            for base, mcp in ((iA, mcp_top), (iC, mcp_bot)):
                rows.append(base + k); cols.append(base + k); vals.append(mcp)
                if i + 1 < nx:
                    rows.append(base + k); cols.append(base + idx(i + 1, j)); vals.append(-mcp)
                else:
                    rhs[base + k] += mcp * inlet
    # heat sources
    for m, it in enumerate(nand_items if node_mode else []):
        Nd = iNd + m
        rhs[Nd] += it.get("power_w", 0.0)
        c = cells(it["x"], it["y"], it["w"], it["h"])
        g_pad_pkg = p["g_pad"] * it["w"] * it["h"] * 1e-6           # W/K through the pad over the package
        side_plate = it["side"] == "bottom"
        for i, j in c:
            G(Nd, iB + idx(i, j), (1.0 / p["r_jb_nand"]) / len(c))
            # top case: to the backplate through the pad (bottom side) or to top air (top side, no heatsink)
            g_case = 1.0 / (p["r_jc_nand"] + 1.0 / g_pad_pkg) if side_plate else \
                1.0 / (p["r_jc_nand"] + 1.0 / (p["h_top"] * it["w"] * it["h"] * 1e-6))
            G(Nd, (iP if side_plate else iA) + idx(i, j), g_case / len(c))
    for it in items:
        pw = it.get("power_w", 0.0)
        if pw <= 0 or it in hs_items or (node_mode and it["kind"] == "nand"):
            continue
        c = cells(it["x"], it["y"], it["w"], it["h"])
        for i, j in c:
            rhs[iB + idx(i, j)] += pw / len(c)
    for m, it in enumerate(hs_items):
        J, H = iJ + m, iH + m
        rhs[J] += it["power_w"]
        G(J, H, 1.0 / (it.get("r_jc", 0.15) + p["r_tim"]))
        cb = cells(it["x"], it["y"], it["w"], it["h"])
        for i, j in cb:
            G(J, iB + idx(i, j), (1.0 / it.get("r_jb", 3.0)) / len(cb))
        r_sa = it.get("r_sa", 1.5 if it["kind"] == "fpga" else 1.9)
        for i, j in hs_cells[m]:
            G(H, iA + idx(i, j), (1.0 / r_sa) / len(hs_cells[m]))
        for px, py, pw_, ph_, g in it.get("pads", []):
            cp = cells(px, py, pw_, ph_)
            for i, j in cp:
                G(H, iB + idx(i, j), g / len(cp))
    A = sp.csr_matrix((vals, (rows, cols)), shape=(n, n))
    T = spl.spsolve(A.tocsc(), rhs)
    TB = T[iB:iB + N].reshape(ny, nx)
    TA = T[iA:iA + N].reshape(ny, nx)
    res = {"inlet": inlet, "cfm": cfm, "mix": mix, "parts": {}}
    for m, it in enumerate(hs_items):
        kind = "switch" if it["ref"] == "U1" else "fpga"
        hc = hs_cells[m]
        t_in = float(np.mean([TA[j, min(i + 1, nx - 1)] for i, j in hc if i == max(ii for ii, _ in hc)]))
        res["parts"][it["ref"]] = dict(kind=kind, Tj=float(T[iJ + m]), T_air_in=t_in, limit=LIMITS[kind])
    TP = T[iP:iP + N].reshape(ny, nx)
    for m, it in enumerate(nand_items if node_mode else []):
        c = cells(it["x"], it["y"], it["w"], it["h"])
        tj = float(T[iNd + m])
        tcase_side = float(np.mean([TP[j, i] for i, j in c])) if it["side"] == "bottom" else \
            float(np.mean([TA[j, i] for i, j in c]))
        g_pad_pkg = p["g_pad"] * it["w"] * it["h"] * 1e-6
        r_out = 1.0 / g_pad_pkg if it["side"] == "bottom" else 1.0 / (p["h_top"] * it["w"] * it["h"] * 1e-6)
        # case sits on the path junction -> r_jc -> case -> r_out -> plate/air
        t_case = tcase_side + (tj - tcase_side) * r_out / (p["r_jc_nand"] + r_out)
        res["parts"][it["ref"]] = dict(kind="nand", T=t_case, Tj=tj, limit=LIMITS["nand"])
    for it in items:
        if it["kind"] in ("dram", "vrm") or (it["kind"] == "nand" and not node_mode):
            c = cells(it["x"], it["y"], it["w"], it["h"])
            tb = float(np.mean([TB[j, i] for i, j in c]))
            r_add = {"nand": 1.0, "dram": 5.0, "vrm": 8.0}[it["kind"]]
            res["parts"][it["ref"]] = dict(kind=it["kind"], T=tb + it.get("power_w", 0) * r_add,
                                           limit=LIMITS[it["kind"]])
    res["air_exit_max"] = float(TA[:, 0].max())
    res["air_exit_mean"] = float(TA[:, 0].mean())
    res["board_max"] = float(TB.max())
    res["total_w"] = float(sum(it.get("power_w", 0) for it in items))
    return res, TB, TA, (nx, ny, dx, dy)


def margins(res):
    out = {}
    for kind in ("fpga", "switch", "nand", "dram", "vrm"):
        ps = {r: v for r, v in res["parts"].items() if v["kind"] == kind}
        if not ps:
            continue
        key = "Tj" if kind in ("fpga", "switch") else "T"
        worst = max(ps, key=lambda r: ps[r][key])
        out[kind] = dict(worst=worst, T=ps[worst][key], limit=ps[worst]["limit"],
                         margin=ps[worst]["limit"] - ps[worst][key])
    return out


def plot(placement, TB, TA, grid, path, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    nx, ny, dx, dy = grid
    P = json.loads(pathlib.Path(placement).read_text())
    fig, axs = plt.subplots(2, 1, figsize=(12, 8.4))
    vmin = min(TB.min(), TA.min())
    vmax = max(TB.max(), TA.max())
    for ax, data, lab in ((axs[0], TA, "Air over the top side"), (axs[1], TB, "PCB")):
        im = ax.imshow(data, origin="upper", extent=[0, nx * dx, ny * dy, 0], cmap="inferno", vmin=vmin, vmax=vmax,
                       aspect="equal")
        for it in P["items"]:
            if it["side"] in ("top", "both") and it["kind"] in ("fpga", "ic", "vrm", "dram", "cap"):
                ax.add_patch(Rectangle((it["x"], it["y"]), it["w"], it["h"], fill=False, ec="#ffffff", lw=0.6,
                                       alpha=0.8))
                if it["kind"] in ("fpga",) or it["ref"] == "U1":
                    ax.text(it["x"] + it["w"] / 2, it["y"] + it["h"] / 2, it["ref"], color="white", ha="center",
                            va="center", fontsize=8)
        ax.set_title(f"{title}: {lab} (°C)  airflow ← from the tail", fontsize=9, loc="left")
        ax.set_xlabel("x from bracket, mm")
        fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("placement")
    ap.add_argument("--inlet", type=float, default=35.0)
    ap.add_argument("--cfm", type=float, default=18.0)
    ap.add_argument("--mix", type=float, default=1e-3)
    ap.add_argument("--tag", default="run")
    ap.add_argument("--out", default="sim/thermal/results")
    ap.add_argument("--package", default="base", choices=["base", "full"])
    ap.add_argument("--h-plate", type=float, default=None)
    ap.add_argument("--top-frac", type=float, default=None)
    ap.add_argument("--nand-model", default=None, choices=["board", "node"])
    ap.add_argument("--cooling", default=None, choices=["revC"],
                    help="revC: full package + bottom duct (30 %% of the air under the card), 1.5 mm copper "
                         "ribbed backplate (h 100), 0.5 mm 6 W/mK NAND pads")
    a = ap.parse_args()
    prm = dict(PARAMS)
    if a.nand_model:
        prm["nand_model"] = a.nand_model
    if a.cooling == "revC":
        a.package = "full"
        prm.update(REVC)
        a.h_plate = a.h_plate or REVC_H_PLATE
        a.top_frac = a.top_frac or REVC_TOP_FRAC
    res, TB, TA, grid = solve(a.placement, a.inlet, a.cfm, a.mix, params=prm, package=a.package, h_plate=a.h_plate,
                              top_frac=a.top_frac)
    res["cooling"], res["nand_model"] = a.cooling, prm["nand_model"]
    res["top_frac"] = a.top_frac or PARAMS["top_frac"]
    res["package"], res["h_plate"] = a.package, a.h_plate or PARAMS["h_plate"]
    res["margins"] = margins(res)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{a.tag}.json").write_text(json.dumps(res, indent=1))
    plot(a.placement, TB, TA, grid, out / f"{a.tag}.png", a.tag)
    print(f"{a.tag} [{a.package}, plate h {res['h_plate']}]: inlet {a.inlet} C, {a.cfm} CFM, mix {a.mix}; {res['total_w']:.0f} W; exit air mean "
          f"{res['air_exit_mean']:.1f} max {res['air_exit_max']:.1f} C")
    for k, v in res["margins"].items():
        print(f"  {k:6s} worst {v['worst']:5s} {v['T']:6.1f} C  limit {v['limit']:.0f}  margin {v['margin']:+.1f}")
    for r, v in res["parts"].items():
        if v["kind"] in ("fpga", "switch"):
            print(f"    {r}: Tj {v['Tj']:.1f} C, air at its heatsink inlet {v['T_air_in']:.1f} C")
