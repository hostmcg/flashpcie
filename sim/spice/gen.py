#!/usr/bin/env python3
"""Generate the ngspice decks for the flash-card power network from hw/power/tree.py.

Created by Manish Gajjar and Claude, 2026-12-18.  Same method as fpga-pcb-lab/runs/2026-12-17-spice-pdn: averaged
(switching-free) regulator models built from datasheet numbers, copper as R-L, capacitor banks as R-L-C.

  python3 sim/spice/gen.py <out dir>

Decks:
  rail_<RAIL>.cir      one slice rail (or a switch rail) at full load: DC at the balls, Z(f) at the balls, load step
  startup.cir          whole card from cold: both 12 V inputs, hot-swaps, ORing, 4 slices x 6 rails sequenced by the
                       UCD90320 (G1 -> G2A -> G2B, slices staggered), switch rails, management 3.3 V
  mismatch_common.cir  S7 as written: slot and aux 12 V on one bus; sweep slot voltage over the CEM window
  mismatch_split.cir   proposed: slot feeds only the switch domain
  plp_<case>.cir       hold-up after input loss: S7 (35 V), derated 30 V, 30 V end-of-life, 30 V with 90 W flush
  plp_charge.cir       bank charge time from 0 V
"""
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hw" / "power"))
import tree as T  # noqa: E402

LIB = r"""* Flash-card power models. Manish Gajjar and Claude, 2026-12-18. Averaged models, no switching.
.model DBODY D(IS=1e-12 N=1.05 RS=2m)

* Averaged current-mode buck. vin out sns en pg. The inductor current follows a PI on (ref - sns) through a
* first-order current loop; the input draws P_out/eta. ref = soft-start ramp, limited by dmax*vin.
.subckt BUCK vin out sns en pg params: vset=1 tss=1m kp=1 ki=1 tau=1u ilim=10 isink=5 eta=0.9 vinon=4
+ tinit=1m dmax=0.9
* Timers are linear RC integrators (OP-friendly): x(t) = a(1-exp(-t/a)), a = T/ln2, threshold reached at t = T.
Bvok vok 0 V = 0.5*(1+tanh((V(vin)-{vinon})/0.05))
Cti ti 0 1
Bti 0 ti I = V(vok) - (1-V(vok))*1e3*V(ti)
Rti ti 0 {tinit/0.6931}
Benok enok 0 V = V(en)*V(vok)*0.5*(1+tanh((V(ti)-0.7213*{tinit})/({tinit}*0.05)))
Css ss 0 1
Bss 0 ss I = V(enok)*{2*vset*0.6931/tss} - (1-V(enok))*1e4*V(ss)
Rss ss 0 {tss/0.6931}
Berr err 0 V = min(min(V(ss),{vset}), {dmax}*V(vin)) - V(sns)
Cint int 0 1
Bint 0 int I = V(enok)*{ki}*V(err) - 1e5*max(V(int)-{ilim},0) + 1e5*max(-{isink}-V(int),0) - (1-V(enok))*1e5*V(int)
Rint int 0 1e9
Bic ic 0 V = max(min({kp}*V(err)+V(int), {ilim}), -{isink})
Cil il 0 1
Bil 0 il I = (V(ic)*V(enok)-V(il))/{tau}
Ril il 0 1e9
Bout 0 out I = V(il)
Rleak out 0 1k
Bin vin 0 I = V(il)*V(out)/({eta}*max(V(vin),1))
Bpg pg 0 V = V(enok)*0.5*(1+tanh((V(sns)-0.9*{vset})/0.004))
.ends

* LM25066I hot-swap controller + external FET(s). vin out pgd. Insertion delay after VIN > UV, gate charged by
* 22 uA into Cg (sets dV/dt), current limit regulates the gate when V(sense) > vcl. Power limit not modelled.
.subckt HSWAP vin out pgd params: rs=4m vcl=25m ron=1m cg=10n ig=22u tins=6.8m vuv=9.5 vpg=10.5
Bvok vok 0 V = 0.5*(1+tanh((V(vin)-{vuv})/0.05))
Cti ti 0 1
Bti 0 ti I = V(vok) - (1-V(vok))*1e3*V(ti)
Rti ti 0 {tins/0.6931}
Ben en 0 V = V(vok)*0.5*(1+tanh((V(ti)-0.7213*{tins})/({tins}*0.02+2e-7)))
Rs vin s {rs}
Bfet s out I = (V(s)-V(out))/{ron}*0.5*(1+tanh((V(g)-V(out)-2.5)/0.15))
Dbd out s DBODY
Cg g 0 {cg}
Bg 0 g I = V(en)*{ig}*0.5*(1-tanh((V(g)-V(vin)-7)/0.1)) - 2*max(V(vin)-V(s)-{vcl},0) - (1-V(en))*1e-2*V(g)
Rg g 0 1e9
Bpg pgd 0 V = V(en)*0.5*(1+tanh((V(out)-{vpg})/0.05))
.ends

* LM5050-1 ideal-diode controller + FET: the gate amplifier regulates the forward drop (~22 mV), so the FET is
* fully on only in forward conduction and turns off as V(a)-V(k) goes to zero or negative (no reverse current).
.subckt ORFET a k params: ron=0.8m
Bor a k I = (V(a)-V(k))/{ron}*0.5*(1+tanh((V(a)-V(k)-0.010)/0.004))
Dbd a k DBODY
.ends

* Constant-power load (a regulated rail seen from its input): turns on above von (VRM VIN_ON / sequencer start),
* stays on down to voff (VRM VIN_OFF). Hysteresis kept in node st.
.subckt CPLOAD p params: pw=10 von=10.5 voff=8.0
Bup up 0 V = 0.5*(1+tanh((V(p)-{von})/0.05))
Bdn dn 0 V = 0.5*(1+tanh(({voff}-V(p))/0.05))
Cst st 0 1u
Bst 0 st I = V(up) + (1-V(up))*(1-V(dn))*V(st) - V(st)
Rst st 0 1e9
Bld p 0 I = V(st)*{pw}/max(V(p),1)
.ends
"""


