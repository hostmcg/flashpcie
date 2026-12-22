"""PLP bank size sweep (Dec 22): smallest cap count that meets the 25 ms flush window at end of life.

Runs the same ngspice hold-up deck as gen.py/post.py for n_caps x flush power at 30 V, end of life
(C x0.8, ESR x2). Pass = hold-up >= 1.2 x window (post.py rule).  python3 sim/spice/plp_sweep.py
"""
import json, os, subprocess, sys, tempfile
import numpy as np
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hw", "power"))
import gen  # noqa: E402
import tree as T  # noqa: E402

def holdup(n, flush_w, vcharge=30.0, cscale=0.8, esrscale=2.0):
    T.PLP["n_caps"] = n
    text, m = gen.plp_deck(f"s{n}_{int(flush_w)}", vcharge, cscale, esrscale, flush_w)
    with tempfile.TemporaryDirectory() as d:
        (open(os.path.join(d, "models.lib"), "w")).write(gen.LIB)
        open(os.path.join(d, "x.cir"), "w").write(text)
        subprocess.run(["ngspice", "-b", "x.cir"], cwd=d, capture_output=True, timeout=900)
        f = os.path.join(d, f"plp_s{n}_{int(flush_w)}.dat")
        with open(f) as fh:
            hdr = fh.readline().split(); raw = np.loadtxt(fh)
    t = raw[:, 0]; col = {h: i for i, h in enumerate(hdr)}
    bus, pf = raw[:, col["v(bus)"]], raw[:, col["v(pfail)"]]
    t_pf = float(t[np.argmax((t > m["t_fail"]) & (pf > 0.5))])
    below = (t > t_pf) & (bus < T.PLP["hold_end_v"])
    t_end = float(t[np.argmax(below)]) if below.any() else float(t[-1])
    return (t_end - t_pf) * 1e3

if __name__ == "__main__":
    res = []
    for n in (16, 18, 20, 22):
        for fw in (90.0, 120.0):
            h = holdup(n, fw)
            res.append(dict(n_caps=n, flush_w=fw, holdup_ms=round(h, 1), margin=round(h / 25.0, 2)))
            print(res[-1], flush=True)
    os.makedirs(os.path.join(os.path.dirname(__file__), "results"), exist_ok=True)
    json.dump(res, open(os.path.join(os.path.dirname(__file__), "results", "plp_sweep.json"), "w"), indent=1)
