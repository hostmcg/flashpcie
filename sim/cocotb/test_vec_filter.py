"""cocotb tests for rtl/vec/vec_filter.sv (S6 F1) against a Python reference.

Random int32 / fp32 columns, random predicate sets (AND / OR of up to 4),
SELECT and BITMAP outputs, partial last beats, random input gaps and random
output backpressure. Also checks the counters and the line rate.
"""
import random
import struct

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles

LANES = 8
OFF, EQ, NE, LT, LE, GT, GE, RANGE = range(8)


def key(v, fp):                                    # same order-preserving key as the RTL
    if not fp:
        return v ^ 0x80000000
    return (~v & 0xFFFFFFFF) if v >> 31 else v ^ 0x80000000


def ref_hit(v, preds, use_or, fp):
    on = [(op, lo, hi) for op, lo, hi in preds if op != OFF]
    if not on:
        return False
    k = key(v, fp)
    res = []
    for op, lo, hi in on:
        a, b = key(lo, fp), key(hi, fp)
        res.append({EQ: k == a, NE: k != a, LT: k < a, LE: k <= a, GT: k > a, GE: k >= a,
                    RANGE: a <= k <= b}[op])
    return any(res) if use_or else all(res)


def f2u(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 2.5, units="ns").start())     # 400 MHz
    dut.in_valid.value = 0
    dut.out_ready.value = 1
    dut.start.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)


async def run_stream(dut, vals, preds, use_or, fp, mode, gap=0.0, stall=0.0, seed=0):
    rnd = random.Random(seed)
    preds = (preds + [(OFF, 0, 0)] * 4)[:4]
    dut.cfg_fp32.value, dut.cfg_mode.value, dut.cfg_or.value = fp, mode, use_or
    dut.cfg_op.value = sum(op << (3 * i) for i, (op, _, _) in enumerate(preds))
    dut.cfg_lo.value = sum(lo << (32 * i) for i, (_, lo, _) in enumerate(preds))
    dut.cfg_hi.value = sum(hi << (32 * i) for i, (_, _, hi) in enumerate(preds))
    dut.start.value = 1
    await RisingEdge(dut.clk)
    dut.start.value = 0

    beats = [vals[i:i + LANES] for i in range(0, len(vals), LANES)]
    out, done = [], False
    i, cycles = 0, 0

    async def present(i):
        b = beats[i]
        dut.in_valid.value = 1
        dut.in_data.value = sum(v << (32 * k) for k, v in enumerate(b))
        dut.in_count.value = len(b)
        dut.in_last.value = int(i == len(beats) - 1)

    while not done:
        if i < len(beats) and rnd.random() >= gap:
            await present(i)
        else:
            dut.in_valid.value = 0
        dut.out_ready.value = int(rnd.random() >= stall)
        await RisingEdge(dut.clk)
        cycles += 1
        if int(dut.in_valid.value) and int(dut.in_ready.value):
            i += 1
        if int(dut.out_valid.value) and int(dut.out_ready.value):
            word, n = int(dut.out_data.value), int(dut.out_count.value)
            out.append((word, n))
            done = bool(int(dut.out_last.value))
        assert cycles < 20 * len(beats) + 100, "stream hung"
    dut.in_valid.value = 0
    await RisingEdge(dut.clk)
    return out, cycles


def expect(vals, preds, use_or, fp):
    return [ref_hit(v, preds, use_or, fp) for v in vals]


def check(dut, out, vals, hits, mode):
    if mode == 0:
        got = []
        for word, n in out:
            got += [(word >> (32 * k)) & 0xFFFFFFFF for k in range(n)]
        want = [v for v, h in zip(vals, hits) if h]
        assert got == want, f"SELECT mismatch: {len(got)} vs {len(want)} records"
        assert all(n == LANES for _, n in out[:-1]), "only the last SELECT beat may be partial"
    else:
        bits = []
        for word, n in out:
            bits += [(word >> b) & 1 for b in range(LANES * 32)]
        assert bits[:len(vals)] == [int(h) for h in hits], "BITMAP mismatch"
        assert not any(bits[len(vals):]), "bits past the last record must be 0"
    assert int(dut.cnt_records.value) == len(vals), "record counter"
    assert int(dut.cnt_matches.value) == sum(hits), "match counter"


