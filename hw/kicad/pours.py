#!/usr/bin/env python3
"""Power and ground pours for the flash card, rev B, on JLCPCB stackup JLC141611-2313A (14 layers, 1.58 mm).

Created by Manish Gajjar and Claude, 2026-12-18. One source for:
  make_board.py   writes these as KiCad zones (with net, layer, clearance, thermal relief rules)
  ir_drop.py      solves the DC drop of every rail over these shapes

Layer use (KiCad names): F.Cu L1 parts/breakout | In1 L2 GND | In2 L3 SIG (H) | In3 L4 SIG (V) | In4 L5 GND |
In5 L6 PWR-A | In6 L7 PWR-B | In7 L8 GND | In8 L9 PWR-C | In9 L10 GND | In10 L11 SIG (H) | In11 L12 SIG (V) |
In12 L13 GND | B.Cu L14 NAND + under-BGA decoupling.
Inner copper is 1 oz (30 um finished, 0.573 mOhm/sq): the only inner weight JLCPCB offers for 14 layers at 1.6 mm
(2 oz returns no stackup), so "more copper" comes from area and from paralleling layers: VCCL and the switch core
use L6 + L7, the 12 V bus uses L6 (+ L7 drops), the aux input uses five layers along the tail edge.

Shapes are unions of rectangles in board mm (x from the bracket, y from the top edge). Inside each BGA the split
between rails is PROVISIONAL until the ball maps arrive (Agilex 5 pin-out file, PEX89072 under NDA); the trunks from
each regulator to its load region are final for rev B.
"""
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
P = json.loads((HERE / "placement.json").read_text())
X0, SW, NS = P["board"]["slice_x0"], P["board"]["slice_w"], 4
L, W = P["board"]["L"], P["board"]["W"]

LAYERS = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 13)] + ["B.Cu"]
GND_LAYERS = ["In1.Cu", "In4.Cu", "In7.Cu", "In9.Cu", "In12.Cu"]
PWR_LAYERS = {"L6": "In5.Cu", "L7": "In6.Cu", "L9": "In8.Cu"}
SHEET = {"F.Cu": 1.72e-8 / 35e-6, "B.Cu": 1.72e-8 / 35e-6, **{f"In{i}.Cu": 1.72e-8 / 30e-6 for i in range(1, 13)}}
CLEARANCE = 0.5          # mm between different nets on a plane layer (JLCPCB min is 0.09; 0.5 for 12 V and plane splits)


def R(x0, y0, x1, y1):
    return (round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3))


ZONES = []   # dict(net, layer, rects, kind)


def Z(net, layer, rects, kind="power"):
    ZONES.append(dict(net=net, layer=PWR_LAYERS.get(layer, layer), rects=rects, kind=kind))


for s in range(NS):
    x = X0 + s * SW
    r = lambda a, b, c, d: R(x + a, b, x + c, d)      # noqa: E731  slice-relative x
    # L6: VCCL (L around the P1V1 trunk), P1V1 trunk + DDR row, 12 V drop
    Z(f"VCCL_S{s}", "L6", [r(12, 9, 54, 22.5), r(20, 9, 54, 38)])
    Z(f"P1V1_S{s}", "L6", [r(12, 23.5, 19, 47), r(20, 38.5, 52, 47), r(12, 47, 61.5, 66.5)])
    Z("P12V_AUX", "L6", [r(0, 9, 11.5, 66.5)])
    # L7: second VCCL layer over the FPGA core, P1V2 (FPGA NAND banks + NAND VCCQ rows A and B), 12 V drop
    Z(f"VCCL_S{s}", "L7", [r(20, 12, 52, 36)])
    Z(f"P1V2_S{s}", "L7", [r(12, 37, 19, 47), r(20, 36.5, 52, 47), r(12, 47, 61.5, 100)])
    Z("P12V_AUX", "L7", [r(0, 9, 11.5, 100)])
    # L9: P1V0 (left half of the FPGA), P1V8 (right half + small bucks), P2V5 (NAND VCC rows A and B)
    Z(f"P1V0_S{s}", "L9", [r(12, 9, 35.75, 36)])
    Z(f"P1V8_S{s}", "L9", [r(36.25, 9, 61.5, 36)])
    Z(f"P2V5_S{s}", "L9", [r(12, 36.5, 19, 47), r(12, 47, 61.5, 100)])
# 12 V aux bus along the lower lane (L6), aux input strip along the tail edge (L1, L6, L7, L9, L14)
Z("P12V_AUX", "L6", [R(X0, 67, X0 + NS * SW, 100)])
for lay in ("F.Cu", "L6", "L7", "L9", "B.Cu"):
    Z("P12V_AUX_IN", lay, [R(306.5, 0.5, 311.5, 80)])
