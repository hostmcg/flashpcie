#!/usr/bin/env python3
"""Post-process the flash-card power SPICE runs: numbers, pass/fail against the limits in hw/power/tree.py, plots.

Created by Manish Gajjar and Claude, 2026-12-18.   python3 sim/spice/post.py   (after run_all.sh)
Writes results/summary.json and results/*.png.
"""
import json
import math
import pathlib
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
D, R = HERE / "decks", HERE / "results"
sys.path.insert(0, str(HERE.parents[1] / "hw" / "power"))
import tree as T  # noqa: E402

SER = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({"font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
                     "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 2,
                     "legend.frameon": False, "figure.dpi": 130})
F_EFF = 20e6   # impedance target applied up to here; above it the package/die capacitance (not modelled) takes over


def load(name):
    with open(D / name) as f:
        hdr = f.readline().split()
        return hdr, np.loadtxt(f)


def ripple(rail, spec):
    rt = T.REG_TYPES[T.reg_kind(rail)]
    vin, vo = 12.0, spec["v"]
    d = vo / vin
    di = (vin - vo) * d / (rt["L"] * rt["fsw"])
    banks = T.CAPS[rail]
    c = sum(b["n"] * b["c"] * b["k"] for b in banks if b["where"] == "vr") or 1e-6
    esr = 1 / sum(b["n"] / b["esr"] for b in banks if b["where"] == "vr")
    return di, di / (8 * rt["fsw"] * c) + di * esr


def rails():
    meta = json.loads((D / "meta.json").read_text())["rails"]
    out = {}
    for rail, m in meta.items():
        spec = {**T.SLICE_RAILS, **T.COMMON_RAILS}[rail]
        dc = {l.split("=")[0].strip(): float(l.split("=")[1]) for l in (D / f"dc_{rail}.txt").read_text().splitlines()
              if "=" in l}
        _, ac = load(f"ac_{rail}.dat")
        f, z = ac[:, 0], ac[:, 1]
        _, tr = load(f"tran_{rail}.dat")
        t, vb = tr[:, 0], tr[:, 1]
        zt, allow = T.z_target(rail, spec)
        band = f <= F_EFF
        over = f[band & (z > zt)]
        vpre = vb[(t > 150e-6) & (t < 199e-6)].mean()
        droop = vpre - vb[(t > 200e-6) & (t < 400e-6)].min()
        over_v = vb[(t > 400e-6) & (t < 650e-6)].max() - vpre
        di, vr = ripple(rail, spec)
        v = spec["v"]
        worst_low = v * (1 - T.VR_ACC) - droop - vr / 2 - (v - dc["v(r_ball)"])
        worst_high = v * (1 + T.VR_ACC) + over_v + vr / 2 + (dc["v(r_ball)"] - v)
        lo, hi = v * (1 - spec["tol"]), v * (1 + spec["tol"])
        out[rail] = dict(
            v=v, i_load=m["i0"] + m["step"], step=m["step"], v_ball_dc=dc["v(r_ball)"], v_reg_out=dc["v(r_vr)"],
            copper_drop_mV=(dc["v(r_vr)"] - dc["v(r_ball)"]) * 1e3, z_target_mohm=zt * 1e3,
            z_peak_mohm=float(z[band].max() * 1e3), z_peak_f=float(f[band][z[band].argmax()]),
            z_over_band=[float(over.min()), float(over.max())] if len(over) else None,
            droop_mV=droop * 1e3, overshoot_mV=over_v * 1e3, ripple_pp_mV=vr * 1e3, ripple_il_pp=di,
            allow_mV=allow * 1e3, worst_low=worst_low, worst_high=worst_high, window=[lo, hi],
            verdict="pass" if (worst_low >= lo and worst_high <= hi) else "FAIL")
        out[rail]["_curves"] = (f, z, t, vb, zt, vpre)
    return out