def esum(banks):
    return sum(b["n"] * b["c"] * b["k"] for b in banks)


def cap_lines(tag, node, banks, where=None):
    """One series R-L-C branch per bank at `node` (bank = n identical parts in parallel)."""
    out = []
    for i, b in enumerate(banks):
        if where and b["where"] != where:
            continue
        n = b["n"]
        c, r, l = n * b["c"] * b["k"], b["esr"] / n, (b["esl"] + 0.10e-9) / n   # + 0.10 nH via to GND plane
        nm = f"{tag}_{b['where']}{i}"
        out += [f"C{nm} {node} {nm}_a {c:.4g}", f"R{nm} {nm}_a {nm}_b {r:.4g}", f"L{nm} {nm}_b 0 {l:.4g}"]
    return out


def cin_lines(tag, node, kind):
    out = []
    for i, (n, c, k, esr, esl) in enumerate(T.CIN[kind]):
        nm = f"{tag}_in{i}"
        out += [f"C{nm} {node} {nm}_a {n*c*k:.4g}", f"R{nm} {nm}_a {nm}_b {esr/n:.4g}", f"L{nm} {nm}_b 0 {esl/n:.4g}"]
    return out


def cin_total(kind):
    return sum(n * c * k for n, c, k, _, _ in T.CIN[kind])


def buck_params(rail, spec, cout, kind=None):
    rt = T.REG_TYPES[kind or T.reg_kind(rail)]
    fc = rt["fc"]
    kp = 2 * math.pi * fc * cout
    ki = kp * 2 * math.pi * fc / 4
    tau = 1 / (2 * math.pi * rt["fsw"] / 4)
    isink = rt["ilim"] * 0.5 if rt["sink"] else 0.0
    return (f"vset={spec['v']} tss={rt['tss']} kp={kp:.5g} ki={ki:.5g} tau={tau:.4g} ilim={rt['ilim']} "
            f"isink={isink} eta={rt['eta']} vinon={rt['vin_on']} tinit={rt['init']} dmax={rt['dmax']}")


