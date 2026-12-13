"""cocotb tests for rtl/vec/vec_fp8.sv (S6 F4, MXFP8 E4M3) against an exact reference.

The reference is independent of the RTL's bit tricks: it turns every code into
an exact Fraction, picks the nearest representable value from a sorted table of
all codes (ties to the even code), and applies the MX rules (shared scale
2^(floor(log2 amax) - 8), saturation at 448). Checks are bit-exact; the error
statistics show what FP8 KV-cache storage costs in accuracy.
"""
import bisect
import math
import random
import struct
from fractions import Fraction

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles

LANES, BLK = 16, 32


# ---------------- exact reference ----------------
def val16(c, bf):
    s = -1 if c >> 15 else 1
    if not bf:
        e, m = (c >> 10) & 0x1F, c & 0x3FF
        if e == 0x1F:
            return None
        return s * (Fraction(m, 1 << 24) if e == 0 else Fraction(1024 + m, 1 << 10) * Fraction(2) ** (e - 15))
    e, m = (c >> 7) & 0xFF, c & 0x7F
    if e == 0xFF:
        return None
    return s * (Fraction(m, 1) * Fraction(2) ** -133 if e == 0 else Fraction(128 + m, 128) * Fraction(2) ** (e - 127))


def val8(c):
    e, m = (c >> 3) & 0xF, c & 7
    v = Fraction(m, 8) * Fraction(2) ** -6 if e == 0 else Fraction(8 + m, 8) * Fraction(2) ** (e - 7)
    return -v if c >> 7 else v


E4M3_POS = [(val8(c), c) for c in range(0x7F)]            # 0 .. 448, codes 0x00..0x7E
F16_POS = [(val16(c, 0), c) for c in range(0x7C00)]        # finite positive FP16
BF16_POS = [(val16(c, 1), c) for c in range(0x7F80)]


def nearest(x, table, maxcode=None):
    """Code of the nearest table value to |x| (ties to even code), sign applied."""
    neg, a = x < 0, abs(x)
    vals = [v for v, _ in table]
    if a >= vals[-1]:
        c = table[-1][1]
    else:
        i = bisect.bisect_left(vals, a)
        if vals[i] == a:
            c = table[i][1]
        else:
            lo, hi = table[i - 1], table[i]
            d0, d1 = a - lo[0], hi[0] - a
            c = lo[1] if d0 < d1 or (d0 == d1 and lo[1] % 2 == 0) else hi[1]
    return c, neg


def floor_log2(a):                                         # exact, for a Fraction > 0
    e = a.numerator.bit_length() - a.denominator.bit_length()
    if Fraction(2) ** e > a:
        e -= 1
    if Fraction(2) ** (e + 1) <= a:
        e += 1
    return e


def ref_quant_block(codes, bf, noclip=0):
    vals = [val16(c, bf) for c in codes]
    if any(v is None for v in vals):
        return 0xFF, [0x7F] * len(codes)
    amax = max(abs(v) for v in vals)
    k = -127 if amax == 0 else max(-127, floor_log2(amax) - 8)
    if noclip and amax and amax / Fraction(2) ** k > 464:
        k += 1
    out = []
    for c, v in zip(codes, vals):
        q, neg = nearest(v / Fraction(2) ** k, E4M3_POS)
        neg = bool(c >> 15)                                # keep the sign of -0 too
        out.append(q | (0x80 if neg else 0))
    return k + 127, out


def ref_dequant(code, scale, bf):
    if scale == 0xFF or code & 0x7F == 0x7F:
        return (0x7FC0 if bf else 0x7E00) | (code & 0x80) << 8
    v = val8(code) * Fraction(2) ** (scale - 127)
    q, neg = nearest(v, BF16_POS if bf else F16_POS)
    return q | (0x8000 if code >> 7 else 0)


# ---------------- input generators ----------------
def f16(x):
    return struct.unpack("<H", struct.pack("<e", x))[0]


def bf16(x):
    b = struct.unpack("<I", struct.pack("<f", x))[0]
    return ((b + 0x7FFF + ((b >> 16) & 1)) >> 16) & 0xFFFF   # RNE to BF16


