#!/usr/bin/env python3
"""Flash-card schematic as code: every part, every pin, every net. This file is the schematic source; the KiCad
sheets in hw/schematic/kicad/ are generated from it (kicad_sch.py) and checked back against it.

Created by Manish Gajjar and Claude, 2026-12-18 (same approach as fpga-pcb's tools/pcb/netlist.py).

Pin-accurate symbols (pin numbers from the datasheets): LM25066I (SNVS824C), LM5146 (SNVSBV0A), LTC3643, and the
power/sideband fingers of the PCIe x16 edge (CEM). TPS546D24A is pin-accurate except its PVIN/PGND/SW groups.
Every other IC is FUNCTIONAL: pins are named by function and numbered by name, to be bound to the vendor ball map
when it arrives (Agilex 5 pin-out file, PEX89072 and NAND under NDA, DDR5 JEDEC ballout, LTM4686 LGA map).
Decoupling arrays are bank symbols (one symbol, Qty field) whose counts come from hw/power/tree.py.

  python3 hw/schematic/netlist.py            check and print a summary
  python3 hw/schematic/netlist.py --json F   write {sheets, symbols, parts}
"""
import collections
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hw" / "power"))
import tree as T  # noqa: E402

SYM = {}     # name -> dict(pins=[(num, name, side, etype)], desc, prefix, functional)
PARTS = []   # dict(ref, sym, value, sheet, conn{pin num: net}, fields)
SHEETS = collections.OrderedDict([
    ("01_power_input", "12 V inputs, hot-swap, ORing, PFAIL, management 3.3 V"),
    ("02_plp", "Power-loss protection: charger, bank, backup buck"),
    ("03_mgmt", "Sequencer, MCU, clocks, debug, FRU"),
    ("04_switch", "PCIe edge, PEX89072 switch and its rails, MCIO"),
    *[(f"1{s}_slice{s}", f"Slice {s}: Agilex 5, VRMs, DDR5 x3 (x32+ECC), NAND x6") for s in range(T.N_SLICES)],
])


def sym(name, pins, desc, prefix="U", functional=False):
    """pins: list of (num, name, side L/R, etype). For functional symbols num may be None (num = name)."""
    out = []
    for p in pins:
        num, nm, side, et = p
        out.append((str(num if num is not None else nm), nm, side, et))
    nums = [p[0] for p in out]
    assert len(nums) == len(set(nums)), f"{name}: duplicate pin numbers"
    SYM[name] = dict(pins=out, desc=desc, prefix=prefix, functional=functional)


def fn(names_l, names_r, et="passive"):
    """Functional pin list: numbers = names."""
    return [(None, n, "L", e if isinstance(n, str) and False else (n[1] if isinstance(n, tuple) else et))
            for n in []] + \
        [(None, n if isinstance(n, str) else n[0], "L", n[1] if isinstance(n, tuple) else et) for n in names_l] + \
        [(None, n if isinstance(n, str) else n[0], "R", n[1] if isinstance(n, tuple) else et) for n in names_r]


def part(ref, s, value, sheet, conn, **fields):
    pins = {p[0]: p for p in SYM[s]["pins"]}
    for k in conn:
        assert str(k) in pins, f"{ref}: {s} has no pin {k}"
    PARTS.append(dict(ref=ref, sym=s, value=value, sheet=sheet, conn={str(k): v for k, v in conn.items()},
                      fields=fields))


# ------------------------------------------------------------------------------------------------ generic symbols
sym("R", [(1, "~", "L", "passive"), (2, "~", "R", "passive")], "Resistor", "R")
sym("C", [(1, "~", "L", "passive"), (2, "~", "R", "passive")], "Capacitor", "C")
sym("CPOL", [(1, "+", "L", "passive"), (2, "-", "R", "passive")], "Polarized capacitor", "C")
sym("CBANK", [(1, "~", "L", "passive"), (2, "~", "R", "passive")], "Capacitor bank (Qty field = parts)", "CB")
sym("L", [(1, "~", "L", "passive"), (2, "~", "R", "passive")], "Inductor", "L")
sym("D", [(1, "K", "L", "passive"), (2, "A", "R", "passive")], "Diode / TVS", "D")
sym("LED", [(1, "K", "L", "passive"), (2, "A", "R", "passive")], "LED", "D")
sym("NMOS", [(1, "G", "L", "input"), (2, "S", "R", "passive"), (3, "D", "R", "passive")],
    "N-MOSFET, SON5x6 (pins: G=4, S=1-3, D=5-8 tab; pin numbers here are symbol pins)", "Q")

# ------------------------------------------------------------------------------------------------ pin-accurate ICs
sym("LM25066I", [(15, "VIN", "L", "power_in"), (14, "SENSE", "L", "input"), (16, "UVLO/EN", "L", "input"),
                 (17, "OVLO", "L", "input"), (5, "CL", "L", "input"), (6, "CB", "L", "input"),
                 (9, "TIMER", "L", "passive"), (10, "PWR", "L", "passive"), (8, "RETRY", "L", "input"),
                 (1, "ADR2", "L", "input"), (2, "ADR1", "L", "input"), (3, "ADR0", "L", "input"),
                 (13, "GATE", "R", "output"), (12, "OUT", "R", "input"), (7, "FB", "R", "input"),
                 (11, "PGD", "R", "open_collector"), (19, "SDA", "R", "bidirectional"), (20, "SCL", "R", "input"),
                 (21, "SMBA", "R", "open_collector"), (4, "VDD", "R", "power_out"), (22, "VREF", "R", "passive"),
                 (23, "DIODE", "R", "passive"), (24, "VAUX", "R", "input"), (18, "GND", "R", "power_in"),
                 ("EP", "EP", "R", "passive")],
    "Hot-swap controller with PMBus, 2.9-17 V (TI SNVS824C). EP: no internal connection, solder to GND")
sym("LM5146", [(20, "VIN", "L", "power_in"), (1, "EN/UVLO", "L", "input"), (2, "RT", "L", "passive"),
               (3, "SS/TRK", "L", "passive"), (4, "COMP", "L", "output"), (5, "FB", "L", "input"),
               (8, "SYNCIN", "L", "input"), (11, "ILIM", "L", "passive"), (7, "SYNCOUT", "L", "output"),
               (18, "HO", "R", "output"), (19, "SW", "R", "passive"), (17, "BST", "R", "passive"),
               (13, "LO", "R", "output"), (14, "VCC", "R", "power_out"), (10, "PGOOD", "R", "open_collector"),
               (12, "PGND", "R", "power_in"), (6, "AGND", "R", "power_in"), (15, "EP", "R", "passive"),
               (9, "NC9", "R", "no_connect"), (16, "NC16", "R", "no_connect")],
    "100 V synchronous buck controller (TI SNVSBV0A). SYNCIN to AGND = diode emulation")
