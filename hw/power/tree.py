#!/usr/bin/env python3
"""Power tree of the flash card: the one place where rails, regulators, loads, capacitor banks and limits are typed.

Created by Manish Gajjar and Claude, 2026-12-18. Read by:
  hw/schematic/netlist.py   (schematic: parts and nets of the power section)
  sim/spice/gen.py          (ngspice decks)
  docs/specs/S12-pcb-schematic-plan.md quotes the tables printed by `python3 hw/power/tree.py`.

Sources for every limit are in SOURCES at the bottom. Values marked EST are estimates waiting on vendor data
(Quartus PTC for the FPGA, Broadcom for the switch, NAND vendor after the NDA).
"""
import json
import math
import pathlib

# ------------------------------------------------------------------------------------------- input / 12 V domains
# Decision proposed in S12 (from the SPICE mismatch run): two 12 V domains instead of S7's one common bus.
#   P12V_SLOT  slot 12 V (<= 5.5 A by CEM) -> PCIe switch rails only. Not backed by PLP.
#   P12V_AUX   12V-2x6 auxiliary -> the four slices, management 3.3 V, PLP charger. Backed by PLP.
INPUTS = {
    # name: (nominal V, CEM tolerance, max A the card may draw, path R from source to hot-swap in ohm, path L in H)
    "SLOT": dict(v=12.0, tol=0.08, imax=5.5, r_path=0.004, l_path=30e-9,
                 note="5 x +12V fingers (B1-B3, A2-A3) + host plane; CEM 5.5 A, 10.8-13.2 V (+/-8 %)"),
    "AUX": dict(v=12.0, tol=0.08, imax=25.0, r_path=0.012, l_path=150e-9,
                note="12V-2x6 (6 power pins) + 30 cm 16 AWG cable + PSU; sense pins limit power (150-600 W)"),
}

HOTSWAP = {  # LM25066I, external N-FET(s). SNVS824C.
    "U27": dict(inp="SLOT", out="P12V_SLOT", rs=0.004, vcl=0.025, n_fet=1, ron=0.0010, c_gate=10e-9,
                c_timer=22e-9, note="I_LIM = 25 mV / 4 mOhm = 6.25 A (CL=GND)"),
    "U28": dict(inp="AUX", out="P12V_AUX_HS", rs=0.001, vcl=0.025, n_fet=2, ron=0.0010, c_gate=22e-9,
                c_timer=22e-9, note="I_LIM = 25 mV / 1 mOhm = 25 A (CL=GND); 2 FETs in parallel"),
}
HS_GATE_I = 22e-6          # LM25066I GATE source current, typ (SNVS824C)
HS_TIMER_FAULT_I = 90e-6   # TIMER charge current while limiting
HS_TIMER_INS_I = 5.5e-6    # TIMER charge current during insertion delay
HS_TIMER_V = 1.7           # TIMER threshold

ORING = {"U42": dict(a="P12V_AUX_HS", k="P12V_AUX", ron=0.0008, note="LM5050-1 + N-FET: blocks PLP back-feed")}
PFAIL = dict(sense="P12V_AUX_HS", v_fall=10.8, hyst=0.3, delay=5e-6, part="TLV3012 comparator + 1.24 V ref")

# 12 V bus copper (plan: L6 + L9 strips, 1 oz each, about 15 mm wide along the VRM band) -> ohm per mm of length
SHEET_1OZ = 1.72e-8 / 35e-6            # 0.491 mOhm/sq
BUS_R_PER_MM = SHEET_1OZ / 2 / 15.0    # two layers in parallel, 15 mm wide
BUS_L_PER_MM = 4e-7 * math.pi * 0.10e-3 / 15.0 * 1e3 / 1e3  # mu0 * h / w per mm; h = 0.10 mm to GND

