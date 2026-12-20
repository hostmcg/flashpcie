#!/usr/bin/env python3
"""Cooling-option sweep on the current placement (full cooling package).

Each option is a physical change that needs no vendor data:
  bottom air share  a baffle/shroud that sends more of the slot's airflow under the card (default 15 %)
  backplate         1 mm aluminium (default), 2 mm aluminium, or 1 mm copper (lateral spreading)
  NAND pad          1 mm 3 W/mK gap pad (default) or 0.5 mm 6 W/mK
  plate fins        backplate outer-face h (60 W/m2K = short fins, default for 'full'); 80 = taller fins
  airflow           server airflow through the slot (18 CFM default)

Usage: python3 sim/thermal/sweep.py hw/kicad/placement.json  -> sim/thermal/results/sweep.json + table on stdout
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import thermal  # noqa: E402

PL = sys.argv[1] if len(sys.argv) > 1 else "hw/kicad/placement.json"

BASE = dict(top_frac=0.85, kt_plate=0.200, g_pad=3.0 / 1.0e-3, h_plate=60.0, cfm=18.0)
OPTIONS = {
    "baseline (rev B full)": {},
    "A  bottom air 25 %": dict(top_frac=0.75),
    "A2 bottom air 30 %": dict(top_frac=0.70),
    "B  2 mm Al backplate": dict(kt_plate=0.400),
    "B2 1 mm Cu backplate": dict(kt_plate=0.390),
    "C  0.5 mm 6 W/mK pad": dict(g_pad=6.0 / 0.5e-3),
    "D  plate fins h 80": dict(h_plate=80.0),
    "E  airflow 22 CFM": dict(cfm=22.0),
    "A+B+C": dict(top_frac=0.75, kt_plate=0.400, g_pad=6.0 / 0.5e-3),
    "A+B+C+D": dict(top_frac=0.75, kt_plate=0.400, g_pad=6.0 / 0.5e-3, h_plate=80.0),
    "A2+B+C+D": dict(top_frac=0.70, kt_plate=0.400, g_pad=6.0 / 0.5e-3, h_plate=80.0),
}


def run(opt, inlet):
    o = dict(BASE, **opt)
    p = dict(thermal.PARAMS, kt_plate=o["kt_plate"], g_pad=o["g_pad"])
    res, *_ = thermal.solve(PL, inlet=inlet, cfm=o["cfm"], params=p, package="full",
                            h_plate=o["h_plate"], top_frac=o["top_frac"])
    return thermal.margins(res)


if __name__ == "__main__":
    out = {}
    kinds = ("nand", "switch", "fpga", "dram", "vrm")
    print(f"{'option':24s} {'inlet':>5s} " + " ".join(f"{k:>12s}" for k in kinds))
    for name, opt in OPTIONS.items():
        for inlet in (35.0, 45.0):
            m = run(opt, inlet)
            out[f"{name} @{inlet:.0f}C"] = m
            print(f"{name:24s} {inlet:5.0f} " +
                  " ".join(f"{m[k]['T']:6.1f}({m[k]['margin']:+5.1f})" for k in kinds))
    pathlib.Path("sim/thermal/results/sweep.json").write_text(json.dumps(out, indent=1))