def rail_net(tag, rail, spec, vin_node, en_node, load, with_pdn=True):
    """Regulator + copper + caps + load for one rail. Nodes: <tag>_vr, _pkg, _bga, _ball. Returns lines."""
    banks = T.CAPS[rail]
    cout = esum(banks)
    kind = T.reg_kind(rail)
    L = [f"* ---- {tag}: {rail} {spec['v']} V from {T.REG_TYPES[kind]['part']}"]
    if with_pdn:
        r1, l1, r2, l2, r3, l3 = T.COPPER[rail]
        L += [f"R{tag}_c1 {tag}_vr {tag}_c1 {r1:.4g}", f"L{tag}_c1 {tag}_c1 {tag}_pkg {l1:.4g}",
              f"R{tag}_c2 {tag}_pkg {tag}_c2 {r2:.4g}", f"L{tag}_c2 {tag}_c2 {tag}_bga {l2:.4g}",
              f"R{tag}_c3 {tag}_bga {tag}_c3 {r3:.4g}", f"L{tag}_c3 {tag}_c3 {tag}_ball {l3:.4g}"]
        for w, node in (("vr", f"{tag}_vr"), ("pkg", f"{tag}_pkg"), ("bga", f"{tag}_bga")):
            L += cap_lines(tag, node, banks, w)
        sense = f"{tag}_ball"
    else:   # lumped: everything on one node
        L += [f"R{tag}_c1 {tag}_vr {tag}_ball 1e-4"]
        L += cap_lines(tag, f"{tag}_vr", banks)
        sense = f"{tag}_ball"
    L.append(f"X{tag} {vin_node} {tag}_vr {sense} {en_node} {tag}_pg BUCK params: {buck_params(rail, spec, cout)}")
    L += load
    return L


def deck(title, lines, control, opts="reltol=1e-4 abstol=1e-8 vntol=1e-6 chgtol=1e-13"):
    return "\n".join([f"* {title}", "* Generated by sim/spice/gen.py (Manish Gajjar and Claude, 2026-12-18)",
                      ".include models.lib", f".options method=gear {opts} itl1=500 itl4=200",
                      *lines, ".control", "set wr_singlescale", "set wr_vecnames", *control, "quit", ".endc", ".end", ""])


# ------------------------------------------------------------------------------------------------ rail decks
def rail_deck(rail, spec):
    tag = "r"
    step = 0.5 * spec["i_max"]
    i0 = spec["i_typ"] if spec["i_typ"] + step <= spec["i_max"] * 1.0001 else spec["i_max"] - step
    i0 = spec["i_max"] - step    # step from 50 % to 100 % of i_max (worst-case top of the range)
    load = [f"Iload {tag}_ball 0 DC {i0} AC 1 PULSE({i0} {i0+step} 200u 100n 100n 200u 1)"]
    lines = ["Vin vin_s 0 DC 12", "Rin vin_s vin 2m", "Ven en 0 DC 1"]
    kind = T.reg_kind(rail)
    lines += cin_lines("vin", "vin", kind)
    lines += rail_net(tag, rail, spec, "vin", "en", load)
    lines.append(f".nodeset v({tag}_ball)={spec['v']} v({tag}_vr)={spec['v']} "
                 f"v(x{tag}.ti)={1.4427*T.REG_TYPES[kind]['init']:.4g} v(x{tag}.ss)={2*spec['v']} v(x{tag}.il)={i0} v(x{tag}.int)={i0} v(x{tag}.ic)={i0} v(x{tag}.enok)=1")
    ctrl = ["op",
            f"print v({tag}_vr) v({tag}_ball) v({tag}_pkg) v({tag}_bga) > dc_{rail}.txt",
            "ac dec 40 100 200Meg",
            f"wrdata ac_{rail}.dat mag(v({tag}_ball)) ph(v({tag}_ball))",
            "tran 5n 700u 0 20n",
            f"wrdata tran_{rail}.dat v({tag}_ball) v({tag}_vr)"]
    return deck(f"{rail}: DC, Z(f) and load step at the balls ({spec['loads']})", lines, ctrl), dict(
        rail=rail, v=spec["v"], i0=i0, step=step, tol=spec["tol"], cout=esum(T.CAPS[rail]))