# ------------------------------------------------------------------------------------------- rails
# Per-slice rails. Agilex 5 groups: G1 -> G2A -> G2B, each group starts when the previous is >= 90 % (813161).
# tol_total: AC + VR accuracy at the balls (821801 Table 23/24); vr_acc and ripple are what we allocate.
# i_max/i_typ: S7 ranges, upper end = max. step: load step used for droop / target Z (50 % of i_max).
SLICE_RAILS = {
    # name      V     i_typ i_max group  reg   ch  tol   loads
    "VCCL":  dict(v=0.80, i_typ=12.0, i_max=20.0, grp="G1", reg="VR{s}0", ch=0, tol=0.030,
                  loads="FPGA VCC, VCCP, VCCL_SDM, VCC_IO_SDM, VCCL_ADC_SDM (SmartVID 0.70-0.90 V)"),
    "P1V0":  dict(v=1.00, i_typ=2.0, i_max=3.0, grp="G1", reg="VR{s}2", ch=1, tol=0.025,
                  loads="VCCH_SDM, VCC_HSSI, VCCERT_GTS (P1V0_GR1)"),
    "P1V8":  dict(v=1.80, i_typ=1.2, i_max=2.0, grp="G2A", reg="VR{s}3", ch=0, tol=0.025,
                  loads="VCCPT, VCCEHT_GTS (tight +/-2.5 %), VCCIO_SDM, VCCADC, VCCPLL_SDM, DDR5 VPP x3, QSPI"),
    "P2V5":  dict(v=2.50, i_typ=3.0, i_max=5.0, grp="G2A", reg="VR{s}1", ch=0, tol=0.050,
                  loads="NAND VCC x6 packages (vendor: 2.5 or 3.3 V, NDA)"),
    "P1V2":  dict(v=1.20, i_typ=3.0, i_max=5.0, grp="G2B", reg="VR{s}1", ch=1, tol=0.030,
                  loads="VCCIO_PIO (NAND banks), VCCRCORE, NAND VCCQ x6"),
    "P1V1":  dict(v=1.10, i_typ=1.8, i_max=3.0, grp="G2B", reg="VR{s}2", ch=0, tol=0.030,
                  loads="VCCIO_PIO (DDR5 banks), DDR5 VDD/VDDQ x3 (x32+ECC) (DDR5 window 1.067-1.166 V)"),
}
GROUP_ORDER = ["G1", "G2A", "G2B"]
VR_ACC = 0.005       # +/-0.5 % DC accuracy (TPS546D24A 0-85 C, LTM4686 max over temp)
RIPPLE_ALLOC = 0.005  # +/-0.5 % allocated to switching ripple; the rest is for load steps

COMMON_RAILS = {
    "P0V8_SW": dict(v=0.80, i_typ=18.0, i_max=25.0, reg="VR40", ch=0, tol=0.030, bus="P12V_SLOT",
                    loads="PEX89072 core (EST, Broadcom NDA)"),
    "P1V8_SW": dict(v=1.80, i_typ=1.0, i_max=2.0, reg="VR41", ch=0, tol=0.050, bus="P12V_SLOT",
                    loads="PEX89072 analog/IO (EST)"),
    "P3V3_MGMT": dict(v=3.30, i_typ=0.8, i_max=2.0, reg="U45", ch=0, tol=0.050, bus="P12V_AUX",
                      loads="MCU, UCD90320, Si5332 + buffer, FT4232H, sensors (ORed with slot 3.3 V by U47/U48)"),
}

# ------------------------------------------------------------------------------------------- regulators
# kind: tps546 | ltm4686 | tps62933 | lm5146.  fsw, L, tss from the datasheet options; fc = loop crossover we design for.
REG_TYPES = {
    "tps546": dict(part="TPS546D24A", fsw=650e3, L=0.22e-6, tss=1e-3, ilim=40.0, eta=0.89, vin_on=8.5,
                   init=0.5e-3, fc=65e3, dmax=0.85, sink=True),
    "ltm4686": dict(part="LTM4686", fsw=500e3, L=0.33e-6, tss=1e-3, ilim=12.0, eta=0.85, vin_on=5.5,
                    init=39e-3, fc=50e3, dmax=0.90, sink=True),
    "tps62933": dict(part="TPS62933", fsw=1.2e6, L=2.2e-6, tss=1e-3, ilim=4.0, eta=0.85, vin_on=4.2,
                     init=0.3e-3, fc=40e3, dmax=0.98, sink=False),
}

