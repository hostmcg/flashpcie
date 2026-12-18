#!/usr/bin/env python3
"""BOM from hw/schematic/netlist.json (bank symbols expanded by their Qty). Manish Gajjar and Claude, 2026-12-18."""
import collections, csv, json, pathlib, sys
nl = json.loads(pathlib.Path(sys.argv[1]).read_text())
rows = collections.OrderedDict()
for p in sorted(nl["parts"], key=lambda p: (p["sym"], p["value"])):
    k = (p["sym"], p["value"])
    r = rows.setdefault(k, dict(refs=[], qty=0, pinmap="functional" if nl["symbols"][p["sym"]]["functional"] else "pin-accurate"))
    r["refs"].append(p["ref"]); r["qty"] += int(p["fields"].get("Qty", 1))
with open(sys.argv[2], "w", newline="") as f:
    w = csv.writer(f); w.writerow(["Symbol", "Value", "Qty", "Pin map", "Refs"])
    for (s, v), r in rows.items():
        w.writerow([s, v, r["qty"], r["pinmap"], " ".join(r["refs"])])
print(len(rows), "lines,", sum(r["qty"] for r in rows.values()), "placements")
