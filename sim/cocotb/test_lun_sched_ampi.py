"""Independent plane reads (lun_sched NPL=4): random single-page reads over 8 dies x 4
planes at queue depth 128 (steady state), with ampi_en on vs off (one request per die),
data checked against the NAND model. Two page sizes against this model's 100 MB/s bus:
128 B, where tR is close to the limit, and 512 B, where the bus is. With a long tR
(AMPI_TR_NS=200000) the scheduler keeps 95% of planes/tR busy."""
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus

DIES, PLANES, PPB = 8, 4, 4
T_R = int(os.environ.get("AMPI_TR_NS", "60000"))           # ns


async def setup(dut, ampi, page, t_cmd=0):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10, t_ddr=1).items():
        getattr(dut, sig).value = v
    dut.ddr_en.value = 1
    dut.t_cmd.value = t_cmd                                   # 0: SDR-speed command/address cycles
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


async def run_reads(dut, models, n, page, seed, qd=128, warm=64):
    """Closed loop, like fio at a fixed queue depth: the host keeps qd random reads
    queued, presents the first one whose slot is free (a slot is (die, plane) with
    independent reads, else (die, 0)), and adds a new random read for each one that
    completes. Rate is measured after the first `warm` completions, so it is the
    steady state, not the tail of a finite batch. Data is checked on every read."""
    rnd = random.Random(seed)
    ampi = int(dut.ampi_en.value)
    slot = lambda ce, row: (ce, ((row >> 2) % PLANES) if ampi else 0)
    new = lambda: (rnd.randrange(DIES), rnd.randrange(PPB * PLANES * 4))
    pending, ndone, bufs, outst = [new() for _ in range(qd)], 0, {}, {}
    busy = cycles = 0
    t_warm = None
    while ndone < n:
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
            ndone += 1
            pending.append(new())
            if ndone == warm:
                t_warm, busy, cycles = get_sim_time("ns"), 0, 0
        assert cycles < 5_000_000, "hung"
    dut.req_valid.value = 0
    await RisingEdge(dut.clk)
    return (get_sim_time("ns") - t_warm) / 1e9 / (n - warm), busy / cycles


RESULT = {}
N_READS = 384


async def measure(dut, ampi, page, t_cmd=0):
    """One mode per cocotb test, so the NAND models of the other run are gone."""
    models = await setup(dut, ampi, page, t_cmd)
    t_per, util = await run_reads(dut, models, N_READS, page, seed=3)
    RESULT[(ampi, page, t_cmd)] = (1 / t_per, util)
    if t_cmd == 0:
        RESULT[(ampi, page)] = RESULT[(ampi, page, t_cmd)]
    return RESULT[(ampi, page, t_cmd)]


def report(dut, page):
    (off, uoff), (on, uon) = RESULT[(0, page)], RESULT[(1, page)]
    ideal_on, ideal_off = DIES * PLANES / (T_R / 1e9), DIES / (T_R / 1e9)
    dut._log.info(f"random {page} B reads at QD 128, 8 dies x 4 planes, tR {T_R / 1000:.0f} us: "
                  f"one per die {off / 1e3:.0f}k/s ({off / ideal_off:.0%} of dies/tR, bus {uoff:.0%}); "
                  f"independent planes {on / 1e3:.0f}k/s ({on / ideal_on:.0%} of planes/tR, bus {uon:.0%}) "
                  f"= {on / off:.2f}x")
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
    assert gain > 3.0, f"independent plane reads gave only {gain:.2f}x where tR is the limit"


@cocotb.test()
async def serial_512(dut):
    await measure(dut, 0, 512)


@cocotb.test()
async def ampi_512(dut):
    """Bus-bound case: the gain stops where the channel is full."""
    await measure(dut, 1, 512)
    gain, util = report(dut, 512)
    assert gain > 1.3 and util > 0.8, f"{gain:.2f}x at bus {util:.0%}: should reach the bus limit"


@cocotb.test()
async def ampi_512_fast_cmd(dut):
    """Same bus-bound case with NV-DDR-speed command/address cycles (1 clock low/high
    instead of 2/2): less channel time per read, more reads."""
    on, uon = await measure(dut, 1, 512, t_cmd=1)
    base, ubase = RESULT[(1, 512)]
    data_us = 512 / 100e6 * 1e6                                # 1 byte per 10 ns clock
    bus_us = lambda rate, util: util / rate * 1e6
    dut._log.info(f"512 B independent-plane reads: SDR-speed commands {base / 1e3:.0f}k/s, "
                  f"{bus_us(base, ubase):.2f} us of bus per read ({bus_us(base, ubase) - data_us:.2f} us overhead); "
                  f"fast commands {on / 1e3:.0f}k/s, {bus_us(on, uon):.2f} us per read "
                  f"({bus_us(on, uon) - data_us:.2f} us overhead) = {on / base:.2f}x")
    ov_base, ov_fast = bus_us(base, ubase) - data_us, bus_us(on, uon) - data_us
    assert on > 1.02 * base and ov_fast < 0.75 * ov_base, "faster command cycles should cut channel time per read"