# Capacitor banks per rail: list of (count, C each, DC-bias factor at the rail voltage, ESR each, ESL each incl.
# mounting, where). where: "vr" = at the regulator, "pkg" = around the FPGA (top/bottom), "bga" = under the BGA.
POLY470 = (470e-6, 1.00, 0.006, 1.2e-9)   # 2.5 V polymer tantalum/aluminium, 7343
MLCC100 = (100e-6, 0.80, 0.002, 0.9e-9)   # 1206 X5R 4 V
MLCC47 = (47e-6, 0.70, 0.003, 0.8e-9)     # 0805 X5R 6.3 V
MLCC22 = (22e-6, 0.85, 0.003, 0.65e-9)    # 0603 X6S 4 V
MLCC4u7 = (4.7e-6, 0.85, 0.006, 0.45e-9)  # 0402
MLCC1u = (1e-6, 0.90, 0.010, 0.40e-9)     # 0402 (0201 where the via field needs it)


def bank(n, part, where):
    c, k, esr, esl = part
    return dict(n=n, c=c, k=k, esr=esr, esl=esl, where=where)


CAPS = {
    "VCCL": [bank(4, POLY470, "vr"), bank(8, MLCC100, "vr"), bank(24, MLCC22, "pkg"), bank(40, MLCC4u7, "bga"),
             bank(60, MLCC1u, "bga")],                                    # pass 2: 1 uF 40 -> 60
    "P1V0": [bank(1, POLY470, "vr"), bank(4, MLCC100, "vr"), bank(6, MLCC22, "pkg"), bank(10, MLCC4u7, "bga"),
             bank(10, MLCC1u, "bga")],                                    # rev B: + 10 x 4.7 uF (3 MHz peak)
    # pass 2: + 470 uF polymer, 100 uF 2 -> 4 (pass 1 failed: 13.5 mOhm at 14-75 kHz vs 10 mOhm)
    "P1V8": [bank(2, MLCC47, "vr"), bank(6, MLCC22, "pkg"), bank(12, MLCC1u, "bga")],
    "P2V5": [bank(1, (330e-6, 1.0, 0.010, 1.2e-9), "vr"), bank(4, MLCC47, "vr"), bank(12, MLCC22, "pkg"),
             bank(24, MLCC1u, "bga")],   # pkg = 2 x 22 uF per NAND package, bga = 4 x 1 uF per package
    "P1V2": [bank(1, POLY470, "vr"), bank(2, MLCC100, "vr"), bank(10, MLCC22, "pkg"), bank(10, MLCC4u7, "bga"),
             bank(30, MLCC1u, "bga")],                                    # rev B: + 10 x 4.7 uF (1.9 MHz peak)
    "P1V1": [bank(1, POLY470, "vr"), bank(2, MLCC100, "vr"), bank(10, MLCC22, "pkg"), bank(20, MLCC4u7, "bga"),
             bank(25, MLCC1u, "bga")],                                    # pass 2: + 470 uF on P1V2 and P1V1
    "P0V8_SW": [bank(4, POLY470, "vr"), bank(8, MLCC100, "vr"), bank(20, MLCC22, "pkg"), bank(40, MLCC4u7, "bga"),
                bank(60, MLCC1u, "bga")],                                 # pass 2: + 40 x 4.7 uF, 1 uF 40 -> 60
    "P1V8_SW": [bank(2, MLCC47, "vr"), bank(10, MLCC1u, "bga")],
    "P3V3_MGMT": [bank(2, MLCC47, "vr"), bank(10, (0.1e-6, 1.0, 0.03, 0.4e-9), "bga")],
}
# Input caps per regulator on the 12 V bus (16 V-rated MLCC at 12 V keep ~45 %; 1 polymer 16 V each)
CIN = {"tps546": [(6, 22e-6, 0.45, 0.003, 0.7e-9), (1, 100e-6, 1.0, 0.025, 2e-9)],
       "ltm4686": [(4, 22e-6, 0.45, 0.003, 0.7e-9), (1, 47e-6, 1.0, 0.03, 2e-9)],
       "tps62933": [(2, 10e-6, 0.45, 0.005, 0.6e-9)],
       "lm5146": [(4, 22e-6, 0.45, 0.003, 0.7e-9)]}