def startup():
    hdr, d = load("startup.dat")
    t = d[:, 0]
    col = {h: i for i, h in enumerate(hdr)}

    def cross(v, th):
        i = int(np.argmax(v >= th))
        return float(t[i]) if v[i] >= th else None

    res = {"slices": {}}
    res["slot_in_peak_A"] = float(-d[:, col["i(VSLOT)"]].min())
    res["aux_in_peak_A"] = float(-d[:, col["i(VAUX)"]].min())
    res["slot_final_A"] = float(-d[-1, col["i(VSLOT)"]])
    res["aux_final_A"] = float(-d[-1, col["i(VAUX)"]])
    pg = d[:, col["v(pg_aux)"]]
    res["t_12v_valid"] = 6e-3
    res["t_pg_aux"] = cross(pg, 0.5)
    res["t_pg_slot"] = cross(d[:, col["v(pg_slot)"]], 0.5)
    for rail in ("P0V8_SW", "P1V8_SW", "P3V3_MGMT"):
        v = d[:, col[f"v({rail}_ball)"]]
        vn = T.COMMON_RAILS[rail]["v"]
        res[rail] = dict(t90=cross(v, 0.9 * vn), overshoot_pct=float((v.max() / vn - 1) * 100))
    ok_all = True
    for s in range(T.N_SLICES):
        rows, first, last = {}, 1e9, 0
        for r, sp in T.SLICE_RAILS.items():
            v = d[:, col[f"v(s{s}_{r}_ball)"]]
            vn = sp["v"]
            t1, t90, t97 = cross(v, 0.01 * vn), cross(v, 0.9 * vn), cross(v, 0.97 * vn)
            i1, i97 = np.searchsorted(t, t1), np.searchsorted(t, t97)
            seg = v[i1:i97 + 1]
            mono = float(np.min(np.diff(seg))) if len(seg) > 2 else 0.0
            rows[r] = dict(grp=sp["grp"], t_start=t1, t90=t90, t97=t97, ramp_ms=(t90 - t1) * 1e3,
                           nonmono_mV=max(0.0, -mono * 1e3), overshoot_pct=float((v.max() / vn - 1) * 100),
                           final=float(v[-1]))
            first, last = min(first, t1), max(last, t97)
        checks = []
        for ga, gb in (("G1", "G2A"), ("G2A", "G2B")):
            a90 = max(x["t90"] for x in rows.values() if x["grp"] == ga)
            bst = min(x["t_start"] for x in rows.values() if x["grp"] == gb)
            checks.append(dict(rule=f"{gb} starts after all {ga} >= 90 %", margin_us=(bst - a90) * 1e6,
                               ok=bst >= a90))
        ramp_ok = all(0.2 <= x["ramp_ms"] <= 100 for x in rows.values())
        mono_ok = all(x["nonmono_mV"] < 1.0 for x in rows.values())
        cvp = (last - first) * 1e3
        ok = all(c["ok"] for c in checks) and ramp_ok and mono_ok and cvp < 10
        ok_all &= ok
        res["slices"][s] = dict(rails=rows, order=checks, tramp_ok=ramp_ok, monotonic=mono_ok,
                                first_to_last_ms=cvp, all_rails_good=last, ok=ok)
    res["t_all_good_after_12v_ms"] = (max(x["all_rails_good"] for x in res["slices"].values()) - 6e-3) * 1e3
    res["ok"] = ok_all
    res["_d"] = (t, d, col)
    return res


def mismatch():
    out = {}
    for topo in ("common", "common_or", "split"):
        hdr, d = load(f"mismatch_{topo}.dat")
        t = d[:, 0]
        m = (t > 30e-3)
        vs, isl, iax = d[m, 1], -d[m, 2], -d[m, 3]
        out[topo] = dict(vslot=vs, islot=isl, iaux=iax,
                         islot_max=float(isl.max()), islot_min=float(isl.min()),
                         vslot_at_5p5=float(vs[np.argmax(isl >= 5.5)]) if (isl >= 5.5).any() else None)
    return out


def plp():
    meta = json.loads((D / "meta.json").read_text())["plp"]
    out = {}
    for case, m in meta.items():
        hdr, d = load(f"plp_{case}.dat")
        t = d[:, 0]
        col = {h: i for i, h in enumerate(hdr)}
        bus, bank, pf = d[:, col["v(bus)"]], d[:, col["v(bank)"]], d[:, col["v(pfail)"]]
        tf = m["t_fail"]
        i_pf = int(np.argmax((t > tf) & (pf > 0.5)))
        t_pf = float(t[i_pf])
        after = t > t_pf
        below = after & (bus < T.PLP["hold_end_v"])
        t_end = float(t[np.argmax(below)]) if below.any() else float(t[-1])
        v0 = float(bank[(t > tf - 1e-3) & (t < tf)].mean())
        take = (t > t_pf) & (t < t_pf + 2e-3)
        ifwd = d[:, col["i(Vm42)"]]   # Vm42 is after the FET: positive = forward, into the bus
        out[case] = dict(**{k: m[k] for k in ("vcharge", "cscale", "esrscale", "flush_w")},
                         bank_v_at_fail=v0, t_detect_us=(t_pf - tf) * 1e6,
                         bus_min_takeover=float(bus[take].min()), holdup_ms=(t_end - t_pf) * 1e3,
                         required_ms=T.PLP["flush_window"] * 1e3,
                         margin=((t_end - t_pf) / T.PLP["flush_window"]),
                         reverse_peak_A=float(max(0.0, -ifwd[t > tf].min())),
                         bank_v_end=float(bank[np.searchsorted(t, t_end) - 1]),
                         e_stored_J=0.5 * T.PLP["n_caps"] * T.PLP["c_each"] * m["cscale"] * v0 ** 2)
        out[case]["verdict"] = "pass" if out[case]["holdup_ms"] >= out[case]["required_ms"] * 1.2 else (
            "marginal" if out[case]["holdup_ms"] >= out[case]["required_ms"] else "FAIL")
        out[case]["_c"] = (t - t_pf, bus, bank)
    hdr, d = load("plp_charge.dat")
    t, vb = d[:, 0], d[:, 1]
    out["charge"] = {f"t_to_{v}V_s": float(t[np.argmax(vb >= v)]) for v in (28.5, 33.25)}
    return out


