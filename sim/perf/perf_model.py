"""Full-geometry throughput model for the flash card, stages 0-3 (P2).

Each stage's sequential read, sequential write and 4 KiB random-read rate is the
minimum of the limits below, evaluated at low / typical / high assumptions.
Numbers measured in this repo's RTL simulation are used where we have them;
NAND array timings are placeholders until the vendor datasheet (NDA, SC5).

    python3 sim/perf/perf_model.py            # markdown report to stdout
"""

KIB = 1024
GB = 1e9

# ---------------- geometry (S1, S3, P0.1) ----------------
FPGAS = 4
CH_PER_FPGA = 12
DIES_PER_CH = 8                       # 4 CE x 2 LUN
DIES = FPGAS * CH_PER_FPGA * DIES_PER_CH   # 384
PAGE = 16 * KIB
PLANES = 2                            # S3 v1: multi-plane; newer TLC has 4-6

# ---------------- measured in RTL simulation ----------------
SCHED_BUS_UTIL = 0.96                 # lun_sched: 8 dies keep the channel 96% busy
OP_OVERHEAD_S = 1.0e-6                # cmd + addr + tWHR + status per page op (sequencer microcode, NV-DDR timing)

# ---------------- NAND array (placeholders until the datasheet) ----------------
T_R = {"low": 75e-6, "typ": 55e-6, "high": 40e-6}              # page read time
DIE_PROG_BPS = {"low": 35e6, "typ": 60e6, "high": 120e6}       # sustained TLC program per die, all planes
# Random reads, measured in test_lun_sched_ampi at queue depth 128 (steady state):
# independent plane reads keep 0.95 of planes/tR busy when the bus is not the limit;
# one read per die keeps 0.94-0.98 of dies/tR. Each independent-plane read also costs
# one 78h status poll on the bus.
AMPI_EFF, SERIAL_EFF = 0.95, 0.94
# Channel time per random read besides its data (issue command + row, 78h poll, 06h/E0h
# column change, tWHR), measured in test_lun_sched_ampi::ampi_512_fast_cmd with NV-DDR
# command/address cycles of 20 ns and tWHR 80 ns: 0.54 us (0.82 us at SDR-speed commands).
RAND_OVERHEAD_S = 0.54e-6
PLANES_RAND = {"low": 2, "typ": 4, "high": 6}                   # independent planes in the NAND chosen

# ---------------- links (P0.1 section 2, P0.3) ----------------
GEN4_X4 = 7.4 * GB                    # practical, per FPGA
GEN5_X16 = {"low": 55 * GB, "typ": 56 * GB, "high": 57 * GB}
GEN6_X16 = {"low": 112 * GB, "typ": 113.5 * GB, "high": 115 * GB}

# LDPC decode in the FPGA (S3): sized to keep up with the FPGA's own link; SoC sized for 2x.
STAGES = [
    dict(name="0", what="4 x Agilex 5, Gen4 x4 each", mts={"low": 800, "typ": 1000, "high": 1200},
         fpga_link=GEN4_X4, host=GEN5_X16, ecc_per_fpga=8.1 * GB),
    dict(name="1", what="same board, 2 x Gen4 x4 per FPGA", mts={"low": 1200, "typ": 1400, "high": 1600},
         fpga_link=2 * GEN4_X4, host=GEN5_X16, ecc_per_fpga=16.2 * GB),
    dict(name="2", what="rev B: Versal Premium Gen 2, Gen6 switch", mts={"low": 1600, "typ": 2000, "high": 2400},
         fpga_link=32 * GB, host=GEN6_X16, ecc_per_fpga=28 * GB),
    dict(name="3 (48 ch)", what="SoC, single controller, 48 channels (before Dec 22)", mts={"low": 2400, "typ": 3200, "high": 3600},
         fpga_link=None, host=GEN6_X16, ecc_per_fpga=None, ecc_total=240 * GB),
    # Dec 22 decision: production chip with 64 channels x 8 dies (512 dies, 64 TB usable at 1 Tb dies).
    # Same host link; the NAND interface can run slower for the same throughput, and the NAND power
    # spreads over 32 packages instead of 24.
    dict(name="3", what="SoC, single controller, 64 channels, 512 dies", mts={"low": 1800, "typ": 2400, "high": 3200},
         fpga_link=None, host=GEN6_X16, ecc_per_fpga=None, ecc_total=240 * GB, channels=64, dies=512),
]