# Copper from regulator to balls (plan, see S12 section 4): (R vr->pkg, L vr->pkg, R pkg->bga, L pkg->bga,
# R vias->balls, L vias->balls).
COPPER = {
    "VCCL": (0.15e-3, 60e-12, 0.10e-3, 25e-12, 0.03e-3, 8e-12),    # L6 island + L8 partial, 80 via pairs
    "P1V0": (1.5e-3, 300e-12, 1.0e-3, 120e-12, 0.4e-3, 40e-12),
    "P1V8": (2.0e-3, 400e-12, 1.0e-3, 150e-12, 0.5e-3, 50e-12),
    "P2V5": (2.5e-3, 450e-12, 2.0e-3, 300e-12, 0.5e-3, 50e-12),    # to the NAND row, worst package
    "P1V2": (1.5e-3, 350e-12, 1.0e-3, 200e-12, 0.4e-3, 40e-12),
    "P1V1": (1.2e-3, 300e-12, 0.8e-3, 150e-12, 0.3e-3, 30e-12),
    "P0V8_SW": (0.15e-3, 60e-12, 0.10e-3, 25e-12, 0.03e-3, 8e-12),
    "P1V8_SW": (2.0e-3, 400e-12, 1.0e-3, 150e-12, 0.5e-3, 50e-12),
    "P3V3_MGMT": (10e-3, 1e-9, 5e-3, 0.5e-9, 1e-3, 0.1e-9),
}


# Rev B: the regulator-to-load copper resistance comes from the IR-drop solve over the real pour shapes
# (sim/pdn/ir_drop.py, worst slice), split 60/40 between the trunk and the spread inside the load area.
# Inductance and the via/ball term (third pair) stay as estimated until the board is routed.
_IR = pathlib.Path(__file__).resolve().parents[2] / "sim" / "pdn" / "results" / "ir_drop.json"
COPPER_SOURCE = "estimate"
if _IR.exists():
    _ir = json.loads(_IR.read_text())
    for _rail in list(COPPER):
        _nets = [n for n in _ir if n == _rail or n.startswith(_rail + "_S")]
        if _nets:
            _r = max(_ir[n]["r_eff_mohm"] for n in _nets) * 1e-3
            _c = COPPER[_rail]
            COPPER[_rail] = (0.6 * _r, _c[1], 0.4 * _r, _c[3], _c[4], _c[5])
    COPPER_SOURCE = "ir_drop.json (rev B pours)"


def reg_kind(rail):
    if rail in ("VCCL", "P0V8_SW"):
        return "tps546"
    if rail in ("P1V8", "P1V8_SW", "P3V3_MGMT"):
        return "tps62933"
    return "ltm4686"


# ------------------------------------------------------------------------------------------- slices and timing
N_SLICES = 4
SLICE_X = [60 + 62 * s for s in range(N_SLICES)]   # VRM band x position of slice s (mm, placement.json)
AUX_HS_X = 254.0      # U28 (placement), mm
PLP_X = 44.0          # U29/U46 (placement), mm
SLICE_POWER_12V = 29.5   # W per slice at 12 V, full load (P1 power table)
SWITCH_POWER_12V = 31.0  # W, switch domain at 12 V (28 W switch + VRM loss)
MGMT_POWER_12V = 3.0     # W

