#!/usr/bin/env python3
"""Write KiCad 7 schematic sheets from hw/schematic/netlist.json, and check them back against it.

Created by Manish Gajjar and Claude, 2026-12-18.

  python3 hw/schematic/kicad_sch.py hw/schematic/netlist.json hw/schematic/kicad      # write the project
  python3 hw/schematic/kicad_sch.py --check hw/schematic/netlist.json <kicad netlist .xml>

Each part is placed on a 2.54 mm grid in columns; every pin gets a 2.54 mm wire stub ending in a net label
(global label if the net is on more than one sheet, local label otherwise; no-connect flag on NC_ nets).
The root sheet holds one sheet symbol per sub-sheet and the notes. Library: flash-card.kicad_sym.
"""
import collections
import json
import math
import pathlib
import sys
import uuid
import xml.etree.ElementTree as ET

G = 2.54
PROJECT = "flash-card"
NS = uuid.UUID("6f1d2b1e-6d2a-4f73-9a51-0c0ffee0f1a5")   # deterministic UUIDs: same input -> same files


def U(*key):
    return str(uuid.uuid5(NS, "/".join(map(str, key))))


def q(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def font(extra=""):
    return f"(effects (font (size 1.27 1.27)){extra})"


def snap(v):
    return round(v / 1.27) * 1.27


# ------------------------------------------------------------------------------------------------ symbols
def geom(name, sd):
    """Body and pin geometry of a symbol (library coordinates, y up)."""
    pins = sd["pins"]
    two = len(pins) == 2 and name in ("R", "C", "CPOL", "CBANK", "L", "D", "LED")
    if two:
        return dict(two=True, half_w=G, top=G / 2, bot=-G / 2,
                    pins=[(p, -2 * G, 0.0, 0) if p[2] == "L" else (p, 2 * G, 0.0, 180) for p in pins])
    left = [p for p in pins if p[2] == "L"]
    right = [p for p in pins if p[2] == "R"]
    rows = max(len(left), len(right), 1)
    chars = max((len(p[1]) for p in left), default=0) + max((len(p[1]) for p in right), default=0)
    half_w = max(2 * G, math.ceil((chars * 1.0 + 4) / 2 / G) * G)
    top = math.ceil((rows + 1) / 2) * G
    out = []
    for i, p in enumerate(left):
        out.append((p, -half_w - G, top - G * (i + 1), 0))
    for i, p in enumerate(right):
        out.append((p, half_w + G, top - G * (i + 1), 180))
    return dict(two=False, half_w=half_w, top=top, bot=top - G * (rows + 1), pins=out)


def lib_symbol(name, sd, qualified=True):
    g = geom(name, sd)
    nm = f"{PROJECT}:{name}" if qualified else name
    if g["two"]:
        hide = " (pin_numbers hide) (pin_names (offset 0) hide)"
    elif sd["functional"]:
        hide = " (pin_numbers hide) (pin_names (offset 0.762))"
    else:
        hide = " (pin_names (offset 0.762))"
    lines = [f"(symbol {q(nm)}{hide} (in_bom yes) (on_board yes)",
             f"  (property \"Reference\" {q(sd['prefix'])} (at 0 {g['top'] + 1.27:.2f} 0) {font()})",
             f"  (property \"Value\" {q(name)} (at 0 {g['bot'] - 1.27:.2f} 0) {font()})",
             f"  (property \"Footprint\" \"\" (at 0 0 0) {font(' hide')})",
             f"  (property \"Datasheet\" \"\" (at 0 0 0) {font(' hide')})",
             f"  (property \"Description\" {q(sd['desc'])} (at 0 0 0) {font(' hide')})",
             f"  (symbol {q(name + '_0_1')}"]
    if name in ("R", "CBANK"):
        lines.append("    (rectangle (start -2.54 1.016) (end 2.54 -1.016) (stroke (width 0.254) (type default)) "
                     "(fill (type none)))")
        if name == "CBANK":
            lines.append("    (polyline (pts (xy -0.508 1.016) (xy -0.508 -1.016)) (stroke (width 0.254) (type default)) "
                         "(fill (type none)))")
    elif name in ("C", "CPOL"):
        lines += ["    (polyline (pts (xy -0.508 1.524) (xy -0.508 -1.524)) (stroke (width 0.3048) (type default)) "
                  "(fill (type none)))",
                  "    (polyline (pts (xy 0.508 1.524) (xy 0.508 -1.524)) (stroke (width 0.3048) (type default)) "
                  "(fill (type none)))",
                  "    (polyline (pts (xy -2.54 0) (xy -0.508 0)) (stroke (width 0) (type default)) (fill (type none)))",
                  "    (polyline (pts (xy 0.508 0) (xy 2.54 0)) (stroke (width 0) (type default)) (fill (type none)))"]
    elif name == "L":
        lines.append("    (rectangle (start -2.54 0.762) (end 2.54 -0.762) (stroke (width 0.254) (type default)) "
                     "(fill (type outline)))")
    elif name in ("D", "LED"):
        lines += ["    (polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27)) (stroke (width 0.254) (type default)) "
                  "(fill (type none)))",
                  "    (polyline (pts (xy 1.27 1.27) (xy 1.27 -1.27) (xy -1.27 0) (xy 1.27 1.27)) "
                  "(stroke (width 0.254) (type default)) (fill (type none)))",
                  "    (polyline (pts (xy -2.54 0) (xy 2.54 0)) (stroke (width 0) (type default)) (fill (type none)))"]
    else:
        fill = "(fill (type background))"
        lines.append(f"    (rectangle (start {-g['half_w']:.2f} {g['top']:.2f}) (end {g['half_w']:.2f} {g['bot']:.2f}) "
                     f"(stroke (width 0.254) (type default)) {fill})")
    lines.append("  )")
    lines.append(f"  (symbol {q(name + '_1_1')}")
    for (num, pname, side, et), x, y, ang in g["pins"]:
        lines.append(f"    (pin {et} line (at {x:.2f} {y:.2f} {ang}) (length 2.54) (name {q(pname)} {font()}) "
                     f"(number {q(num)} {font()}))")
    lines.append("  )")
    lines.append(")")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ layout
def label_w(net):
    return len(net) * 1.05 + 4


def layout(parts, symbols, max_h):
    """Column packing. Returns [(part, X, Y)] and (width, height) used."""
    placed, x, y, col_w, used_h = [], 20.32, 25.4, 0.0, 0.0
    # big symbols first, then two-pin parts grouped by name
    order = sorted(parts, key=lambda p: (len(symbols[p["sym"]]["pins"]) == 2, p["sym"] in ("R", "C", "CPOL", "L"),
                                         p["ref"]))
    for p in order:
        g = geom(p["sym"], symbols[p["sym"]])
        lw = max((label_w(p["conn"].get(pin[0][0], "")) for pin in g["pins"]), default=10)
        w = 2 * (g["half_w"] + 3 * G + lw) + 7.62
        h = (g["top"] - g["bot"]) + 7.62
        if y + h > max_h and y > 25.4:
            x += col_w
            y, col_w = 25.4, 0.0
        X = snap(x + w / 2)
        X = round(X / G) * G
        Y = round((y + g["top"] + 3.81) / G) * G
        placed.append((p, X, Y, g))
        y += h
        used_h = max(used_h, y)
        col_w = max(col_w, w)
    return placed, (x + col_w + 20, used_h + 20)


PAPERS = [("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594), ("A0", 1189, 841)]


def sheet_text(sheet, parts, symbols, global_nets, root_uuid, sheet_uuid, title, page):
    for name, w, h in PAPERS:
        placed, (uw, uh) = layout(parts, symbols, h - 30)
        if uw <= w - 10:
            paper = f'(paper "{name}")'
            break
    else:
        placed, (uw, uh) = layout(parts, symbols, 1600)
        paper = f'(paper "User" {math.ceil(uw + 20)} {math.ceil(max(uh, 300) + 20)})'
    path = f"/{root_uuid}/{sheet_uuid}"
    used = sorted({p["sym"] for p in parts})
    out = [f"(kicad_sch (version 20230121) (generator eeschema)", f"  (uuid {U('sheetfile', sheet)})", f"  {paper}",
           f"  (title_block (title {q(title)}) (date \"2026-12-18\") (rev \"A0\") (company \"Manish Gajjar\")"
           f" (comment 1 \"Generated from hw/schematic/netlist.py by kicad_sch.py - do not hand-edit\")"
           f" (comment 2 \"Functional symbols: pins by name, bind to vendor ball maps before layout\"))",
           "  (lib_symbols"]
    out += ["    " + l for s in used for l in lib_symbol(s, symbols[s]).splitlines()]
    out.append("  )")
    for p, X, Y, g in placed:
        sd = symbols[p["sym"]]
        pid = U(sheet, p["ref"])
        top, bot = g["top"], g["bot"]
        out.append(f"  (symbol (lib_id {q(PROJECT + ':' + p['sym'])}) (at {X:.2f} {Y:.2f} 0) (unit 1)")
        out.append(f"    (in_bom yes) (on_board yes) (dnp {'yes' if 'DNP' in p['value'] else 'no'})")
        out.append(f"    (uuid {pid})")
        out.append(f"    (property \"Reference\" {q(p['ref'])} (at {X:.2f} {Y - top - 1.27:.2f} 0) {font()})")
        out.append(f"    (property \"Value\" {q(p['value'])} (at {X:.2f} {Y - bot + 1.27:.2f} 0) {font()})")
        out.append(f"    (property \"Footprint\" \"\" (at {X:.2f} {Y:.2f} 0) {font(' hide')})")
        out.append(f"    (property \"Datasheet\" \"\" (at {X:.2f} {Y:.2f} 0) {font(' hide')})")
        for k, v in p["fields"].items():
            out.append(f"    (property {q(k)} {q(v)} (at {X:.2f} {Y:.2f} 0) {font(' hide')})")
        if sd["functional"]:
            out.append(f"    (property \"PinMap\" \"FUNCTIONAL\" (at {X:.2f} {Y:.2f} 0) {font(' hide')})")
        for (num, *_), *_r in g["pins"]:
            out.append(f"    (pin {q(num)} (uuid {U(sheet, p['ref'], 'pin', num)}))")
        out.append(f"    (instances (project {q(PROJECT)} (path {q(path)} (reference {q(p['ref'])}) (unit 1))))")
        out.append("  )")
        for (num, pname, side, et), px, py, ang in g["pins"]:
            net = p["conn"].get(num)
            sx, sy = X + px, Y - py
            if net is None or net.startswith("NC_"):
                out.append(f"  (no_connect (at {sx:.2f} {sy:.2f}) (uuid {U(sheet, p['ref'], num, 'nc')}))")
                continue
            ex = sx - 2 * G if ang == 0 else sx + 2 * G
            out.append(f"  (wire (pts (xy {sx:.2f} {sy:.2f}) (xy {ex:.2f} {sy:.2f})) (stroke (width 0) (type default))"
                       f" (uuid {U(sheet, p['ref'], num, 'w')}))")
            la, just = (180, "right") if ang == 0 else (0, "left")
            lid = U(sheet, p["ref"], num, "l")
            if net in global_nets:
                out.append(f"  (global_label {q(net)} (shape passive) (at {ex:.2f} {sy:.2f} {la}) (fields_autoplaced)"
                           f" {font(f' (justify {just})')} (uuid {lid})"
                           f" (property \"Intersheetrefs\" \"${{INTERSHEET_REFS}}\" (at {ex:.2f} {sy:.2f} 0)"
                           f" {font(' hide')}))")
            else:
                out.append(f"  (label {q(net)} (at {ex:.2f} {sy:.2f} {la}) (fields_autoplaced)"
                           f" {font(f' (justify {just} bottom)')} (uuid {lid}))")
    out.append(")")
    return "\n".join(out) + "\n", paper


def root_text(sheets, root_uuid, notes):
    out = [f"(kicad_sch (version 20230121) (generator eeschema)", f"  (uuid {root_uuid})", '  (paper "A3")',
           '  (title_block (title "Flash card x16 NVMe + near-flash compute: top level") (date "2026-12-18")'
           ' (rev "A0") (company "Manish Gajjar")'
           ' (comment 1 "Generated from hw/schematic/netlist.py by kicad_sch.py - do not hand-edit"))',
           "  (lib_symbols)"]
    x0, y0 = 25.4, 38.1
    for i, (name, desc) in enumerate(sheets.items()):
        col, row = i % 4, i // 4
        x, y = x0 + col * 96.52, y0 + row * 45.72
        su = U("sheetsym", name)
        out += [f"  (sheet (at {x:.2f} {y:.2f}) (size 81.28 30.48) (fields_autoplaced)",
                "    (stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0.0000))",
                f"    (uuid {su})",
                f"    (property \"Sheetname\" {q(name)} (at {x:.2f} {y - 0.71:.2f} 0) {font(' (justify left bottom)')})",
                f"    (property \"Sheetfile\" {q(name + '.kicad_sch')} (at {x:.2f} {y + 31.07:.2f} 0)"
                f" {font(' (justify left top)')})",
                f"    (instances (project {q(PROJECT)} (path {q('/' + root_uuid)} (page {q(str(i + 2))}))))",
                "  )",
                f"  (text {q(desc)} (at {x + 2.54:.2f} {y + 15.24:.2f} 0) {font(' (justify left bottom)')}"
                f" (uuid {U('desc', name)}))"]
    y = y0 + 2 * 45.72 + 10
    for k, line in enumerate(notes):
        out.append(f"  (text {q(line)} (at {x0:.2f} {y + k * 5.08:.2f} 0) {font(' (justify left bottom)')}"
                   f" (uuid {U('note', k)}))")
    out.append('  (sheet_instances (path "/" (page "1")))')
    out.append(")")
    return "\n".join(out) + "\n"


def write(netlist_json, outdir):
    nl = json.loads(pathlib.Path(netlist_json).read_text())
    symbols, parts, sheets = nl["symbols"], nl["parts"], nl["sheets"]
    outdir = pathlib.Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    net_sheets = collections.defaultdict(set)
    for p in parts:
        for net in p["conn"].values():
            net_sheets[net].add(p["sheet"])
    global_nets = {n for n, s in net_sheets.items() if len(s) > 1 or n == "GND"}
    root_uuid = U("root")
    notes = ["Power tree (hw/power/tree.py): slot 12 V -> U27 LM25066I -> P12V_SLOT -> PCIe switch rails only.",
             "12V-2x6 -> U28 LM25066I -> U42 LM5050-1 ORing -> P12V_AUX -> 4 slices, P3V3_MGMT, PLP charger.",
             "PLP: U29 LTC3643 charges 22 x 470 uF to 29.8 V; U46 LM5146 backs P12V_AUX at 10.24 V on input loss.",
             "Per slice (Agilex 5 groups): G1 VCCL (TPS546D24A, SmartVID) + P1V0 -> G2A P1V8, P2V5 -> G2B P1V2, P1V1.",
             "UCD90320 sequences: slices staggered 2 ms after the LTM4686 39 ms init; groups start at 90 %.",
             "Functional symbols (PinMap=FUNCTIONAL) carry interface bundles as one pin; bind to vendor ball maps."]
    pages = {}
    for i, (name, desc) in enumerate(sheets.items()):
        sp = [p for p in parts if p["sheet"] == name]
        txt, paper = sheet_text(name, sp, symbols, global_nets, root_uuid, U("sheetsym", name), f"{desc}", i + 2)
        (outdir / f"{name}.kicad_sch").write_text(txt)
        pages[name] = paper
    (outdir / f"{PROJECT}.kicad_sch").write_text(root_text(sheets, root_uuid, notes))
    lib = ["(kicad_symbol_lib (version 20220914) (generator kicad_sch_py)"]
    lib += ["  " + l for s in symbols for l in lib_symbol(s, symbols[s], qualified=False).splitlines()]
    lib.append(")")
    (outdir / f"{PROJECT}.kicad_sym").write_text("\n".join(lib) + "\n")
    (outdir / "sym-lib-table").write_text(f'(sym_lib_table\n  (lib (name "{PROJECT}")(type "KiCad")'
                                          f'(uri "${{KIPRJMOD}}/{PROJECT}.kicad_sym")(options "")(descr ""))\n)\n')
    (outdir / f"{PROJECT}.kicad_pro").write_text(json.dumps({
        "meta": {"filename": f"{PROJECT}.kicad_pro", "version": 1},
        "sheets": [[root_uuid, ""]] + [[U("sheetsym", n), n] for n in sheets],
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []}, "boards": [], "text_variables": {}}, indent=2))
    print(f"wrote {len(sheets) + 1} sheets to {outdir}: " + ", ".join(f"{k} {v}" for k, v in pages.items()))


def check(netlist_json, xml_path):
    """Compare KiCad's exported netlist with the source: same parts, every (ref, pin) on the same net."""
    nl = json.loads(pathlib.Path(netlist_json).read_text())
    root = ET.parse(xml_path).getroot()
    comps = {c.get("ref"): c.findtext("value") for c in root.iter("comp")}
    k_pin = {}
    for net in root.iter("net"):
        name = net.get("name").split("/")[-1]
        for node in net.iter("node"):
            k_pin[(node.get("ref"), node.get("pin"))] = name
    errs = []
    src_refs = {p["ref"] for p in nl["parts"]}
    errs += [f"missing in KiCad: {r}" for r in sorted(src_refs - set(comps))]
    errs += [f"extra in KiCad: {r}" for r in sorted(set(comps) - src_refs)]
    # group source pins by net, KiCad pins by net, compare partitions
    src_groups = collections.defaultdict(set)
    for p in nl["parts"]:
        for num, net in p["conn"].items():
            if not net.startswith("NC_"):
                src_groups[net].add((p["ref"], num))
    n_pins = 0
    for net, pins in src_groups.items():
        knames = {k_pin.get(x) for x in pins}
        n_pins += len(pins)
        if None in knames:
            errs.append(f"{net}: pins missing from KiCad netlist {sorted(x for x in pins if x not in k_pin)[:4]}")
        elif len(knames) != 1:
            errs.append(f"{net}: split across KiCad nets {sorted(knames)[:4]}")
    k_groups = collections.defaultdict(set)
    for x, n in k_pin.items():
        k_groups[n].add(x)
    for n, pins in k_groups.items():
        srcn = {nn for nn, ps in src_groups.items() if ps & pins}
        if len(srcn) > 1:
            errs.append(f"KiCad net {n} merges source nets {sorted(srcn)[:4]}")
    print(f"KiCad: {len(comps)} parts, {len(k_groups)} nets; source: {len(src_refs)} parts, {len(src_groups)} nets, "
          f"{n_pins} connected pins")
    print("MATCH" if not errs else f"{len(errs)} differences")
    for e in errs[:30]:
        print("  ", e)
    return 1 if errs else 0


if __name__ == "__main__":
    if sys.argv[1] == "--check":
        sys.exit(check(sys.argv[2], sys.argv[3]))
    write(sys.argv[1], sys.argv[2])