def plots(rr, su, mm, pp):
    # 1. impedance, normalised to target
    fig, axs = plt.subplots(2, 4, figsize=(13, 5.6), sharex=True)
    for ax, (rail, r) in zip(axs.flat, rr.items()):
        f, z, *_ , zt, _ = r["_curves"]
        ax.loglog(f, z * 1e3, color=SER[0])
        ax.axhline(zt * 1e3, color=SER[7], lw=1.2, ls="--")
        ax.axvline(F_EFF, color=INK2, lw=0.8, ls=":")
        ax.set_title(f"{rail}  target {zt*1e3:.1f} mΩ", fontsize=9, color=INK)
        ax.set_xlim(1e2, 2e8)
    for ax in axs[-1]:
        ax.set_xlabel("Hz")
    for ax in axs[:, 0]:
        ax.set_ylabel("|Z| at the balls, mΩ")
    fig.suptitle("Impedance at the balls (blue) vs target (dashed red); dotted line = 20 MHz, above it the package "
                 "capacitance (not modelled) takes over", fontsize=9, color=INK2)
    fig.tight_layout()
    fig.savefig(R / "impedance.png")
    plt.close(fig)
    # 2. load steps, deviation in mV with the allowed band
    fig, axs = plt.subplots(2, 4, figsize=(13, 5.6), sharex=True)
    for ax, (rail, r) in zip(axs.flat, rr.items()):
        _, _, t, vb, _, vpre = r["_curves"]
        ax.plot(t * 1e6, (vb - vpre) * 1e3, color=SER[0])
        ax.axhspan(-r["allow_mV"], r["allow_mV"], color=SER[2], alpha=0.10, lw=0)
        ax.set_title(f"{rail}: {r['step']:.1f} A step, ±{r['allow_mV']:.0f} mV allowed", fontsize=9, color=INK)
        ax.set_xlim(150, 650)
    for ax in axs[-1]:
        ax.set_xlabel("µs (step up at 200, down at 400, 100 ns edges)")
    for ax in axs[:, 0]:
        ax.set_ylabel("ΔV at the balls, mV")
    fig.tight_layout()
    fig.savefig(R / "steps.png")
    plt.close(fig)
    # 3. startup
    t, d, col = su["_d"]
    fig, axs = plt.subplots(3, 1, figsize=(11, 8.2), gridspec_kw=dict(height_ratios=[1, 1.4, 1]))
    ax = axs[0]
    ax.plot(t * 1e3, -d[:, col["i(VAUX)"]], color=SER[0], label="12V-2x6 aux input")
    ax.plot(t * 1e3, -d[:, col["i(VSLOT)"]], color=SER[1], label="slot 12 V input")
    ax.axhline(5.5, color=SER[7], lw=1, ls="--")
    ax.text(1, 5.7, "slot limit 5.5 A (CEM)", color=INK2, fontsize=8)
    ax.set_ylabel("input current, A")
    ax.legend(loc="upper left", ncol=2)
    ax = axs[1]
    for k, (r, sp) in enumerate(T.SLICE_RAILS.items()):
        for s in range(T.N_SLICES):
            ax.plot(t * 1e3, d[:, col[f"v(s{s}_{r}_ball)"]], color=SER[k], lw=1.4,
                    label=f"{r} ({sp['grp']})" if s == 0 else None)
    ax.set_ylabel("slice rails, V (4 slices)")
    ax.set_xlim(60, 90)
    ax.set_ylim(-0.1, 3.3)
    ax.legend(loc="upper left", ncol=6, fontsize=8)
    ax.set_title("Slices staggered 2 ms; inside each slice G1 → G2A → G2B at 90 %", fontsize=9, color=INK)
    ax = axs[2]
    for k, n in enumerate(["v(p12v_slot)", "v(bus_0)", "v(bank)"]):
        ax.plot(t * 1e3, d[:, col[n]], color=SER[k],
                label={"v(p12v_slot)": "P12V_SLOT", "v(bus_0)": "P12V_AUX (slice 0 tap)", "v(bank)": "PLP bank"}[n])
    ax.set_ylabel("V")
    ax.set_xlabel("ms (host 12 V ramps 1 → 6 ms)")
    ax.legend(loc="upper left", ncol=3)
    fig.tight_layout()
    fig.savefig(R / "startup.png")
    plt.close(fig)
    # 4. 12 V sharing
    fig, ax = plt.subplots(figsize=(7.5, 4))
    names = {"common": "S7 common bus, no ORing", "common_or": "S7 common bus + ORing", "split": "proposed split buses"}
    for k, (topo, m) in enumerate(mm.items()):
        ax.plot(m["vslot"], m["islot"], color=SER[k], label=names[topo])
    ax.axhline(5.5, color=SER[7], lw=1, ls="--")
    ax.axhline(0, color=INK2, lw=0.8)
    ax.text(11.05, 5.8, "CEM slot limit 5.5 A", fontsize=8, color=INK2)
    ax.set_xlabel("slot 12 V at the host, V (aux held at 12.00 V)")
    ax.set_ylabel("current drawn from the slot, A")
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(R / "mismatch.png")
    plt.close(fig)
    # 5. PLP
    fig, axs = plt.subplots(1, 2, figsize=(12, 4))
    for k, (case, m) in enumerate((c, v) for c, v in pp.items() if c != "charge"):
        tt, bus, bank = m["_c"]
        axs[0].plot(tt * 1e3, bus, color=SER[k], label=case.replace("_", " "))
        axs[1].plot(tt * 1e3, bank, color=SER[k], label=case.replace("_", " "))
    axs[0].axhline(T.PLP["hold_end_v"], color=SER[7], ls="--", lw=1)
    axs[0].axvline(25, color=INK2, ls=":", lw=1)
    axs[0].text(25.5, 11.6, "25 ms flush window", fontsize=8, color=INK2)
    axs[0].set_ylabel("P12V_AUX bus, V")
    axs[1].set_ylabel("bank, V")
    for ax in axs:
        ax.set_xlim(-2, 75)
        ax.set_xlabel("ms after PFAIL# asserts")
    axs[1].legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    fig.savefig(R / "plp.png")
    plt.close(fig)


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [strip(v) for v in o]
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    return o