def gen(n, bf, kind, rnd):
    enc = bf16 if bf else f16
    if kind == "gauss":
        return [enc(rnd.gauss(0, 1.0)) for _ in range(n)]
    if kind == "uniform":
        return [enc(rnd.uniform(-4, 4)) for _ in range(n)]
    if kind == "outlier":                                  # one large value per block, like KV outliers
        xs = [rnd.gauss(0, 0.5) for _ in range(n)]
        for i in range(0, n, BLK):
            xs[i + rnd.randrange(BLK)] = rnd.choice([-1, 1]) * rnd.uniform(20, 60)
        return [enc(x) for x in xs]
    # any finite code, including subnormals; keep magnitudes inside the format
    hi = 0x7F7F if bf else 0x7BFF
    return [rnd.randrange(0, hi + 1) | (rnd.getrandbits(1) << 15) for _ in range(n)]


# ---------------- DUT driving ----------------
async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 2.5, units="ns").start())
    dut.in_valid.value = 0
    dut.out_ready.value = 1
    dut.in_scale.value = 0
    dut.in_last.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1


async def stream(dut, beats, scales=None, gap=0.0, stall=0.0, seed=0, width=16):
    """Send beats (lists of lane values); return [(lanes, scale)] and the cycle count."""
    rnd = random.Random(seed)
    out, i, cycles, last = [], 0, 0, False
    while not last:
        if i < len(beats) and rnd.random() >= gap:
            dut.in_valid.value = 1
            dut.in_data.value = sum(v << (width * k) for k, v in enumerate(beats[i]))
            dut.in_scale.value = scales[i] if scales else 0
            dut.in_last.value = int(i == len(beats) - 1)
        else:
            dut.in_valid.value = 0
        dut.out_ready.value = int(rnd.random() >= stall)
        await RisingEdge(dut.clk)
        cycles += 1
        if int(dut.in_valid.value) and int(dut.in_ready.value):
            i += 1
        if int(dut.out_valid.value) and int(dut.out_ready.value):
            w = int(dut.out_data.value)
            ow = 8 if width == 16 else 16
            out.append(([(w >> (ow * k)) & ((1 << ow) - 1) for k in range(LANES)], int(dut.out_scale.value)))
            last = bool(int(dut.out_last.value))
        assert cycles < 10 * len(beats) + 50, "stream hung"
    dut.in_valid.value = 0
    await RisingEdge(dut.clk)
    return out, cycles