sym("LTC3643", [("4", "VIN", "L", "power_in"), ("5", "VIN_2", "L", "power_in"), ("24", "CLP", "L", "input"),
                ("6", "GATE", "L", "output"), ("7", "RUN", "L", "input"), ("13", "PFI", "L", "input"),
                ("8", "FBSYS", "L", "input"), ("9", "FBCAP", "L", "input"), ("10", "ITH", "L", "passive"),
                ("21", "ILIM", "L", "passive"), ("3", "CAP", "R", "power_out"), ("18", "SW", "R", "passive"),
                ("19", "SW_2", "R", "passive"), ("20", "SW_3", "R", "passive"), ("15", "BOOST", "R", "passive"),
                ("16", "INDIS", "R", "passive"), ("17", "INDIS_2", "R", "passive"), ("14", "INTVCC", "R", "power_out"),
                ("11", "CAPGD", "R", "open_collector"), ("12", "PFO", "R", "open_collector"),
                ("1", "PGND", "R", "power_in"), ("2", "PGND_2", "R", "power_in"), ("25", "SGND", "R", "power_in"),
                ("22", "NC22", "R", "no_connect"), ("23", "NC23", "R", "no_connect")],
    "2 A bidirectional backup supply, used as the bank charger (ADI LTC3643)")
sym("TPS546D24A", [("21", "PVIN", "L", "power_in"), ("26", "AVIN", "L", "power_in"), ("27", "EN/UVLO", "L", "input"),
                   ("28", "VDD5", "L", "power_out"), ("4", "BP1V5", "L", "power_out"), ("29", "MSEL2", "L", "passive"),
                   ("30", "VSEL", "L", "passive"), ("31", "ADRSEL", "L", "passive"), ("32", "MSEL1", "L", "passive"),
                   ("38", "SYNC", "L", "bidirectional"), ("35", "VSHARE", "L", "passive"),
                   ("8", "SW", "R", "power_out"), ("7", "BOOT", "R", "passive"), ("33", "VOSNS", "R", "input"),
                   ("34", "GOSNS/SLAVE", "R", "input"), ("1", "PGD/RST_B", "R", "open_collector"),
                   ("2", "PMB_DATA", "R", "bidirectional"), ("3", "PMB_CLK", "R", "input"),
                   ("6", "SMB_ALRT", "R", "open_collector"), ("39", "BCX_CLK", "R", "bidirectional"),
                   ("40", "BCX_DAT", "R", "bidirectional"), ("5", "DRTN", "R", "passive"),
                   ("37", "AGND", "R", "power_in"), ("9", "PGND", "R", "power_in"), ("36", "NC", "R", "no_connect")],
    "40 A PMBus buck (TI SLUSDN0A). PVIN/PGND/SW pin groups (10-25) bind from the TI footprint")

# ------------------------------------------------------------------------------------------------ functional ICs
sym("LTM4686", fn(["VIN0", "VIN1", "SVIN", "RUN0", "RUN1", "SDA", "SCL", "ALERT", "ASEL", "VOUT0_CFG", "VOUT1_CFG",
                   "FSWPH_CFG", "SHARE_CLK", "SYNC"],
                  ["VOUT0", "VOUT1", "VOSNS0+", "VOSNS0-", "VOSNS1", "PGOOD0", "PGOOD1", "FAULT0", "FAULT1",
                   "INTVCC", "GND"]),
    "Dual 10 A uModule with PMBus (ADI LTM4686). LGA ball map to bind", functional=True)
sym("TPS62933", fn(["VIN", "EN", "SS", "FB", "RT"], ["SW", "BST", "PG", "GND"]),
    "3.8-30 V 3 A sync buck (TI TPS62933). Pin numbers to bind", functional=True)
sym("LM5050-1", fn(["IN", "VS", "OFF"], ["GATE", "OUT", "GND"]), "Ideal-diode controller (TI LM5050-1)",
    functional=True)
sym("LM66100", fn(["VIN", "CE"], ["VOUT", "ST", "GND"]), "Ideal-diode switch 1.5 A (TI LM66100)", functional=True)
sym("TLV3012", fn(["IN+", "IN-", "V+"], ["OUT", "REF", "GND"]), "Comparator + 1.242 V reference (TI TLV3012)",
    functional=True)
sym("UCD90320", fn(["V33D", "V33A", "PMBUS_CLK", "PMBUS_DATA", "PMBUS_ALERT", "PMBUS_CNTRL"] +
                   [f"MON{i}" for i in range(1, 31)] + [f"GPI{i}" for i in range(1, 32)],
                   [f"GPIO_EN{i}" for i in range(1, 25)] + ["GPIO_HS_EN", "GPIO_PLP_ARM", "GPIO_FAULT", "GPIO_PFAIL",
                                                            "GND"]),
    "32-rail sequencer/monitor (TI UCD90320). GPIO names are this design's assignment", functional=True)
sym("MCU", fn(["VDD", "VBAT", "NRST", "SWD", "UART_DBG", "SMB_SCL", "SMB_SDA", "PMB_SCL", "PMB_SDA", "ETH_RMII",
               "HSE_CLK", "PFAIL_IRQ"],
              ["FPGA_nCONFIG[3:0]", "FPGA_CONF_DONE[3:0]", "PFAIL_N_OUT", "LED[4:0]", "AUX_SENSE0", "AUX_SENSE1",
               "AUX_CBL_PRES_N", "AUX_STABLE", "GND"]), "STM32H5 management MCU", functional=True)
sym("SI5332", fn(["VDD", "VDDO", "XA", "XB", "SCL", "SDA", "OE_N"], ["CLK_PCIE_SW", "CLK_FPGA[3:0]", "CLK_DDR_REF[3:0]",
                                                          "CLK_MCU", "GND"]),
    "Clock generator (SiTime/Skyworks Si5332)", functional=True)
sym("REFBUF", fn(["VDD", "CLK_IN_P", "CLK_IN_N", "OE_N"], ["REFCLK_SLICE[3:0]", "REFCLK_MCIO[1:0]", "GND"]),
    "100 MHz HCSL fanout buffer", functional=True)
sym("FT4232H", fn(["VCC", "USB_DP_DM"], ["JTAG", "UART_MCU", "UART_FPGA", "I2C_SCL", "I2C_SDA", "GND"]), "USB bridge",
    functional=True)
