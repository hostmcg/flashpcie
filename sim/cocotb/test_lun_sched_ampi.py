"""Independent plane reads (lun_sched NPL=4): random single-page reads over 8 dies x 4
planes, with ampi_en on vs off (one request per die), data checked against the NAND
model. Two page sizes: 128 B, where the array (tR) is the limit, as for 4 KiB reads at
1600+ MT/s on the real channel; and 512 B, where this model's 100 MB/s bus becomes
the limit once planes overlap."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus

DIES, PLANES, PPB, T_R = 8, 4, 4, 60_000                 # -, -, pages/block, ns


async def setup(dut, ampi, page):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10, t_ddr=1).items():
        getattr(dut, sig).value = v
    dut.ddr_en.value = 1
    dut.dqs_i.value = 0
    dut.ampi_en.value = ampi
    dut.t_poll.value = T_R // 10                           # first poll at ~tR (10 ns clock)
    dut.req_valid.value = 0
    dut.req_op.value = 0
    dut.plane_shift.value = 2                                 # 4 pages per block
    dut.wr_valid.value = 0
    dut.wr_data.value = 0
    dut.rst_n.value = 0
    rb = RbBus(dut, DIES)
    models = []
    for ce in range(DIES):
        m = NandModel(dut, page_size=page, ce=ce, rb=rb, t_r_ns=T_R, planes=PLANES, ampi=bool(ampi))
        for row in range(PPB * PLANES * 4):                   # 16 blocks: 4 per plane
            m.mem[row] = bytearray((ce * 57 + row * 13 + i * 7) & 0xFF for i in range(page))
        cocotb.start_soon(m.run())
        models.append(m)
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return models


async def run_reads(dut, models, reqs, page):
    """Keep every free slot busy: present the first queued read whose slot is free
    (a deep host queue). A slot is (die, plane) with independent reads, else (die, 0).
    Presenting only to a free slot means the DUT must accept it (its req_ready rule)."""
    ampi = int(dut.ampi_en.value)
    slot = lambda ce, row: (ce, ((row >> 2) % PLANES) if ampi else 0)
    pending, done, bufs, outst = list(reqs), [], {}, {}
    t0, busy, cycles = get_sim_time("ns"), 0, 0
    while len(done) < len(reqs):
        pick = next((i for i, (ce, row) in enumerate(pending) if slot(ce, row) not in outst), None)
        if pick is not None:
            ce, row = pending[pick]
            dut.req_valid.value, dut.req_ce.value, dut.req_row.value, dut.req_len.value = 1, ce, row, page
        else:
            dut.req_valid.value = 0
        await RisingEdge(dut.clk)
        cycles += 1
        busy += int(dut.bus_busy.value)
        if pick is not None:
            ce, row = pending.pop(pick)
            outst[slot(ce, row)] = row
        if int(dut.dout_valid.value):
            k = (int(dut.dout_ce.value), int(dut.dout_pl.value))
            bufs.setdefault(k, []).append(int(dut.dout_data.value))
        if int(dut.cpl_valid.value):
            k = (int(dut.cpl_ce.value), int(dut.cpl_pl.value))
            row = outst.pop(k)
            got = bytes(bufs.pop(k, []))
            assert got == bytes(models[k[0]].mem[row]), f"die {k[0]} row {row}: wrong data"
            done.append(k)
        assert cycles < 3_000_000, "hung"
    dut.req_valid.value = 0
    await RisingEdge(dut.clk)
    return (get_sim_time("ns") - t0) / 1e9, busy / cycles


def workload(n, seed):
    rnd = random.Random(seed)
    return [(rnd.randrange(DIES), rnd.randrange(PPB * PLANES * 4)) for _ in range(n)]


RESULT = {}
N_READS = 384


async def measure(dut, ampi, page):
    """One mode per cocotb test, so the NAND models of the other run are gone."""
    models = await setup(dut, ampi, page)
    t, util = await run_reads(dut, models, workload(N_READS, 3), page)
    RESULT[(ampi, page)] = (N_READS / t, util)
    return RESULT[(ampi, page)]


def report(dut, page):
    (off, uoff), (on, uon) = RESULT[(0, page)], RESULT[(1, page)]
    dut._log.info(f"{N_READS} random {page} B reads, 8 dies x 4 planes, tR {T_R / 1000:.0f} us: "
                  f"one per die {off / 1e3:.0f}k/s (bus {uoff:.0%}); independent planes "
                  f"{on / 1e3:.0f}k/s (bus {uon:.0%}) = {on / off:.2f}x")
    return on / off, uon


@cocotb.test()
async def serial_128(dut):
    """Feature off (ampi_en = 0): one outstanding read per die."""
    await measure(dut, 0, 128)


@cocotb.test()
async def ampi_128(dut):
    """Array-bound case: overlapping tR on 4 planes should give well over 2x."""
    await measure(dut, 1, 128)
    gain, _ = report(dut, 128)
    assert gain > 2.5, f"independent plane reads gave only {gain:.2f}x where tR is the limit"


@cocotb.test()
async def serial_512(dut):
    await measure(dut, 0, 512)


@cocotb.test()
async def ampi_512(dut):
    """Bus-bound case: the gain stops where the channel is full."""
    await measure(dut, 1, 512)
    gain, util = report(dut, 512)
    assert gain > 1.3 and util > 0.8, f"{gain:.2f}x at bus {util:.0%}: should reach the bus limit"
