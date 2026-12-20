#!/usr/bin/env python3
"""Summarize Verilator line/branch and toggle coverage from coverage_<top>.dat files (COVERAGE=1 ./run_all.sh).

Points are merged across testbenches per module (a point counts as hit if any run hit it), so a module exercised
by several tops (nand_seq inside slice_top, for example) gets credit from all of them.

    python3 coverage_report.py [coverage_*.dat ...]   -> table on stdout + coverage_summary.json
Uncovered line points are listed per module in coverage_uncovered.txt for review.
"""
import collections
import glob
import json
import pathlib
import re
import sys

files = sys.argv[1:] or sorted(glob.glob("coverage_*.dat"))
pt = re.compile(r"^C '(.*)' (\d+)$")
hits = {}            # key -> (module, kind, file, line, detail, count)
for f in files:
    for ln in pathlib.Path(f).read_text(errors="replace").splitlines():
        m = pt.match(ln)
        if not m:
            continue
        kv = dict(x.split("\x02", 1) for x in m.group(1).split("\x01") if "\x02" in x)
        page = kv.get("page", "")
        kind, _, mod = page.partition("/")
        mod = mod.split("__")[0]          # parameterized copies (nand_seq__N8) merge into their module
        src = pathlib.Path(kv.get("f", "")).name
        key = (mod, kind, src, kv.get("l"), kv.get("n"), kv.get("o"))
        c = int(m.group(2))
        old = hits.get(key)
        hits[key] = (mod, kind, src, kv.get("l"), kv.get("o", ""), max(c, old[5] if old else 0))

agg = collections.defaultdict(lambda: collections.Counter())
unc = collections.defaultdict(list)
for (mod, kind, src, l, n, o), v in hits.items():
    k = "line" if kind.startswith("v_line") or kind.startswith("v_branch") else "toggle" if kind.startswith("v_toggle") else kind
    agg[(mod, src)][k + "_tot"] += 1
    if v[5] > 0:
        agg[(mod, src)][k + "_hit"] += 1
    elif k == "line":
        unc[(mod, src)].append(f"{src}:{l} {o}")

rows, tot = [], collections.Counter()
print(f"{'module':16s} {'file':18s} {'line+branch':>16s} {'toggle':>18s}")
for (mod, src), c in sorted(agg.items()):
    lt, lh, tt, th = c["line_tot"], c["line_hit"], c["toggle_tot"], c["toggle_hit"]
    tot.update(c)
    rows.append(dict(module=mod, file=src, line_hit=lh, line_total=lt, toggle_hit=th, toggle_total=tt,
                     line_pct=round(100 * lh / lt, 1) if lt else None, toggle_pct=round(100 * th / tt, 1) if tt else None))
    print(f"{mod:16s} {src:18s} {lh:6d}/{lt:<6d}{(100 * lh / lt if lt else 0):5.1f}% {th:7d}/{tt:<7d}{(100 * th / tt if tt else 0):5.1f}%")
LT, LH, TT, TH = tot["line_tot"], tot["line_hit"], tot["toggle_tot"], tot["toggle_hit"]
print(f"{'TOTAL':35s} {LH:6d}/{LT:<6d}{100 * LH / LT:5.1f}% {TH:7d}/{TT:<7d}{100 * TH / TT:5.1f}%")
pathlib.Path("coverage_summary.json").write_text(json.dumps(dict(files=files, modules=rows, total=dict(
    line_hit=LH, line_total=LT, toggle_hit=TH, toggle_total=TT)), indent=1))
with open("coverage_uncovered.txt", "w") as fh:
    for (mod, src), lst in sorted(unc.items()):
        fh.write(f"== {mod} ({src}): {len(lst)} uncovered line/branch points\n")
        for x in sorted(set(lst), key=lambda s: int(s.split(":")[1].split()[0]) if s.split(":")[1].split()[0].isdigit() else 0):
            fh.write("   " + x + "\n")