def main():
    R.mkdir(exist_ok=True)
    rr, su, mm, pp = rails(), startup(), mismatch(), plp()
    plots(rr, su, mm, pp)
    mm_s = {k: {kk: vv for kk, vv in v.items() if kk not in ("vslot", "islot", "iaux")} for k, v in mm.items()}
    summary = strip(dict(rails=rr, startup=su, mismatch=mm_s, plp=pp))
    (R / "summary.json").write_text(json.dumps(summary, indent=1))
    print("| Rail | Load | DC at balls | Copper drop | Z peak (<=20 MHz) / target | Step droop / over | Ripple p-p |"
          " Worst case vs window | Verdict |")
    for rail, r in rr.items():
        print(f"| {rail} | {r['i_load']:.1f} A ({r['step']:.1f} A step) | {r['v_ball_dc']:.4f} | "
              f"{r['copper_drop_mV']:.1f} mV | {r['z_peak_mohm']:.2f} / {r['z_target_mohm']:.1f} mΩ"
              f"{' (over ' + format(r['z_over_band'][0], '.3g') + '-' + format(r['z_over_band'][1], '.3g') + ' Hz)' if r['z_over_band'] else ''} | "
              f"{r['droop_mV']:.1f} / {r['overshoot_mV']:.1f} mV | {r['ripple_pp_mV']:.1f} mV | "
              f"{r['worst_low']:.4f}-{r['worst_high']:.4f} in {r['window'][0]:.4f}-{r['window'][1]:.4f} | {r['verdict']} |")
    print(json.dumps({k: v for k, v in summary["startup"].items() if k != "slices"}, indent=1))
    for s, v in summary["startup"]["slices"].items():
        print("slice", s, "ok", v["ok"], "first-to-last %.2f ms" % v["first_to_last_ms"],
              [(c["rule"], round(c["margin_us"])) for c in v["order"]], "mono", v["monotonic"], "tramp", v["tramp_ok"],
              {r: round(x["overshoot_pct"], 2) for r, x in v["rails"].items()})
    print(json.dumps(summary["mismatch"], indent=1))
    print(json.dumps(summary["plp"], indent=1))


if __name__ == "__main__":
    main()