SEQ = dict(stagger=2e-3, group_delay=0.2e-3, start_after_bus=41e-3)   # UCD90320: waits out the LTM4686 39 ms init

# ------------------------------------------------------------------------------------------- PLP
PLP = dict(
    n_caps=20, c_each=470e-6, esr_each=0.020, v_rated=35.0,      # 20 caps (CPLP1-2), Dec 22; 28 on Dec 19, 22 before
    v_charge_s7=35.0, v_charge_derated=30.0,                    # S7 as written / 86 % of rating
    flush_power=120.0, flush_window=25e-3,                      # S7 section 5: uncapped flush demand
    flush_cap=90.0,                                             # Dec 22: MCU/firmware caps flush power at 90 W (required with 20 caps)
    backup_vset=10.2, backup_eta=0.95, backup_ilim=16.0, backup_dmax=0.94,   # LM5146 at 400 kHz: 90-94 % max duty
    charge_input_ilim=1.0, charge_eta=0.88, charge_imax=2.0,    # LTC3643: 50 mV / 50 mOhm = 1 A input limit
    hold_end_v=9.0,                                             # bus below this = VRMs no longer guaranteed
)

SOURCES = {
    "813918": "Agilex 5 Device Data Sheet: VCC/VCCP SmartVID 0.70-0.903 V +/-3 %, tRAMP 200 us - 100 ms",
    "821801": "Agilex 5 PCB Design Guidelines Table 23/24: rail tolerances at the balls / VCCL sense pins",
    "813161": "Agilex 5 Power Management UG: groups 1 -> 2A -> 2B at 90 %, monotonic, CvP < 10 ms first-to-last",
    "SNVS824C": "LM25066I: 2.9-17 V, CL 25/46 mV, GATE 22 uA, TIMER 90 uA fault / 5.5 uA insertion, 1.7 V",
    "SLUSDN0A": "TPS546D24A: 2.95-16 V, 40 A, +/-0.5 % (0-85 C), TON_RISE 0.5-31.75 ms, 225 kHz-1.5 MHz",
    "LTM4686": "LTM4686: 4.5-17 V, dual 10 A (12 A peak), +/-0.5 % max DC error, 39 ms turn-on time",
    "LTC3643": "LTC3643: 3-17 V in, CAP up to 40 V, 2 A max charge, 50 mV input current limit, PFI 1.0 V",
    "SNVSBV0A": "LM5146: 5.5-100 V, 0.8 V +/-1 %, max duty 90-94 % at 400 kHz",
    "DDR5": "DDR5 VDD = VDDQ 1.067-1.166 V, VPP 1.746-1.908 V (module datasheets quoting JEDEC)",
    "CEM": "PCIe CEM: 12 V slot 5.5 A, +/-8 %; 3.3 V 3 A +/-9 %; 12 V cap load up to 2000 uF at 5.5 A",
}


def z_target(rail, spec):
    """Target impedance: (tolerance - VR accuracy - ripple allocation) * V / step, step = 50 % of i_max."""
    allow = (spec["tol"] - VR_ACC - RIPPLE_ALLOC) * spec["v"]
    return allow / (0.5 * spec["i_max"]), allow


if __name__ == "__main__":
    print("| Rail | V | I typ / max | Group | Regulator | Tolerance | Allowed for steps | Z target |")
    print("|---|---|---|---|---|---|---|---|")
    for r, s in {**SLICE_RAILS, **COMMON_RAILS}.items():
        z, allow = z_target(r, s)
        print(f"| {r} | {s['v']:.2f} | {s['i_typ']:.1f} / {s['i_max']:.1f} A | {s.get('grp', '-')} | "
              f"{s['reg']} {REG_TYPES[reg_kind(r)]['part']} | +/-{s['tol']*100:.1f} % | {allow*1e3:.0f} mV | "
              f"{z*1e3:.1f} mOhm |")