sym("EEPROM", fn(["VCC", "SCL", "SDA", "WP"], ["A[2:0]", "GND"]), "I2C EEPROM", functional=True)
sym("TEMP", fn(["VCC", "SCL", "SDA", "DXP", "DXN"], ["ALERT", "GND"]), "Temperature sensor", functional=True)
sym("SPIMEM", fn(["VCC", "SPI"], ["GND"]), "SPI EEPROM / flash", functional=True)
sym("HDR", fn(["JTAG", "SWD", "UART"], ["GND"]), "Debug header", "J", functional=True)
sym("MCIO", fn(["TX", "RX", "REFCLK", "SIDEBAND"], ["GND"]), "MCIO connector (SFF-TA-1016)", "J", functional=True)
sym("QSPI", fn(["VCC", "IF"], ["GND"]), "QSPI NOR config flash 1.8 V (IF = CLK, CS#, DQ[3:0])", functional=True)
sym("CONN", fn(["P"], ["N"]), "Connector placeholder", "J", functional=True)
sym("PEX89072", fn(["VDD_CORE", "VDD_SENSE", "VDD18", "VDD_ANA", "PERST_N", "REFCLK", "SMB_SCL", "SMB_SDA", "SPI_EEPROM", "JTAG",
                    "UP_TX[15:0]", "UP_RX[15:0]"],
                   [f"DN{p}_TX[3:0]" for p in range(4)] + [f"DN{p}_RX[3:0]" for p in range(4)] +
                   ["MCIO_A_TX[7:0]", "MCIO_A_RX[7:0]", "MCIO_B_TX[7:0]", "MCIO_B_RX[7:0]", "PERST_DN[5:0]", "GND"]),
    "Broadcom PEX89072 72-lane Gen5 switch (pin-out under NDA)", functional=True)
sym("PCIE_X16", [("B1", "+12V", "L", "power_out"), ("B2", "+12V_2", "L", "power_out"),
                 ("B3", "+12V_3", "L", "power_out"), ("A2", "+12V_4", "L", "power_out"),
                 ("A3", "+12V_5", "L", "power_out"), ("A9", "+3.3V", "L", "power_out"),
                 ("A10", "+3.3V_2", "L", "power_out"), ("B8", "+3.3V_3", "L", "power_out"),
                 ("B10", "+3.3VAUX", "L", "power_out"), ("A11", "PERST#", "L", "output"),
                 ("B11", "WAKE#", "L", "open_collector"), ("B5", "SMCLK", "L", "bidirectional"),
                 ("B6", "SMDAT", "L", "bidirectional"), ("A1", "PRSNT1#", "L", "passive"),
                 ("B81", "PRSNT2#", "L", "passive"), ("A13", "REFCLK+", "R", "output"), ("A14", "REFCLK-", "R", "output"),
                 ("PET", "PET[15:0]", "R", "input"), ("PER", "PER[15:0]", "R", "output"), ("GND", "GND", "R", "power_in")],
    "PCIe x16 card edge (CEM): power/sideband pins numbered, lanes as buses")
sym("CONN_12V2X6", fn([("12V[5:0]", "power_out"), ("SENSE0", "output"), ("SENSE1", "output"),
                       ("CARD_PWR_STABLE", "input"), ("CARD_CBL_PRES#", "output")], [("GND[5:0]", "power_in")]),
    "12V-2x6 auxiliary power connector (600 W class)", "J", functional=True)
sym("AGILEX5", fn(
    ["VCC", "VCCP", "VCCL_SDM", "VCC_IO_SDM", "VCCL_ADC_SDM", "VCCL_SENSE_P", "VCCL_SENSE_N", "VCCH_SDM", "VCC_HSSI",
     "VCCERT_GTS", "VCCPT", "VCCEHT_GTS", "VCCIO_SDM", "VCCADC", "VCCPLL_SDM", "VCCFUSEWR_SDM", "VCCIO_PIO_NAND",
     "VCCIO_PIO_DDR", "VCCRCORE", "VCCIO_HVIO", "VCCBAT", "GND"],
    ["GTS_TX[3:0]", "GTS_RX[3:0]", "GTS_REFCLK", "EXP_TX[3:0]", "EXP_RX[3:0]", "PERST_N", "PFAIL_N", "OSC_CLK",
     "DDR_REFCLK", "SDM_PMBUS_SCL", "SDM_PMBUS_SDA", "AS_QSPI", "nCONFIG", "nSTATUS", "CONF_DONE", "JTAG", "UART"] +
    [f"DDR{d}" for d in range(3)] + [f"NAND_CH{c}" for c in range(12)] + ["TEMPDIODE", "LED"]),
    "Altera Agilex 5 E-Series 065A, B32A package. Pin-out file pending (power pins grouped by rail)",
    functional=True)
sym("DDR5_X16", fn(["VDD", "VDDQ", "VPP", "ZQ"], ["IF", "VSS"]),
    "DDR5 x16 FBGA-106, IF = DQ/DQS/CA/CK/CS/RESET_n/ALERT_n bundle (JEDEC ballout to bind)", functional=True)
sym("NAND16", fn(["VCC", "VCCQ", "VPP", "CH_A", "CH_B", "WP_N"], ["ZQ", "VREFQ", "VSS"]),
    "16-die TLC NAND package, 2 channels (vendor ballout under NDA)", functional=True)


# ------------------------------------------------------------------------------------------------ helpers
_n = collections.Counter()


def nxt(prefix):
    _n[prefix] += 1
    return f"{prefix}{_n[prefix]}"


def R(sheet, a, b, value, ref=None):
    part(ref or nxt("R"), "R", value, sheet, {1: a, 2: b})


def C(sheet, a, b, value, ref=None, s="C"):
    part(ref or nxt("C"), s, value, sheet, {1: a, 2: b})


def bank(sheet, net, banks, tag):
    """Decoupling banks from tree.CAPS (one CBANK symbol per bank)."""
    for b in banks:
        c = b["c"]
        cv = f"{c*1e6:.3g}uF"
        part(nxt("CB"), "CBANK", f"{b['n']}x {cv}", sheet, {1: net, 2: "GND"}, Qty=str(b["n"]),
             Placement={"vr": "at regulator", "pkg": "around the package", "bga": "under the BGA (bottom)"}[b["where"]],
             Rail=tag)


# ------------------------------------------------------------------------------------------------ 01 power input
S = "01_power_input"
part("J0", "PCIE_X16", "PCIe x16 edge", "04_switch",
     {"B1": "+12V_SLOT_IN", "B2": "+12V_SLOT_IN", "B3": "+12V_SLOT_IN", "A2": "+12V_SLOT_IN", "A3": "+12V_SLOT_IN",
      "A9": "+3V3_SLOT", "A10": "+3V3_SLOT", "B8": "+3V3_SLOT", "B10": "+3V3_AUX_SLOT", "A11": "PERST_N",
      "B11": "NC_WAKE", "B5": "SMB_HOST_CLK", "B6": "SMB_HOST_DAT", "A1": "PRSNT1_N", "B81": "PRSNT1_N",
      "A13": "PCIE_REFCLK_P", "A14": "PCIE_REFCLK_N", "PET": "PCIE_UP_RX", "PER": "PCIE_UP_TX_AC", "GND": "GND"})
part("J1", "CONN_12V2X6", "12V-2x6", S, {"12V[5:0]": "+12V_AUX_IN", "GND[5:0]": "GND", "SENSE0": "AUX_SENSE0",
                                          "SENSE1": "AUX_SENSE1", "CARD_PWR_STABLE": "AUX_PWR_STABLE",
                                          "CARD_CBL_PRES#": "AUX_CBL_PRES_N"})