def channel_bps(mts):
    """Usable bytes/s of one NAND channel for 16 KiB page transfers."""
    xfer = PAGE / (mts * 1e6)                           # 8-bit DDR bus: one byte per transfer
    return PAGE / (xfer + OP_OVERHEAD_S) * SCHED_BUS_UTIL


def evaluate(st, case):
    ch = st.get("channels", FPGAS * CH_PER_FPGA)
    dies = st.get("dies", DIES)
    bus = ch * channel_bps(st["mts"][case])
    host = st["host"][case]
    links = FPGAS * st["fpga_link"] if st["fpga_link"] else float("inf")
    ecc = FPGAS * st["ecc_per_fpga"] if st.get("ecc_per_fpga") else st.get("ecc_total", float("inf"))
    array_rd = dies * PLANES * PAGE / T_R[case]
    array_wr = dies * DIE_PROG_BPS[case]
    rd = {"host link": host, "FPGA links": links, "NAND bus": bus, "NAND array": array_rd, "LDPC": ecc}
    wr = {"host link": host, "FPGA links": links, "NAND bus": bus, "NAND program": array_wr}
    # 4 KiB random read: array slots, channel ops (4 KiB xfer + overhead), link
    x4k = 4 * KIB / (st["mts"][case] * 1e6) + RAND_OVERHEAD_S
    iops = {"host link": host / (4 * KIB), "FPGA links": links / (4 * KIB),
            "NAND bus": ch * SCHED_BUS_UTIL / x4k,
            "NAND array": dies / T_R[case] * max(SERIAL_EFF, PLANES_RAND[case] * AMPI_EFF)}
    pick = lambda d: min(d.items(), key=lambda kv: kv[1])
    return pick(rd), pick(wr), pick(iops), rd, wr


def report():
    out = []
    out.append("| Stage | Hardware | NAND MT/s | Seq read GB/s | bound by | Seq write GB/s | bound by | 4K rand read MIOPS | bound by |")
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for st in STAGES:
        cells = {}
        for case in ("low", "typ", "high"):
            cells[case] = evaluate(st, case)
        def rng(i, scale):
            v = [cells[c][i][1] / scale for c in ("low", "typ", "high")]
            return f"{v[0]:.0f} / **{v[1]:.0f}** / {v[2]:.0f}" if scale == GB else f"{v[0]:.1f} / **{v[1]:.1f}** / {v[2]:.1f}"
        def bound(i):
            names = []
            for c in ("low", "typ", "high"):
                n = cells[c][i][0]
                if n not in names:
                    names.append(n)
            return ", ".join(names)
        m = st["mts"]
        out.append(f"| {st['name']} | {st['what']} | {m['low']}-{m['high']} | {rng(0, GB)} | {bound(0)} | "
                   f"{rng(1, GB)} | {bound(1)} | {rng(2, 1e6)} | {bound(2)} |")
    return "\n".join(out)


def detail():
    out = ["| Stage | Case | Host link | FPGA links | NAND bus | NAND array read | NAND program | LDPC |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    f = lambda v: "-" if v == float("inf") else f"{v / GB:.0f}"
    for st in STAGES:
        for case in ("low", "typ", "high"):
            _, _, _, rd, wr = evaluate(st, case)
            out.append(f"| {st['name']} | {case} | {f(rd['host link'])} | {f(rd['FPGA links'])} | {f(rd['NAND bus'])} | "
                       f"{f(rd['NAND array'])} | {f(wr['NAND program'])} | {f(rd['LDPC'])} |")
    return "\n".join(out)


def write_dies_needed(target=16 * GB):
    return {c: target / DIE_PROG_BPS[c] for c in DIE_PROG_BPS}


def mts_for_iops(target, overhead_s):
    """NAND I/O speed at which 48 channels carry `target` random 4 KiB reads/s."""
    per_op = FPGAS * CH_PER_FPGA * SCHED_BUS_UTIL / target
    data_s = per_op - overhead_s
    return 4 * KIB / data_s / 1e6 if data_s > 0 else float("inf")


if __name__ == "__main__":
    print(report())
    print()
    print(detail())
    print()
    print("dies programming at once for 16 GB/s:", {k: round(v) for k, v in write_dies_needed().items()})
    for ovh in (0.82e-6, RAND_OVERHEAD_S, 0.4e-6):
        print(f"25M IOPS needs {mts_for_iops(25e6, ovh):.0f} MT/s at {ovh * 1e6:.1f} us per-read overhead")
    for mts in (800, 1200, 1600, 2400, 3600):
        print(f"channel at {mts} MT/s: {channel_bps(mts) / GB:.2f} GB/s usable")
