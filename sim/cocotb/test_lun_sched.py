"""cocotb tests for rtl/nand_ctrl/lun_sched.sv: read throughput across dies."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles, ReadOnly
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus

PAGE, NBYTES, T_R = 64, 64, 4000      # page, bytes per read, tR in ns


async def setup(dut, dies):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.req_valid.value = 0
    dut.rst_n.value = 0
    rb = RbBus(dut, 8)
    models = []
    for ce in range(dies):
        m = NandModel(dut, page_size=PAGE, ce=ce, rb=rb, t_r_ns=T_R)
        for row in range(4):                       # preload distinct data
            m.mem[row] = bytearray((ce * 31 + row * 7 + i) & 0xFF for i in range(PAGE))
        cocotb.start_soon(m.run())
        models.append(m)
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return models


async def run_reads(dut, reqs):
    """Feed (ce, row) read requests; return [(ce, row, bytes)], elapsed ns, bus utilization."""
    pending = list(reqs)
    results, cur = [], []
    t0, busy, cycles = get_sim_time("ns"), 0, 0
    inflight = {}                                   # ce -> row
    while len(results) < len(reqs):
        fire = False
        if pending:
            ce, row = pending[0]
            dut.req_valid.value, dut.req_ce.value = 1, ce
            dut.req_row.value, dut.req_len.value = row, NBYTES
            await ReadOnly()                        # settle req_ready for this cycle
            fire = bool(int(dut.req_ready.value))
        else:
            dut.req_valid.value = 0
        await RisingEdge(dut.clk)
        cycles += 1
        busy += int(dut.bus_busy.value)
        if fire:
            ce, row = pending.pop(0)
            inflight[ce] = row
        if int(dut.dout_valid.value):
            cur.append(int(dut.dout_data.value))
            if int(dut.dout_last.value):
                ce = int(dut.dout_ce.value)
                results.append((ce, inflight.pop(ce), cur))
                cur = []
        assert cycles < 200000, "timeout"
    dut.req_valid.value = 0
    return results, get_sim_time("ns") - t0, busy / cycles


def expect(ce, row):
    return [(ce * 31 + row * 7 + i) & 0xFF for i in range(NBYTES)]


@cocotb.test()
async def eight_dies_saturate_bus(dut):
    """16 reads on 1 die vs 16 reads spread over 8 dies: bus stays saturated."""
    await setup(dut, dies=8)
    one = [(0, r % 4) for r in range(16)]
    res1, t1, u1 = await run_reads(dut, one)
    for ce, row, data in res1:
        assert data == expect(ce, row), f"data mismatch die {ce} row {row}"

    eight = [(r % 8, r // 8) for r in range(16)]
    res8, t8, u8 = await run_reads(dut, eight)
    for ce, row, data in res8:
        assert data == expect(ce, row), f"data mismatch die {ce} row {row}"

    mbps1 = 16 * NBYTES / t1 * 1e3
    mbps8 = 16 * NBYTES / t8 * 1e3
    dut._log.info(f"1 die: {t1:.0f} ns, {mbps1:.1f} MB/s, bus {u1:.0%} | "
                  f"8 dies: {t8:.0f} ns, {mbps8:.1f} MB/s, bus {u8:.0%} | "
                  f"speedup {t1 / t8:.2f}x")
    assert u8 > 0.90, f"bus utilization with 8 dies only {u8:.0%}"
    assert t1 / t8 > 1.8, f"8-die speedup only {t1 / t8:.2f}x"