# ------------------------------------------------------------------------------------------------ startup
def startup_deck():
    L = []
    t0 = 1e-3
    L += [f"VSLOT slot_src 0 PWL(0 0 {t0} 0 {t0+5e-3} 12)", f"VAUX aux_src 0 PWL(0 0 {t0} 0 {t0+5e-3} 12)"]
    for name, src in (("SLOT", "slot_src"), ("AUX", "aux_src")):
        p = T.INPUTS[name]
        L += [f"R{name}_p {src} {name}_l {p['r_path']}", f"L{name}_p {name}_l {name.lower()}_in {p['l_path']}"]
    hs_nodes = {"U27": ("slot_in", "p12v_slot", "pg_slot"), "U28": ("aux_in", "p12v_aux_hs", "pg_aux")}
    for ref, h in T.HOTSWAP.items():
        vin, out, pg = hs_nodes[ref]
        tins = h["c_timer"] * T.HS_TIMER_V / T.HS_TIMER_INS_I
        L.append(f"X{ref} {vin} {out} {pg} HSWAP params: rs={h['rs']} vcl={h['vcl']} ron={h['ron']/h['n_fet']} "
                 f"cg={h['c_gate']} ig={T.HS_GATE_I} tins={tins:.4g}")
    L.append("XU42 p12v_aux_hs bus0 ORFET params: ron=0.8m")
    # aux bus: tap 0 = entry near slice 3 (U28 at x 254) ... the bus runs to slice 0 and the PLP at x 44
    taps = {s: T.SLICE_X[s] + 8 for s in range(T.N_SLICES)}
    order = sorted(list(taps.items()) + [("plp", T.PLP_X)], key=lambda kv: -kv[1])
    prev, prev_x = "bus0", T.AUX_HS_X
    for name, x in order:
        node = f"bus_{name}"
        dl = abs(prev_x - x) + 10
        L += [f"Rb_{name} {prev} {node}_l {T.BUS_R_PER_MM*dl:.4g}", f"Lb_{name} {node}_l {node} {T.BUS_L_PER_MM*dl:.4g}"]
        prev, prev_x = node, x
    # switch domain
    L += cin_lines("vr40", "p12v_slot", "tps546") + cin_lines("vr41", "p12v_slot", "tps62933")
    for rail, en in (("P0V8_SW", "pg_slot"), ("P1V8_SW", "P0V8_SW_pg")):
        s = T.COMMON_RAILS[rail]
        L += rail_net(rail, rail, s, "p12v_slot", en, [f"Rld_{rail} {rail}_ball 0 {s['v']/s['i_typ']:.4g}"],
                      with_pdn=False)
    # management 3.3 V from the aux bus (near PLP)
    s = T.COMMON_RAILS["P3V3_MGMT"]
    L += cin_lines("u45", "bus_plp", "tps62933")
    L += rail_net("P3V3_MGMT", "P3V3_MGMT", s, "bus_plp", "pg_aux",
                  [f"Rld_mgmt P3V3_MGMT_ball 0 {s['v']/s['i_typ']:.4g}"], with_pdn=False)
    # PLP charger: draws from bus_plp, charges the bank (precharge state: empty at power-up)
    L += plp_bank_lines(T.PLP["v_charge_derated"], 1.0, 1.0)
    L += [f"Bchg_in bus_plp 0 I = V(chg_i)*V(bank)/({T.PLP['charge_eta']}*max(V(bus_plp),1))",
          "Bchg_i chg_i 0 V = V(pg_aux)*min({:.3g}*{:.3g}*max(V(bus_plp),1)/max(V(bank),1), {:.3g})"
          "*0.5*(1-tanh((V(bank)-{:.3g})/0.05))".format(T.PLP["charge_input_ilim"], T.PLP["charge_eta"],
                                                        T.PLP["charge_imax"], T.PLP["v_charge_derated"]),
          "Bchg_o 0 bank I = V(chg_i)"]
    # slices
    probes = []
    for s in range(T.N_SLICES):
        bus = f"bus_{s}"
        L += cin_lines(f"s{s}vr0", bus, "tps546") + cin_lines(f"s{s}vr1", bus, "ltm4686")
        L += cin_lines(f"s{s}vr2", bus, "ltm4686") + cin_lines(f"s{s}vr3", bus, "tps62933")
        # UCD90320: slice timer starts when the aux hot-swap reports power good
        t_start = T.SEQ["start_after_bus"] + s * T.SEQ["stagger"]
        gd = T.SEQ["group_delay"]
        L += [f"Ct{s} t{s} 0 1", f"Bt{s} 0 t{s} I = V(pg_aux) > 0.5 ? 1 : -1e4*V(t{s})", f"Rt{s} t{s} 0 1e4",
              f"Ben_G1_{s} en_G1_{s} 0 V = 0.5*(1+tanh((V(t{s})-{t_start})/1e-5))"]
        prev_pg = None
        for g in T.GROUP_ORDER:
            rails = [r for r, sp in T.SLICE_RAILS.items() if sp["grp"] == g]
            if g != "G1":
                # group enable = all rails of the previous group >= 90 %, plus the programmed delay
                L += [f"Ballpg_{g}_{s} allpg_{g}_{s} 0 V = {prev_pg}",
                      f"Cd_{g}_{s} d_{g}_{s} 0 1",
                      f"Bd_{g}_{s} 0 d_{g}_{s} I = V(allpg_{g}_{s}) > 0.5 ? 1 : -1e4*V(d_{g}_{s})",
                      f"Rd_{g}_{s} d_{g}_{s} 0 1e4",
                      f"Ben_{g}_{s} en_{g}_{s} 0 V = 0.5*(1+tanh((V(d_{g}_{s})-{gd})/1e-5))"]
            for r in rails:
                sp = T.SLICE_RAILS[r]
                tag = f"s{s}_{r}"
                L += rail_net(tag, r, sp, bus, f"en_{g}_{s}", [f"Rld_{tag} {tag}_ball 0 {sp['v']/sp['i_typ']:.4g}"],
                              with_pdn=False)
                probes.append((s, r, g, tag))
            prev_pg = "*".join(f"V(s{s}_{r}_pg)" for r in rails)
    vecs = ["v(slot_in)", "v(aux_in)", "v(p12v_slot)", "v(p12v_aux_hs)", "v(bus_0)", "v(bank)",
            "i(VSLOT)", "i(VAUX)", "v(P0V8_SW_ball)", "v(P1V8_SW_ball)", "v(P3V3_MGMT_ball)", "v(pg_aux)", "v(pg_slot)"]
    vecs += [f"v({tag}_ball)" for _, _, _, tag in probes]
    ctrl = ["tran 2u 90m 0 10u uic", "wrdata startup.dat " + " ".join(vecs)]
    return deck("Whole card power-up: inputs, hot-swap, ORing, sequenced slices", L, ctrl), dict(
        vecs=vecs, probes=probes, t0=t0)