for ref, (vin, vout, rs, nfet, uv) in {"U27": ("+12V_SLOT_IN", "P12V_SLOT", "4m", 1, ("100k", "11k")),
                                        "U28": ("+12V_AUX_IN", "P12V_AUX_HS", "1m", 2, ("100k", "11k"))}.items():
    h = T.HOTSWAP[ref]
    k = ref[1:]
    sn = f"HS{k}_SNS"
    part(f"D{k}", "D", "SMDJ15A", S, {1: vin, 2: "GND"}, Note="input TVS")
    C(S, vin, "GND", "10uF 25V")
    part(f"R{k}0", "R", f"{rs} 1% 2512", S, {1: vin, 2: sn}, Note=h["note"])
    for q in range(nfet):
        part(f"Q{k}{q}", "NMOS", "PSMN1R0-30YLD (30 V ASFET, SOA to confirm)", S,
             {1: f"HS{k}_GATE_R", 2: vout, 3: sn})
    R(S, f"HS{k}_GATE", f"HS{k}_GATE_R", "10")
    C(S, f"HS{k}_GATE_R", "GND", f"{h['c_gate']*1e9:.0f}nF", )   # dV/dt: 22 uA / Cg
    part(ref, "LM25066I", "LM25066I", S,
         {15: vin, 14: sn, 16: f"HS{k}_UVLO", 17: f"HS{k}_OVLO", 5: "GND", 6: "GND", 9: f"HS{k}_TIMER",
          10: f"HS{k}_PWR", 8: "GND", 1: "GND", 2: "GND", 3: "GND" if ref == "U27" else f"HS{k}_VDD",
          13: f"HS{k}_GATE", 12: vout, 7: f"HS{k}_FB", 11: f"PG_{'SLOT' if ref == 'U27' else 'AUX'}",
          19: "PMBUS_DAT", 20: "PMBUS_CLK", 21: "PMBUS_ALERT_N", 4: f"HS{k}_VDD", 22: f"HS{k}_VREF",
          23: f"HS{k}_DIODE", 24: "GND", 18: "GND", "EP": "GND"})
    R(S, vin, f"HS{k}_UVLO", uv[0]); R(S, f"HS{k}_UVLO", f"HS{k}_OVLO", "1k"); R(S, f"HS{k}_OVLO", "GND", uv[1])
    C(S, f"HS{k}_TIMER", "GND", f"{h['c_timer']*1e9:.0f}nF")
    R(S, f"HS{k}_PWR", "GND", "34k")
    R(S, vout, f"HS{k}_FB", "82k"); R(S, f"HS{k}_FB", "GND", "10k")
    C(S, f"HS{k}_VDD", "GND", "1uF"); C(S, f"HS{k}_VREF", "GND", "1uF")
    part(f"Q{k}9", "NMOS", "MMBT3904 as diode (temp)", S, {1: f"HS{k}_DIODE", 2: "GND", 3: f"HS{k}_DIODE"})
# ORing on the aux path (blocks PLP back-feed into the PSU)
part("U42", "LM5050-1", "LM5050-1", S, {"IN": "P12V_AUX_HS", "VS": "P12V_AUX_HS", "OFF": "GND", "GATE": "OR42_GATE",
                                         "OUT": "P12V_AUX", "GND": "GND"})
for q in range(2):
    part(f"Q42{q}", "NMOS", "PSMN0R9-30YLD", S, {1: "OR42_GATE", 2: "P12V_AUX_HS", 3: "P12V_AUX"})
# PFAIL comparator on the input side of the ORing FET: 10.8 V falling
part("U44", "TLV3012", "TLV3012", S, {"IN+": "PFAIL_DIV", "IN-": "PFAIL_REF", "V+": "P3V3_MGMT", "OUT": "PFAIL_N",
                                       "REF": "PFAIL_REF", "GND": "GND"})
R(S, "P12V_AUX_HS", "PFAIL_DIV", "76.8k 0.1%"); R(S, "PFAIL_DIV", "GND", "10k 0.1%")
R(S, "PFAIL_N", "PFAIL_DIV", "1M"); R(S, "P3V3_MGMT", "PFAIL_N", "10k")
# management 3.3 V: buck from the backed aux bus, ORed with slot 3.3 V
part("U45", "TPS62933", "TPS62933", S, {"VIN": "P12V_AUX", "EN": "PG_AUX", "SS": "U45_SS", "FB": "U45_FB",
                                         "RT": "U45_RT", "SW": "U45_SW", "BST": "U45_BST", "PG": "PG_3V3",
                                         "GND": "GND"})
part("L45", "L", "4.7uH", S, {1: "U45_SW", 2: "P3V3_BUCK"})
C(S, "U45_BST", "U45_SW", "100nF"); C(S, "U45_SS", "GND", "22nF"); R(S, "U45_RT", "GND", "100k")
R(S, "P3V3_BUCK", "U45_FB", "100k"); R(S, "U45_FB", "GND", "22.1k")
C(S, "P12V_AUX", "GND", "2x 10uF 25V")
part("U47", "LM66100", "LM66100", S, {"VIN": "P3V3_BUCK", "CE": "GND", "VOUT": "P3V3_MGMT", "ST": "NC_ST1",
                                       "GND": "GND"})
part("U48", "LM66100", "LM66100", S, {"VIN": "+3V3_SLOT", "CE": "GND", "VOUT": "P3V3_MGMT", "ST": "NC_ST2",
                                       "GND": "GND"})
bank(S, "P3V3_MGMT", T.CAPS["P3V3_MGMT"], "P3V3_MGMT")
bank(S, "P3V3_BUCK", [dict(n=2, c=47e-6, k=1, esr=0, esl=0, where="vr")], "P3V3_BUCK")

# ------------------------------------------------------------------------------------------------ 02 PLP
S = "02_plp"
p = T.PLP
part("U29", "LTC3643", "LTC3643", S, {"4": "P12V_AUX", "5": "P12V_AUX", "24": "PLP_CLP", "6": "NC_PLP_GATE",
                                       "7": "PLP_RUN", "13": "PLP_PFI", "8": "PLP_FBSYS", "9": "PLP_FBCAP",
                                       "10": "PLP_ITH", "21": "PLP_ILIM", "3": "PLP_BANK", "18": "PLP_SW",
                                       "19": "PLP_SW", "20": "PLP_SW", "15": "PLP_BOOST", "16": "PLP_INDIS",
                                       "17": "PLP_INDIS", "14": "PLP_INTVCC", "11": "PLP_CAPGD", "12": "PLP_PFO",
                                       "1": "GND", "2": "GND", "25": "GND"})
