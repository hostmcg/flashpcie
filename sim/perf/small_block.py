"""512-byte random-read limits for Moonlight (NVIDIA Storage-Next / SCADA mode), stage 3 geometry (S16).

A small random read costs: one plane read on a die (tR), one channel slot (command overhead plus the
ECC codeword it must move), one LDPC decode, and host-link bytes. The IOPS limit is the smallest of
these. Two media modes: the TLC array as is, and an SLC-mode hot partition (one bit per cell, a third
of the capacity, much shorter tR, low raw bit error rate so small codewords are safe).

NAND timings are placeholders until the datasheet (SC5), as in perf_model.py.
    python3 sim/perf/small_block.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from perf_model import FPGAS, CH_PER_FPGA, DIES, SCHED_BUS_UTIL, AMPI_EFF, RAND_OVERHEAD_S  # noqa: E402

GB = 1e9
CH = FPGAS * CH_PER_FPGA                      # 48 channels
HOST_GEN6 = 113.5 * GB                        # practical Gen6 x16, perf_model
# Upstream bytes per 512 B read: data TLP (512 + ~24 header) + completion entry (16 + 24) + SQE fetch request (~24)
HOST_BYTES_PER_IO = 512 + 24 + 16 + 24 + 24

MEDIA = {
    # tR (s): low / typ / high case; planes read independently
    "TLC": dict(tr={"low": 75e-6, "typ": 55e-6, "high": 40e-6}, planes={"low": 2, "typ": 4, "high": 6}),
    "SLC partition": dict(tr={"low": 30e-6, "typ": 20e-6, "high": 12e-6}, planes={"low": 4, "typ": 4, "high": 6}),
}
CODEWORDS = {"4 KiB": 4096, "2 KiB": 2048, "1 KiB": 1024, "512 B": 512}
PARITY = 0.125                                # LDPC parity overhead on the channel (assumption)
NAND_IF = {"stage 3 typ (3,200 MT/s, 0.54 us)": (3200e6, RAND_OVERHEAD_S),
           "SoC target (4,800 MT/s, 0.40 us)": (4800e6, 0.40e-6)}


def limits(media, cw, nand_if, case="typ"):
    m = MEDIA[media]
    mts, ovh = NAND_IF[nand_if]
    array = DIES * m["planes"][case] * AMPI_EFF / m["tr"][case]
    chan = CH * SCHED_BUS_UTIL / (CODEWORDS[cw] * (1 + PARITY) / mts + ovh)
    host = HOST_GEN6 / HOST_BYTES_PER_IO
    d = {"NAND array": array, "NAND channels": chan, "host link": host}
    k = min(d, key=d.get)
    return k, d[k], d


def run():
    rows = []
    for media in MEDIA:
        for nif in NAND_IF:
            for cw in CODEWORDS:
                for case in ("low", "typ", "high"):
                    k, v, d = limits(media, cw, nif, case)
                    rows.append(dict(media=media, nand_if=nif, codeword=cw, case=case, miops=v / 1e6, bound=k,
                                     all={a: b / 1e6 for a, b in d.items()}))
    return rows


def report(rows):
    o = ["| Media | NAND interface | Codeword | 512 B MIOPS low / typ / high | Bound by (typ) |", "| --- | --- | --- | --- | --- |"]
    for media in MEDIA:
        for nif in NAND_IF:
            for cw in CODEWORDS:
                r = {x["case"]: x for x in rows if x["media"] == media and x["nand_if"] == nif and x["codeword"] == cw}
                o.append(f"| {media} | {nif} | {cw} | {r['low']['miops']:.0f} / **{r['typ']['miops']:.0f}** / "
                         f"{r['high']['miops']:.0f} | {r['typ']['bound']} |")
    o.append("")
    o.append(f"Host-link ceiling (Gen6 x16, {HOST_BYTES_PER_IO} B upstream per read): {HOST_GEN6 / HOST_BYTES_PER_IO / 1e6:.0f} M reads/s.")
    need = 100e6
    for nif, (mts, ovh) in NAND_IF.items():
        per = CH * SCHED_BUS_UTIL / need
        print_cw = per - ovh
        o.append(f"For 100 M reads/s at {nif}: channel time per read must be <= {per * 1e9:.0f} ns, "
                 f"leaving {max(print_cw, 0) * 1e9:.0f} ns for data (= {max(print_cw, 0) * mts / (1 + PARITY):.0f} B codeword).")
    ch_needed = need * (512 * (1 + PARITY) / 4800e6 + 0.40e-6) / SCHED_BUS_UTIL
    o.append(f"Channels needed for 100 M reads/s with 512 B codewords at the SoC target interface: {ch_needed:.0f}.")
    return "\n".join(o)


if __name__ == "__main__":
    rows = run()
    out = os.path.join(os.path.dirname(__file__), "..", "value", "results")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "small_block.json"), "w") as f:
        json.dump(rows, f, indent=1)
    print(report(rows))