def plp_bank_lines(vcharge, cscale, esrscale):
    p = T.PLP
    c = p["n_caps"] * p["c_each"] * cscale
    esr = p["esr_each"] / p["n_caps"] * esrscale
    return [f"Cbank bank bank_a {c:.5g}", f"Rbank bank_a bank_b {esr:.4g}", "Lbank bank_b 0 2n", "Rbleed bank 0 100k"]


# ------------------------------------------------------------------------------------------------ PLP hold-up
def plp_deck(case, vcharge, cscale, esrscale, flush_w):
    p = T.PLP
    t_fail = 40e-3
    L = [f"VAUX aux_src 0 PWL(0 0 1m 12 {t_fail} 12 {t_fail+50e-6} 0)",
         f"RAUX_p aux_src aux_l {T.INPUTS['AUX']['r_path']}", f"LAUX_p aux_l aux_in {T.INPUTS['AUX']['l_path']}",
         "CAUX_host aux_src 0 1m"]
    h = T.HOTSWAP["U28"]
    L.append(f"XU28 aux_in p12v_aux_hs pg_aux HSWAP params: rs={h['rs']} vcl={h['vcl']} ron={h['ron']/h['n_fet']} "
             f"cg={h['c_gate']} ig={T.HS_GATE_I} tins=2m")
    L.append("Chs p12v_aux_hs 0 10u")
    L += ["XU42 p12v_aux_hs bus_m ORFET params: ron=0.8m", "Vm42 bus_m bus 0"]
    cbus = T.N_SLICES * (cin_total("tps546") + 2 * cin_total("ltm4686") + cin_total("tps62933")) + \
        cin_total("tps62933") + cin_total("lm5146")
    L += [f"Cbus bus bus_a {cbus:.4g}", "Rbus bus_a 0 1m"]
    # loads: slices as constant power at full flush load, management 3 W
    per_slice = (flush_w - T.MGMT_POWER_12V) / T.N_SLICES
    for s in range(T.N_SLICES):
        L.append(f"XLD{s} bus CPLOAD params: pw={per_slice:.4g}")
    L.append(f"XLDM bus CPLOAD params: pw={T.MGMT_POWER_12V} voff=4.0")
    # bank + charger (holds the bank at vcharge until the comparator trips)
    L += plp_bank_lines(vcharge, cscale, esrscale)
    L += [f"Bchg_i chg_i 0 V = (1-V(pfail))*min({p['charge_input_ilim']}*{p['charge_eta']}*12/max(V(bank),1),"
          f" {p['charge_imax']})*0.5*(1-tanh((V(bank)-{vcharge})/0.2))",
          "Bchg_o 0 bank I = V(chg_i)", f"Bchg_in bus 0 I = V(chg_i)*V(bank)/({p['charge_eta']}*max(V(bus),1))"]
    # PFAIL comparator on the input side of the ORing FET (TLV3012), 5 us response
    pf = T.PFAIL
    L += [f"Bpf 0 pfail I = (0.5*(1-tanh((V(p12v_aux_hs)-{pf['v_fall']})/0.05)) - V(pfail))/{pf['delay']}",
          "Cpf pfail 0 1", "Rpf pfail 0 1e9"]
    # LM5146 backup buck: always enabled, diode emulation (no sinking), regulates the bus at backup_vset
    fc = 20e3
    kp = 2 * math.pi * fc * cbus
    ki = kp * 2 * math.pi * fc / 4
    L += ["Cen_b en_b 0 1u", "Ben_b 0 en_b I = (V(pg_aux)-V(en_b))*0.5*(1+tanh((V(pg_aux)-V(en_b))/0.01))", "Ren_b en_b 0 1e9",
          f"XU46 bank bus bus en_b pg_b BUCK params: vset={p['backup_vset']} tss=10u kp={kp:.5g} ki={ki:.5g} "
          f"tau={1/(2*math.pi*100e3):.4g} ilim={p['backup_ilim']} isink=0 eta={p['backup_eta']} vinon=6 "
          f"tinit=1u dmax={p['backup_dmax']}"]
    vecs = ["v(aux_in)", "v(p12v_aux_hs)", "v(bus)", "v(bank)", "v(pfail)", "i(Vm42)", "v(xu46.il)"]
    L.append(f".ic v(bank)={vcharge}")
    ctrl = ["tran 5u 120m 0 20u uic", f"wrdata plp_{case}.dat " + " ".join(vecs)]
    return deck(f"PLP hold-up, case {case}: bank {vcharge} V x{cscale} C, ESR x{esrscale}, flush {flush_w} W", L,
                ctrl, opts="reltol=1e-3 abstol=1e-7 vntol=1e-5"), dict(case=case, vcharge=vcharge, cscale=cscale, esrscale=esrscale, flush_w=flush_w,
                            t_fail=t_fail, cbus=cbus)