R(S, "P12V_AUX", "PLP_CLP", "50m 1%")    # 50 mV / 50 mOhm = 1 A input limit
part("L29", "L", "4.7uH 5A", S, {1: "PLP_SW", 2: "PLP_INDIS"})
C(S, "PLP_BOOST", "PLP_SW", "100nF"); C(S, "PLP_INTVCC", "GND", "4.7uF"); C(S, "PLP_ITH", "GND", "470pF")
R(S, "PLP_BANK", "PLP_FBCAP", "487k"); R(S, "PLP_FBCAP", "GND", "10k")      # 0.6 V x (1 + 487/10) = 29.8 V
R(S, "P12V_AUX", "PLP_PFI", "102k"); R(S, "PLP_PFI", "GND", "10k")          # PFI 1.0 V at 11.2 V
R(S, "PLP_ILIM", "GND", "24.9k"); R(S, "P3V3_MGMT", "PLP_CAPGD", "10k")
R(S, "PLP_RUN", "PFAIL_N", "0 (charger off on power fail)"); R(S, "PLP_FBSYS", "GND", "10k")
for i in range(p["n_caps"]):
    C(S, "PLP_BANK", "GND", "470uF 35V polymer", s="CPOL")
R(S, "PLP_BANK", "GND", "100k")                                              # bleed
part("U46", "LM5146", "LM5146", S, {20: "PLP_BANK", 1: "PLP_BK_EN", 2: "PLP_BK_RT", 3: "PLP_BK_SS",
                                     4: "PLP_BK_COMP", 5: "PLP_BK_FB", 8: "GND", 11: "PLP_BK_ILIM",
                                     7: "NC_PLP_SYNCOUT", 18: "PLP_BK_HO", 19: "PLP_BK_SW", 17: "PLP_BK_BST",
                                     13: "PLP_BK_LO", 14: "PLP_BK_VCC", 10: "PLP_BK_PG", 12: "GND", 6: "GND",
                                     15: "GND", 9: "NC_U46_9", 16: "NC_U46_16"})
part("Q460", "NMOS", "BSC093N04LS (40 V)", S, {1: "PLP_BK_HO", 2: "PLP_BK_SW", 3: "PLP_BANK"})
part("Q461", "NMOS", "BSC093N04LS (40 V)", S, {1: "PLP_BK_LO", 2: "GND", 3: "PLP_BK_SW"})
part("L46", "L", "3.3uH 20A", S, {1: "PLP_BK_SW", 2: "P12V_AUX"})
C(S, "PLP_BK_BST", "PLP_BK_SW", "100nF"); C(S, "PLP_BK_VCC", "GND", "1uF"); C(S, "PLP_BK_SS", "GND", "2.2nF")
R(S, "PLP_BK_RT", "GND", "24.9k"); R(S, "PLP_BK_ILIM", "PLP_BK_SW", "1.5k")
R(S, "P12V_AUX", "PLP_BK_FB", "118k"); R(S, "PLP_BK_FB", "GND", "10k")      # 0.8 V x 12.8 = 10.24 V
C(S, "PLP_BK_COMP", "PLP_BK_CZ", "4.7nF"); R(S, "PLP_BK_CZ", "PLP_BK_FB", "10k")
R(S, "PLP_BANK", "PLP_BK_EN", "200k"); R(S, "PLP_BK_EN", "PLP_ARM_N", "10k")
part("Q462", "NMOS", "2N7002", S, {1: "PLP_ARM_N", 2: "GND", 3: "PLP_BK_EN"})
part("U43", "TLV3012", "TLV3012 (arm inverter)", S, {"IN+": "PLP_ARM_REF", "IN-": "PLP_ARM", "V+": "P3V3_MGMT",
                                                     "OUT": "PLP_ARM_N", "REF": "PLP_ARM_REF", "GND": "GND"})
C(S, "PLP_BANK", "GND", "4x 4.7uF 50V")

# ------------------------------------------------------------------------------------------------ 03 mgmt
S = "03_mgmt"
mons = ["P12V_SLOT_DIV", "P12V_AUX_DIV", "PLP_BANK_DIV", "P3V3_MGMT", "P0V8_SW", "P1V8_SW"] + \
       [f"{r}_S{s}" for s in range(T.N_SLICES) for r in T.SLICE_RAILS]
conn = {"V33D": "P3V3_MGMT", "V33A": "P3V3_MGMT", "PMBUS_CLK": "PMBUS_CLK", "PMBUS_DATA": "PMBUS_DAT",
        "PMBUS_ALERT": "PMBUS_ALERT_N", "PMBUS_CNTRL": "NC_SEQ_CNTRL", "GND": "GND",
        "GPIO_HS_EN": "NC_HS_EN", "GPIO_PLP_ARM": "PLP_ARM", "GPIO_FAULT": "SEQ_FAULT_N", "GPIO_PFAIL": "PFAIL_N"}
for i, m in enumerate(mons[:30]):
    conn[f"MON{i+1}"] = m
en_list = ["EN_P0V8_SW", "EN_P1V8_SW"] + [f"EN_{g}_S{s}" for s in range(T.N_SLICES) for g in T.GROUP_ORDER]
for i in range(24):
    conn[f"GPIO_EN{i+1}"] = en_list[i] if i < len(en_list) else f"NC_U26_EN{i+1}"
pgs = ["PG_SLOT", "PG_AUX", "PG_3V3", "PG_P0V8_SW", "PG_P1V8_SW", "PLP_PFO", "PLP_BK_PG"] + \
      [f"PG_{r}_S{s}" for s in range(T.N_SLICES) for r in T.SLICE_RAILS]
for i in range(31):
    conn[f"GPI{i+1}"] = pgs[i] if i < len(pgs) else f"NC_U26_GPI{i+1}"
part("U26", "UCD90320", "UCD90320", S, conn)
R(S, "PLP_BANK", "PLP_BANK_DIV", "120k"); R(S, "PLP_BANK_DIV", "GND", "10k")
for b in ("P12V_SLOT", "P12V_AUX"):
    R(S, b, f"{b}_DIV", "39k 0.1%"); R(S, f"{b}_DIV", "GND", "10k 0.1%")
R(S, "P3V3_MGMT", "MCU_NRST", "10k"); C(S, "MCU_NRST", "GND", "100nF")
part("U32", "MCU", "STM32H563", S, {"VDD": "P3V3_MGMT", "VBAT": "P3V3_MGMT", "NRST": "MCU_NRST", "SWD": "MCU_SWD",
                                     "UART_DBG": "MCU_UART", "SMB_SCL": "SMB_HOST_CLK", "SMB_SDA": "SMB_HOST_DAT",
                                     "PMB_SCL": "PMBUS_CLK", "PMB_SDA": "PMBUS_DAT", "ETH_RMII": "MCU_RMII",
                                     "HSE_CLK": "CLK_MCU", "PFAIL_IRQ": "PFAIL_N",
                                     "FPGA_nCONFIG[3:0]": "FPGA_NCONFIG", "FPGA_CONF_DONE[3:0]": "FPGA_CONF_DONE",
                                     "PFAIL_N_OUT": "PFAIL_N_FPGA", "LED[4:0]": "MGMT_LED",
                                     "AUX_SENSE0": "AUX_SENSE0", "AUX_SENSE1": "AUX_SENSE1",
                                     "AUX_CBL_PRES_N": "AUX_CBL_PRES_N", "AUX_STABLE": "AUX_PWR_STABLE", "GND": "GND"})