async def roundtrip(dut, codes, bf, gap=0.0, stall=0.0, seed=0, noclip=0):
    """Quantize then dequantize; check both bit-exact; return the dequantized codes."""
    dut.cfg_bf16.value = bf
    dut.cfg_noclip.value = noclip
    dut.cfg_dir.value = 0
    beats = [codes[i:i + LANES] for i in range(0, len(codes), LANES)]
    q, qcyc = await stream(dut, beats, gap=gap, stall=stall, seed=seed, width=16)
    got_codes = [c for lanes, _ in q for c in lanes]
    got_scales = [s for _, s in q]
    for b in range(0, len(codes), BLK):
        rs, rc = ref_quant_block(codes[b:b + BLK], bf, noclip)
        assert got_codes[b:b + BLK] == rc, f"quantize block {b // BLK}: codes differ " \
            f"(first at {next(i for i in range(BLK) if got_codes[b + i] != rc[i])})"
        assert got_scales[b // LANES] == rs and got_scales[b // LANES + 1] == rs, f"block {b // BLK} scale"
    dut.cfg_dir.value = 1
    d, dcyc = await stream(dut, [lanes for lanes, _ in q], scales=got_scales, gap=gap, stall=stall,
                           seed=seed + 1, width=8)
    deq = [c for lanes, _ in d for c in lanes]
    for i, (c, s) in enumerate(zip(got_codes, [s for s in got_scales for _ in range(LANES)])):
        assert deq[i] == ref_dequant(c, s, bf), f"dequantize element {i}: {deq[i]:#06x} vs {ref_dequant(c, s, bf):#06x}"
    return deq, qcyc, dcyc


def rel_errors(orig, deq, bf):
    errs = []
    amax_by_block = [max(abs(val16(c, bf)) for c in orig[b:b + BLK]) for b in range(0, len(orig), BLK)]
    for i, (a, b) in enumerate(zip(orig, deq)):
        x, y = val16(a, bf), val16(b, bf)
        if x and abs(x) >= amax_by_block[i // BLK] / 64:           # within 6 binades of the block max
            errs.append(float(abs(y - x) / abs(x)))
    return errs


@cocotb.test()
async def fp16_and_bf16_bit_exact(dut):
    await setup(dut)
    rnd = random.Random(5)
    for bf in (0, 1):
        for kind in ("gauss", "uniform", "outlier", "anycode"):
            for noclip in (0, 1):
                codes = gen(BLK * 16, bf, kind, rnd)
                await roundtrip(dut, codes, bf, gap=0.2, stall=0.3, seed=len(kind) * 7 + bf * 3 + noclip, noclip=noclip)


@cocotb.test()
async def edge_cases(dut):
    """Zero block, signed zeros, saturation, rounding ties, subnormals, Inf/NaN blocks."""
    await setup(dut)
    for bf in (0, 1):
        enc = bf16 if bf else f16
        blocks = [
            [0] * BLK,                                                  # all +0
            [0x8000] * BLK,                                             # all -0
            [enc(x) for x in [1.0] + [0.0] * (BLK - 1)],
            [enc(x) for x in [480.0, 479.0, 464.0, 449.0] + [1.0] * (BLK - 4)],   # near the 448 cap
            [enc(x) for x in [1.0, 1.0625, 1.1875, 0.0078125, 0.009765625, -0.001953125] + [0.5] * (BLK - 6)],
            [enc(float("inf"))] + [enc(1.0)] * (BLK - 1),               # Inf -> NaN block
            [1, 2, 3, 0x8001] + [0] * (BLK - 4),                        # input subnormals only
        ]
        for n, blk in enumerate(blocks):
            for noclip in (0, 1):
                await roundtrip(dut, blk, bf, seed=n, noclip=noclip)


@cocotb.test()
async def accuracy_and_rate(dut):
    """Error that FP8 KV storage costs, and one beat per clock in both directions."""
    await setup(dut)
    rnd = random.Random(9)
    for bf in (0, 1):
        for kind in ("gauss", "outlier"):
          codes = gen(BLK * 256, bf, kind, rnd)                         # 8192 elements = one 16 KiB FP16 page
          for noclip in (0, 1):
            deq, qc, dc = await roundtrip(dut, codes, bf, seed=7, noclip=noclip)
            e = rel_errors(codes, deq, bf)
            rms = math.sqrt(sum(x * x for x in e) / len(e))
            bmax = []                                                   # error on each block's largest element
            for b in range(0, len(codes), BLK):
                i = max(range(b, b + BLK), key=lambda j: abs(val16(codes[j], bf)))
                x = val16(codes[i], bf)
                if x:
                    bmax.append(float(abs(val16(deq[i], bf) - x) / abs(x)))
            dut._log.info(f"{'BF16' if bf else 'FP16'} {kind:8s} {'noclip' if noclip else 'MX    '}: "
                          f"block-max err mean {sum(bmax) / len(bmax) * 100:.2f}% max {max(bmax) * 100:.2f}%")
            dut._log.info(f"{'BF16' if bf else 'FP16'} {kind:8s}: rel err mean {sum(e) / len(e) * 100:.2f}% "
                          f"rms {rms * 100:.2f}% max {max(e) * 100:.2f}% (elements within 64x of block max); "
                          f"quantize {qc} cycles, dequantize {dc} cycles for {len(codes) // LANES} beats")
            # Normal-range E4M3 loses at most half a step (6.25%), except the MX clip:
            # floor(log2 amax) - 8 puts amax in [256, 512), and above 448 it saturates,
            # so a block maximum with mantissa > 1.75 can lose up to 12.5%.
            assert max(e) <= 0.125 + 1e-9, "error beyond the MX E4M3 bound"
            if noclip:
                assert max(bmax) <= 0.0625 + 1e-9, "noclip: a block maximum still clipped"
            assert qc <= len(codes) // LANES + 4 and dc <= len(codes) // LANES + 3, "not at line rate"