def plp_charge_deck():
    p = T.PLP
    L = ["Vbus bus 0 DC 12", "Vpg pg_aux 0 DC 1"]
    L += plp_bank_lines(35, 1.0, 1.0)
    vlim = 35.0
    L += [f"Bchg_i chg_i 0 V = min({p['charge_input_ilim']}*{p['charge_eta']}*12/max(V(bank),1), {p['charge_imax']})"
          f"*0.5*(1-tanh((V(bank)-{vlim})/0.02))", "Bchg_o 0 bank I = V(chg_i)"]
    ctrl = ["tran 1m 3 0 1m uic", "wrdata plp_charge.dat v(bank) v(chg_i)"]
    return deck("PLP bank charge from 0 V (LTC3643, 1 A input limit, 2 A max charge)", L + [".ic v(bank)=0"], ctrl)


# ------------------------------------------------------------------------------------------------ 12 V mismatch
def mismatch_deck(topology):
    L = ["VSLOT slot_src 0 PWL(0 0 1m 11.04 30m 11.04 90m 12.96)", "VAUX aux_src 0 PWL(0 0 1m 12)"]
    for name, src in (("SLOT", "slot_src"), ("AUX", "aux_src")):
        p = T.INPUTS[name]
        L += [f"R{name}_p {src} {name.lower()}_in {p['r_path']}"]
    out_slot = {"common": "bus", "common_or": "p12v_slot_hs", "split": "p12v_slot"}[topology]
    for ref, vin, out in (("U27", "slot_in", out_slot), ("U28", "aux_in", "p12v_aux_hs")):
        h = T.HOTSWAP[ref]
        L.append(f"X{ref} {vin} {out} pg_{ref} HSWAP params: rs={h['rs']} vcl={h['vcl']} ron={h['ron']/h['n_fet']} "
                 f"cg={h['c_gate']} ig={T.HS_GATE_I} tins=2m")
    L.append("XU42 p12v_aux_hs bus ORFET params: ron=0.8m")
    if topology == "common_or":
        L += ["XU49 p12v_slot_hs bus ORFET params: ron=0.8m", "Chs2 p12v_slot_hs 0 10u"]
    L += ["Cbus bus 0 2m", "Chs1 p12v_aux_hs 0 10u"] + (["Cslot p12v_slot 0 300u"] if topology == "split" else [])
    slices_w = T.N_SLICES * T.SLICE_POWER_12V + T.MGMT_POWER_12V
    L.append(f"XLDS bus CPLOAD params: pw={slices_w}")
    L.append(f"XLDSW {'p12v_slot' if topology == 'split' else 'bus'} CPLOAD params: pw={T.SWITCH_POWER_12V}")
    if topology == "split":
        L.append("Rsplit_dummy p12v_slot 0 1Meg")
    vs = "v(slot_src) i(VSLOT) i(VAUX) v(bus)" + (" v(p12v_slot)" if topology == "split" else "")
    ctrl = ["tran 10u 90m 0 20u uic", f"wrdata mismatch_{topology}.dat {vs}"]
    return deck(f"12 V current sharing, {topology} bus: slot swept over CEM +/-8 %, aux at 12.00 V", L, ctrl)