part("U31", "SI5332", "Si5332", S, {"VDD": "P3V3_MGMT", "VDDO": "P3V3_MGMT", "XA": "XTAL_A", "XB": "XTAL_B",
                                     "SCL": "PMBUS_CLK", "SDA": "PMBUS_DAT", "OE_N": "GND",
                                     "CLK_PCIE_SW": "CLK_SW_100M",
                                     "CLK_FPGA[3:0]": "CLK_FPGA_OSC", "CLK_DDR_REF[3:0]": "CLK_DDR_REF",
                                     "CLK_MCU": "CLK_MCU", "GND": "GND"})
part("U30", "REFBUF", "9DBL0855 class", S, {"VDD": "P3V3_MGMT", "CLK_IN_P": "PCIE_REFCLK_P", "CLK_IN_N": "PCIE_REFCLK_N", "OE_N": "GND",
                                              "REFCLK_SLICE[3:0]": "REFCLK_SLICE", "REFCLK_MCIO[1:0]": "REFCLK_MCIO",
                                              "GND": "GND"})
part("U40", "FT4232H", "FT4232H", S, {"VCC": "P3V3_MGMT", "USB_DP_DM": "USB_DBG", "JTAG": "JTAG_CHAIN",
                                       "UART_MCU": "MCU_UART", "UART_FPGA": "FPGA_UART", "I2C_SCL": "PMBUS_CLK",
                                       "I2C_SDA": "PMBUS_DAT",
                                       "GND": "GND"})
part("U41", "EEPROM", "24AA02 FRU", S, {"VCC": "+3V3_AUX_SLOT", "SCL": "SMB_HOST_CLK", "SDA": "SMB_HOST_DAT", "WP": "GND",
                                         "A[2:0]": "GND", "GND": "GND"})
part("J11", "CONN", "RJ45 1GbE mgmt", S, {"P": "MCU_RMII", "N": "GND"})
part("J12", "CONN", "USB-C debug", S, {"P": "USB_DBG", "N": "GND"})
part("J22", "HDR", "Debug header 2x10", S, {"JTAG": "JTAG_CHAIN", "SWD": "MCU_SWD", "UART": "MCU_UART", "GND": "GND"})
part("D10", "LED", "LED x5", S, {1: "MGMT_LED", 2: "P3V3_MGMT"})
part("Y31", "C", "48 MHz XTAL", S, {1: "XTAL_A", 2: "XTAL_B"})
R(S, "P3V3_MGMT", "PMBUS_CLK", "2.2k"); R(S, "P3V3_MGMT", "PMBUS_DAT", "2.2k")
R(S, "P3V3_MGMT", "PMBUS_ALERT_N", "10k")

# ------------------------------------------------------------------------------------------------ 04 switch
S = "04_switch"
part("U1", "PEX89072", "PEX89072", S, {"VDD_CORE": "P0V8_SW", "VDD_SENSE": "P0V8_SW_SNS", "VDD18": "P1V8_SW",
                                        "VDD_ANA": "P0V8_SW_ANA", "PERST_N": "PERST_N", "REFCLK": "CLK_SW_100M",
                                        "SMB_SCL": "SMB_HOST_CLK", "SMB_SDA": "SMB_HOST_DAT", "SPI_EEPROM": "SW_SPI", "JTAG": "JTAG_CHAIN",
                                        "UP_TX[15:0]": "PCIE_UP_TX", "UP_RX[15:0]": "PCIE_UP_RX",
                                        **{f"DN{s}_TX[3:0]": f"PCIE_S{s}_DN_TX" for s in range(4)},
                                        **{f"DN{s}_RX[3:0]": f"PCIE_S{s}_DN_RX" for s in range(4)},
                                        "MCIO_A_TX[7:0]": "MCIO_A_TX", "MCIO_A_RX[7:0]": "MCIO_A_RX",
                                        "MCIO_B_TX[7:0]": "MCIO_B_TX", "MCIO_B_RX[7:0]": "MCIO_B_RX",
                                        "PERST_DN[5:0]": "PERST_DN", "GND": "GND"})
part("FB1", "L", "BLM31 ferrite", S, {1: "P0V8_SW", 2: "P0V8_SW_ANA"})
part("CB900", "CBANK", "16x 220nF 0201 (TX AC)", S, {1: "PCIE_UP_TX", 2: "PCIE_UP_TX_AC"}, Qty="16")
part("U33", "SPIMEM", "SPI flash (switch config)", S, {"VCC": "P1V8_SW", "SPI": "SW_SPI", "GND": "GND"})
for j, x in (("J20", "A"), ("J21", "B")):
    part(j, "MCIO", f"MCIO 8i ({x})", S, {"TX": f"MCIO_{x}_TX", "RX": f"MCIO_{x}_RX", "REFCLK": "REFCLK_MCIO",
                                         "SIDEBAND": "PERST_DN", "GND": "GND"})
C(S, "P12V_SLOT", "GND", "6x 22uF 25V + 100uF 16V polymer")


def tps546(sheet, ref, vin, out, sense_p, sense_n, en, pg, rail, lval, msel1, msel2, vsel, adr):
    part(ref, "TPS546D24A", "TPS546D24A", sheet,
         {"21": vin, "26": vin, "27": en, "28": f"{ref}_VDD5", "4": f"{ref}_BP1V5", "29": f"{ref}_MSEL2",
          "30": f"{ref}_VSEL", "31": f"{ref}_ADRSEL", "32": f"{ref}_MSEL1", "38": f"NC_{ref}_SYNC", "35": f"NC_{ref}_VSHARE",
          "8": f"{ref}_SW", "7": f"{ref}_BOOT", "33": sense_p, "34": sense_n, "1": pg,
          "2": "PMBUS_DAT" if rail == "P0V8_SW" else f"{rail}_PMB_DAT",
          "3": "PMBUS_CLK" if rail == "P0V8_SW" else f"{rail}_PMB_CLK", "6": "PMBUS_ALERT_N", "39": f"NC_{ref}_BCXC",
          "40": f"NC_{ref}_BCXD", "5": "GND", "37": "GND", "9": "GND", "36": f"NC_{ref}"})
    part(f"L{ref[2:]}" if ref != "VR42" else "L42", "L", lval, sheet, {1: f"{ref}_SW", 2: out})
    C(sheet, f"{ref}_BOOT", f"{ref}_SW", "100nF"); C(sheet, f"{ref}_VDD5", "GND", "4.7uF")
    C(sheet, f"{ref}_BP1V5", "GND", "1uF")
    R(sheet, f"{ref}_MSEL1", "GND", msel1); R(sheet, f"{ref}_MSEL2", "GND", msel2)
    R(sheet, f"{ref}_VSEL", "GND", vsel); R(sheet, f"{ref}_ADRSEL", "GND", adr)