# mgmt / switch zone
Z("P0V8_SW", "L6", [R(18, 41, 57.5, 93)])
Z("P0V8_SW", "L7", [R(18, 41, 25.5, 56.5), R(36.5, 41, 57.5, 56.5), R(18, 62.5, 57.5, 93)])
Z("P1V8_SW", "L7", [R(26, 24, 36, 56.5), R(19, 57, 54.5, 62)])
Z("P3V3_MGMT", "L9", [R(15.5, 9, 55, 29.5)])
Z("P12V_SLOT", "L9", [R(15.5, 30, 55, 56), R(15.5, 56, 21, 103), R(15.5, 92, 57.5, 103)])
# PLP bank interconnect on the top layer under the caps (slices 0-1) and over to U29 in slice 2 (Dec 22: 20 caps)
Z("PLP_BANK", "F.Cu", [R(X0 + 3, 68, X0 + 2 * SW + 23, 90)])
# ground: full planes
for lay in GND_LAYERS:
    Z("GND", lay, [R(0.5, 0.5, L - 0.5, W - 0.5)], kind="gnd")

# loads and sources for ir_drop.py: (rect, amps) ; source = regulator output (rect)
RAILS = {}
for s in range(NS):
    x = X0 + s * SW
    r = lambda a, b, c, d: R(x + a, b, x + c, d)      # noqa: E731
    RAILS[f"VCCL_S{s}"] = dict(v=0.80, src=r(12, 10, 16, 22), loads=[(r(24, 16, 48, 34), 20.0)], sense=r(35, 24, 37, 26))
    RAILS[f"P1V1_S{s}"] = dict(v=1.10, src=r(12, 24, 16.5, 35), loads=[(r(20, 39, 52, 44), 1.5), (r(20, 52, 53, 65), 1.5)])
    RAILS[f"P1V2_S{s}"] = dict(v=1.20, src=r(12, 38, 16.5, 47), loads=[(r(20, 37, 52, 44), 1.0), (r(2, 52, 60, 66), 2.0),
                                                                      (r(2, 82, 60, 96), 2.0)])
    RAILS[f"P2V5_S{s}"] = dict(v=2.50, src=r(12, 38, 16.5, 47), loads=[(r(2, 52, 60, 66), 2.5), (r(2, 82, 60, 96), 2.5)])
    RAILS[f"P1V0_S{s}"] = dict(v=1.00, src=r(12, 24, 16.5, 35), loads=[(r(20, 14, 35, 34), 3.0)])
    RAILS[f"P1V8_S{s}"] = dict(v=1.80, src=r(54, 10, 60, 22), loads=[(r(37, 14, 52, 34), 1.5), (r(54, 24, 61, 30), 0.5)])
RAILS["P0V8_SW"] = dict(v=0.80, src=R(23, 50, 54, 54), loads=[(R(23, 61, 50, 88), 25.0)], sense=R(35.75, 73.5, 37.75, 75.5))
RAILS["P12V_AUX"] = dict(v=12.0, src=R(X0 + 3 * SW + 46, 81, X0 + 3 * SW + 56, 89),
                         loads=[(R(X0 + s * SW + 1, 10, X0 + s * SW + 11, 49), 2.6) for s in range(NS)] +
                         [(R(X0 + 2 * SW + 3, 68, X0 + 2 * SW + 23, 82), 1.0)])
RAILS["P12V_AUX_IN"] = dict(v=12.0, src=R(306.5, 0.5, 311.5, 7), loads=[(R(306.5, 68, 311.5, 79), 11.5)])
# budget for the DC drop from regulator to the worst ball (mV) beyond what remote sense removes; S12 allocations
BUDGET_MV = {"VCCL": 6.0, "P1V1": 10.0, "P1V2": 12.0, "P2V5": 40.0, "P1V0": 8.0, "P1V8": 15.0, "P0V8_SW": 6.0,
             "P12V_AUX": 120.0, "P12V_AUX_IN": 120.0}


def check_overlaps():
    """Different nets on one layer must not overlap (clearance applied when writing zones)."""
    bad = []
    by_layer = {}
    for z in ZONES:
        if z["kind"] == "gnd":
            continue
        by_layer.setdefault(z["layer"], []).append(z)
    for lay, zs in by_layer.items():
        for i in range(len(zs)):
            for j in range(i + 1, len(zs)):
                if zs[i]["net"] == zs[j]["net"]:
                    continue
                for a in zs[i]["rects"]:
                    for b in zs[j]["rects"]:
                        if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                            bad.append((lay, zs[i]["net"], zs[j]["net"], a, b))
    return bad


if __name__ == "__main__":
    bad = check_overlaps()
    nets = sorted({z["net"] for z in ZONES})
    print(f"{len(ZONES)} zones, {len(nets)} nets, {len(bad)} same-layer overlaps between nets")
    for b in bad[:20]:
        print("  ", b)