def main(out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "models.lib").write_text(LIB)
    meta = {"rails": {}, "plp": {}}
    for rail, spec in {**T.SLICE_RAILS, **{k: v for k, v in T.COMMON_RAILS.items() if k != "P3V3_MGMT"}}.items():
        text, m = rail_deck(rail, spec)
        (out / f"rail_{rail}.cir").write_text(text)
        meta["rails"][rail] = m
    text, m = startup_deck()
    (out / "startup.cir").write_text(text)
    meta["startup"] = m
    for case, args in {"A_s7_35V": (35.0, 1.0, 1.0, 120.0), "B_derated_30V": (30.0, 1.0, 1.0, 120.0),
                       "C_30V_end_of_life": (30.0, 0.8, 2.0, 120.0), "D_30V_EOL_90W": (30.0, 0.8, 2.0, T.PLP["flush_cap"])}.items():
        text, m = plp_deck(case, *args)
        (out / f"plp_{case}.cir").write_text(text)
        meta["plp"][case] = m
    (out / "plp_charge.cir").write_text(plp_charge_deck())
    for topo in ("common", "common_or", "split"):
        (out / f"mismatch_{topo}.cir").write_text(mismatch_deck(topo))
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    print("decks:", sorted(p.name for p in out.glob("*.cir")))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "sim/spice/decks")