tps546(S, "VR40", "P12V_SLOT", "P0V8_SW", "P0V8_SW_SNS", "GND", "EN_P0V8_SW", "PG_P0V8_SW", "P0V8_SW", "0.22uH",
       "MSEL1: 650 kHz", "MSEL2: 1 ms", "VSEL: 0.8 V", "ADR 0x20")
# rev B: second, stacked phase for the 25 A switch core (halves the heat density of VR40). VR40 is the loop
# master; VR42 is the slave (GOSNS/SLAVE to BP1V5), sharing VSHARE, the back-channel (BCX) and SYNC.
tps546(S, "VR42", "P12V_SLOT", "P0V8_SW", "P0V8_SW_SNS", "VR42_BP1V5", "EN_P0V8_SW", "PG_P0V8_SW", "P0V8_SW",
       "0.22uH", "MSEL1: 650 kHz, stack 2", "MSEL2: 1 ms", "VSEL: 0.8 V", "ADR 0x21")
for p_ in PARTS:
    if p_["ref"] in ("VR40", "VR42"):
        p_["conn"].update({"35": "VR40_VSHARE", "39": "VR40_BCX_CLK", "40": "VR40_BCX_DAT", "38": "VR40_SYNC"})
bank(S, "P0V8_SW", T.CAPS["P0V8_SW"], "P0V8_SW")
part("VR41", "TPS62933", "TPS62933", S, {"VIN": "P12V_SLOT", "EN": "EN_P1V8_SW", "SS": "VR41_SS", "FB": "VR41_FB",
                                          "RT": "VR41_RT", "SW": "VR41_SW", "BST": "VR41_BST", "PG": "PG_P1V8_SW",
                                          "GND": "GND"})
part("L41", "L", "2.2uH", S, {1: "VR41_SW", 2: "P1V8_SW"})
R(S, "P1V8_SW", "VR41_FB", "100k"); R(S, "VR41_FB", "GND", "49.9k"); C(S, "VR41_BST", "VR41_SW", "100nF")
C(S, "VR41_SS", "GND", "22nF"); R(S, "VR41_RT", "GND", "33k")
bank(S, "P1V8_SW", T.CAPS["P1V8_SW"], "P1V8_SW")

# ------------------------------------------------------------------------------------------------ slices
LTM_CH = {}   # (slice, reg) -> {ch: rail}
for rail, sp in T.SLICE_RAILS.items():
    LTM_CH.setdefault(sp["reg"], {})[sp["ch"]] = rail