@cocotb.test()
async def int32_select_and_bitmap(dut):
    await setup(dut)
    rnd = random.Random(1)
    vals = [rnd.choice([rnd.getrandbits(32), rnd.randrange(-50, 50) & 0xFFFFFFFF]) for _ in range(1000)]
    m = lambda x: x & 0xFFFFFFFF
    cases = [
        ([(RANGE, m(-10), m(20))], 0),                       # -10 <= x <= 20
        ([(LT, m(-5), 0), (GT, m(30), 0)], 1),               # x < -5 OR x > 30
        ([(GE, m(0), 0), (NE, m(7), 0), (LE, m(40), 0)], 0), # 0 <= x <= 40 AND x != 7
        ([(EQ, m(3), 0)], 0),
        ([], 0),                                             # no predicate: nothing matches
    ]
    for n, (preds, use_or) in enumerate(cases):
        for mode in (0, 1):
            out, _ = await run_stream(dut, vals, preds, use_or, 0, mode, gap=0.2, stall=0.3, seed=n * 2 + mode)
            check(dut, out, vals, expect(vals, preds, use_or, 0), mode)


@cocotb.test()
async def fp32_ranges(dut):
    await setup(dut)
    rnd = random.Random(2)
    floats = [rnd.uniform(-1e3, 1e3) for _ in range(700)] + [0.0, -0.0, 1.5, -1.5, float("inf"), float("-inf")]
    vals = [f2u(x) for x in floats]
    for n, (preds, use_or) in enumerate([
            ([(RANGE, f2u(-1.5), f2u(1.5))], 0),
            ([(LT, f2u(-500.0), 0), (GE, f2u(900.0), 0)], 1),
            ([(GT, f2u(-0.0), 0)], 0)]):                     # +0.0 counts as > -0.0 (key order)
        for mode in (0, 1):
            out, _ = await run_stream(dut, vals, preds, use_or, 1, mode, gap=0.1, stall=0.2, seed=10 + n)
            check(dut, out, vals, expect(vals, preds, use_or, 1), mode)


@cocotb.test()
async def ragged_lengths(dut):
    """Every stream length 1..40: partial last beats, flush of leftovers."""
    await setup(dut)
    rnd = random.Random(3)
    for length in range(1, 41):
        vals = [rnd.randrange(100) for _ in range(length)]
        preds = [(LT, 50 ^ 0, 0)]
        for mode in (0, 1):
            out, _ = await run_stream(dut, vals, preds, 0, 0, mode, stall=0.3, seed=length * 3 + mode)
            check(dut, out, vals, expect(vals, preds, 0, 0), mode)


@cocotb.test()
async def line_rate(dut):
    """No gaps, no backpressure: one beat per clock = 12.8 GB/s at 400 MHz."""
    await setup(dut)
    rnd = random.Random(4)
    vals = [rnd.getrandbits(32) for _ in range(LANES * 512)]      # 16 KiB
    preds = [(RANGE, 0x40000000, 0xC0000000)]
    for mode in (0, 1):
        out, cycles = await run_stream(dut, vals, preds, 0, 0, mode, seed=40 + mode)
        check(dut, out, vals, expect(vals, preds, 0, 0), mode)
        beats = len(vals) // LANES
        assert cycles <= beats + 3, f"mode {mode}: {cycles} cycles for {beats} beats"
        gbs = len(vals) * 4 / (cycles * 2.5)
        dut._log.info(f"mode {'SELECT' if mode == 0 else 'BITMAP'}: 16 KiB in {cycles} cycles = {gbs:.1f} GB/s at 400 MHz")
