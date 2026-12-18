#!/usr/bin/env python3
"""Review pictures for rev B: placement (top/bottom) and the three power layers. Manish Gajjar and Claude, 2026-12-18."""
import json, re, pathlib, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); import pours
P = json.loads((HERE / "placement.json").read_text()); L, W = P["board"]["L"], P["board"]["W"]
SER = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
FAM = ["VCCL", "P1V1", "P1V2", "P2V5", "P1V0", "P1V8", "P12V", "SW+MGMT"]
def fam(n):
    n = re.sub(r"_S\d$", "", n)
    if n.startswith("P12V"): return "P12V"
    if n in FAM: return n
    return "SW+MGMT"
KIND = {"fpga": SER[0], "ic": SER[6], "vrm": SER[1], "dram": SER[2], "nand": SER[3], "cap": SER[4], "conn": "#888888",
        "tp": "#aaaaaa", "led": "#aaaaaa", "hole": "#191919"}
def base(ax, title):
    ax.add_patch(Rectangle((0, 0), L, W, fill=False, ec="#191919", lw=1.2))
    ax.add_patch(Rectangle((41, 103.15), 89, 8, fc="#f2a600", alpha=0.25, ec="none"))
    ax.set_xlim(-2, L + 2); ax.set_ylim(W + 2, -2); ax.set_aspect("equal"); ax.set_title(title, loc="left", fontsize=10)
    ax.set_xticks(range(0, 313, 25)); ax.tick_params(labelsize=7); ax.grid(False)
    ax.annotate("", xy=(5, W + 1), xytext=(60, W + 1), arrowprops=dict(arrowstyle="->", color="#666666"))
fig, axs = plt.subplots(2, 1, figsize=(13, 9.5))
for ax, side in zip(axs, ("top", "bottom")):
    base(ax, f"Rev B placement, {side} side (top view; airflow from tail x=312 toward the bracket)")
    for it in P["items"]:
        if it["side"] not in (side, "both") or it["kind"] == "keepout" and it["ref"] in ("KO1", "KO2"): continue
        c = KIND.get(it["kind"], "#cccccc")
        if it["kind"] == "keepout":
            ax.add_patch(Rectangle((it["x"], it["y"]), it["w"], it["h"], fill=False, ec="#999999", ls="--", lw=0.7)); continue
        ax.add_patch(Rectangle((it["x"], it["y"]), it["w"], it["h"], fc=c, alpha=0.35, ec=c, lw=0.8))
        ax.text(it["x"] + it["w"] / 2, it["y"] + it["h"] / 2, it["ref"], fontsize=6 if it["w"] < 12 else 7.5, ha="center", va="center", color="#191919")
        if side == "top" and it.get("heatsink"):
            hx, hy, hw, hh = it.get("hs_full") or it["heatsink"]
            ax.add_patch(Rectangle((hx, hy), hw, hh, fill=False, ec=SER[0] if it["kind"] == "fpga" else SER[7], lw=1.2, ls=":"))
    for s in range(4):
        x0 = P["board"]["slice_x0"] + s * P["board"]["slice_w"]
        ax.axvline(x0, color="#dddddd", lw=0.6); ax.text(x0 + 31, W - 4, f"slice {s}", ha="center", fontsize=8, color="#666666")
fig.tight_layout(); fig.savefig(HERE / "renders" / "placement_revB.png", dpi=120); plt.close(fig)
fig, axs = plt.subplots(3, 1, figsize=(13, 13))
for ax, (lay, nm) in zip(axs, (("In5.Cu", "L6 PWR-A"), ("In6.Cu", "L7 PWR-B"), ("In8.Cu", "L9 PWR-C"))):
    base(ax, f"{nm} ({lay}), 1 oz, 0.5 mm split clearance")
    seen = set()
    for z in pours.ZONES:
        if z["layer"] != lay: continue
        f = fam(z["net"]); c = SER[FAM.index(f)]
        for (a, b, cc, d) in z["rects"]:
            ax.add_patch(Rectangle((a, b), cc - a, d - b, fc=c, alpha=0.55, ec="white", lw=0.8, label=None if f in seen else f)); seen.add(f)
            if (cc - a) * (d - b) > 120:
                ax.text((a + cc) / 2, (b + d) / 2, z["net"], fontsize=6.5, ha="center", va="center", color="#191919")
    for it in P["items"]:
        if it["kind"] in ("fpga",) or it["ref"] == "U1":
            ax.add_patch(Rectangle((it["x"], it["y"]), it["w"], it["h"], fill=False, ec="#191919", lw=0.8, ls="--"))
    ax.legend(loc="upper right", fontsize=7, ncol=4, frameon=False, bbox_to_anchor=(1.0, 1.12))
fig.tight_layout(); fig.savefig(HERE / "renders" / "power_layers_revB.png", dpi=120); plt.close(fig)
print("wrote renders/placement_revB.png, renders/power_layers_revB.png")