for s in range(T.N_SLICES):
    S = f"1{s}_slice{s}"
    n = lambda r: f"{r}_S{s}"            # noqa: E731
    bus = "P12V_AUX"
    gen = {g: f"EN_{g}_S{s}" for g in T.GROUP_ORDER}
    # core VRM: SmartVID PMBus from the FPGA SDM (its own bus per slice), remote sense at the VCCL sense balls
    tps546(S, f"VR{s}0", bus, n("VCCL"), f"VCCL_SNS_P_S{s}", f"VCCL_SNS_N_S{s}", gen["G1"], f"PG_VCCL_S{s}",
           f"SDM_S{s}", "0.22uH", "MSEL1: 650 kHz", "MSEL2: 1 ms", "VSEL: 0.8 V (SmartVID)", f"ADR 0x4{s}")
    bank(S, n("VCCL"), T.CAPS["VCCL"], n("VCCL"))
    C(S, bus, "GND", "6x 22uF 25V + 100uF 16V polymer")
    for reg in ("VR{s}1", "VR{s}2"):
        ref = reg.format(s=s)
        ch = LTM_CH[reg]
        r0, r1 = ch[0], ch[1]
        grp0, grp1 = T.SLICE_RAILS[r0]["grp"], T.SLICE_RAILS[r1]["grp"]
        part(ref, "LTM4686", "LTM4686", S,
             {"VIN0": bus, "VIN1": bus, "SVIN": bus, "RUN0": gen[grp0], "RUN1": gen[grp1], "SDA": "PMBUS_DAT",
              "SCL": "PMBUS_CLK", "ALERT": "PMBUS_ALERT_N", "ASEL": f"{ref}_ASEL", "VOUT0_CFG": f"{ref}_V0CFG",
              "VOUT1_CFG": f"{ref}_V1CFG", "FSWPH_CFG": f"{ref}_FCFG", "SHARE_CLK": "SHARE_CLK", "SYNC": "SYNC_500K",
              "VOUT0": n(r0), "VOUT1": n(r1), "VOSNS0+": n(r0) + "_SNS", "VOSNS0-": "GND", "VOSNS1": n(r1) + "_SNS",
              "PGOOD0": f"PG_{n(r0)}", "PGOOD1": f"PG_{n(r1)}", "FAULT0": "SEQ_FAULT_N", "FAULT1": "SEQ_FAULT_N",
              "INTVCC": f"{ref}_INTVCC", "GND": "GND"})
        for cfg, val in (("ASEL", f"addr 0x5{s}"), ("V0CFG", f"{T.SLICE_RAILS[r0]['v']} V"),
                         ("V1CFG", f"{T.SLICE_RAILS[r1]['v']} V"), ("FCFG", "500 kHz, 0/180")):
            R(S, f"{ref}_{cfg}" if cfg != "ASEL" else f"{ref}_ASEL", "GND", val)
        C(S, f"{ref}_INTVCC", "GND", "4.7uF")
        C(S, bus, "GND", "4x 22uF 25V + 47uF polymer")
        for r in (r0, r1):
            R(S, n(r), n(r) + "_SNS", "0 (sense tap at the far load)")
            bank(S, n(r), T.CAPS[r], n(r))
    ref = f"VR{s}3"
    part(ref, "TPS62933", "TPS62933", S, {"VIN": bus, "EN": gen["G2A"], "SS": f"{ref}_SS", "FB": f"{ref}_FB",
                                           "RT": f"{ref}_RT", "SW": f"{ref}_SW", "BST": f"{ref}_BST",
                                           "PG": f"PG_{n('P1V8')}", "GND": "GND"})
    part(f"L{s}3", "L", "2.2uH", S, {1: f"{ref}_SW", 2: n("P1V8")})
    R(S, n("P1V8"), f"{ref}_FB", "100k"); R(S, f"{ref}_FB", "GND", "49.9k"); C(S, f"{ref}_BST", f"{ref}_SW", "100nF")
    C(S, f"{ref}_SS", "GND", "22nF"); R(S, f"{ref}_RT", "GND", "33k")
    bank(S, n("P1V8"), T.CAPS["P1V8"], n("P1V8"))
    # FPGA
    part(f"U{s+2}", "AGILEX5", "A5EC065A B32A (speed grade TBD)", S, {
        "VCC": n("VCCL"), "VCCP": n("VCCL"), "VCCL_SDM": n("VCCL"), "VCC_IO_SDM": n("VCCL"), "VCCL_ADC_SDM": n("VCCL"),
        "VCCL_SENSE_P": f"VCCL_SNS_P_S{s}", "VCCL_SENSE_N": f"VCCL_SNS_N_S{s}", "VCCH_SDM": n("P1V0"),
        "VCC_HSSI": n("P1V0"), "VCCERT_GTS": n("P1V0"), "VCCPT": n("P1V8"), "VCCEHT_GTS": n("P1V8"),
        "VCCIO_SDM": n("P1V8"), "VCCADC": n("P1V8"), "VCCPLL_SDM": n("P1V8"), "VCCFUSEWR_SDM": n("P1V8"),
        "VCCIO_PIO_NAND": n("P1V2"), "VCCIO_PIO_DDR": n("P1V1"), "VCCRCORE": n("P1V2"), "VCCIO_HVIO": n("P1V8"),
        "VCCBAT": "GND", "GND": "GND", "GTS_TX[3:0]": f"PCIE_S{s}_DN_RX", "GTS_RX[3:0]": f"PCIE_S{s}_DN_TX",
        "GTS_REFCLK": "REFCLK_SLICE", "EXP_TX[3:0]": f"EXP_S{s}_TX", "EXP_RX[3:0]": f"EXP_S{s}_RX",
        "PERST_N": "PERST_DN", "PFAIL_N": "PFAIL_N_FPGA", "OSC_CLK": "CLK_FPGA_OSC", "DDR_REFCLK": "CLK_DDR_REF",
        "SDM_PMBUS_SCL": f"SDM_S{s}_PMB_CLK", "SDM_PMBUS_SDA": f"SDM_S{s}_PMB_DAT", "AS_QSPI": f"QSPI_S{s}", "nCONFIG": "FPGA_NCONFIG", "nSTATUS": f"NSTATUS_S{s}",
        "CONF_DONE": "FPGA_CONF_DONE", "JTAG": "JTAG_CHAIN", "UART": "FPGA_UART",
        **{f"DDR{d}": f"DDR_S{s}_D{d}" for d in range(3)}, **{f"NAND_CH{c}": f"NAND_S{s}_CH{c}" for c in range(12)},
        "TEMPDIODE": f"TD_S{s}", "LED": f"LED_S{s}"})
    R(S, f"SDM_S{s}_PMB_DAT", n("P1V8"), "2.2k"); R(S, f"SDM_S{s}_PMB_CLK", n("P1V8"), "2.2k")
    R(S, n("P1V8"), f"NSTATUS_S{s}", "10k")
    for d in range(3):   # x32 + ECC: d0, d1 data, d2 ECC (Agilex 5 E-Series Group A limit)
        part(f"U{6+s*5+d}", "DDR5_X16", "DDR5 32Gb x16" + (" (ECC)" if d == 2 else ""), S, {
            "VDD": n("P1V1"), "VDDQ": n("P1V1"), "VPP": n("P1V8"), "ZQ": f"ZQ_S{s}_D{d}", "IF": f"DDR_S{s}_D{d}",
            "VSS": "GND"})
        R(S, f"ZQ_S{s}_D{d}", "GND", "240 1%")
    for k in range(6):
        nref = f"N{s*6+k}"
        part(nref, "NAND16", "TLC NAND 16-die (vendor TBD)", S, {
            "VCC": n("P2V5"), "VCCQ": n("P1V2"), "VPP": "GND", "CH_A": f"NAND_S{s}_CH{2*k}",
            "CH_B": f"NAND_S{s}_CH{2*k+1}", "WP_N": n("P1V2"), "ZQ": f"NZQ_{nref}", "VREFQ": f"VREFQ_S{s}",
            "VSS": "GND"})
        R(S, f"NZQ_{nref}", "GND", "300 1%")
    R(S, n("P1V2"), f"VREFQ_S{s}", "1k 1%"); R(S, f"VREFQ_S{s}", "GND", "1k 1%")
    part(f"U5{s}", "QSPI", "MT25QU01G 1.8 V", S, {"VCC": n("P1V8"), "IF": f"QSPI_S{s}", "GND": "GND"})
    part(f"U5{s+4}", "TEMP", "TMP464 (FPGA diode + local)", S, {"VCC": "P3V3_MGMT", "SCL": "PMBUS_CLK",
                                                                 "SDA": "PMBUS_DAT", "ALERT": "PMBUS_ALERT_N",
                                                                 "DXP": f"TD_S{s}", "DXN": "GND", "GND": "GND"})
    part(f"J3{s}", "MCIO", "MCIO 4i expansion", S, {"TX": f"EXP_S{s}_TX", "RX": f"EXP_S{s}_RX",
                                                   "REFCLK": "REFCLK_SLICE", "SIDEBAND": "PERST_DN", "GND": "GND"})
    part(f"D3{s}", "LED", "LED", S, {1: f"LED_S{s}", 2: n("P1V8")})


# ------------------------------------------------------------------------------------------------ checks
def check():
    errs, warns = [], []
    refs = collections.Counter(p["ref"] for p in PARTS)
    errs += [f"duplicate ref {r}" for r, c in refs.items() if c > 1]
    net_pins = collections.defaultdict(list)
    for p in PARTS:
        pins = SYM[p["sym"]]["pins"]
        for num, nm, side, et in pins:
            net = p["conn"].get(num)
            if net is None:
                if et != "no_connect":
                    errs.append(f"{p['ref']} pin {num} ({nm}) unconnected")
                continue
            net_pins[net].append((p["ref"], num, et))
    for net, pins in net_pins.items():
        if len(pins) == 1 and not net.startswith("NC_"):
            warns.append(f"single-pin net {net}: {pins[0][0]}.{pins[0][1]}")
    # every rail net must have a driver (power_out pin, regulator output via inductor/connector)
    return errs, warns, net_pins


def main(argv):
    errs, warns, nets = check()
    sheets = collections.Counter(p["sheet"] for p in PARTS)
    print(f"{len(PARTS)} parts, {len(SYM)} symbols, {len(nets)} nets; per sheet: {dict(sheets)}")
    print(f"{len(errs)} errors, {len(warns)} single-pin nets")
    for e in errs[:20]:
        print("ERROR", e)
    for w in warns[:200]:
        print("warn ", w)
    if "--json" in argv:
        out = pathlib.Path(argv[argv.index("--json") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(dict(sheets=SHEETS, symbols=SYM, parts=PARTS), indent=1))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
