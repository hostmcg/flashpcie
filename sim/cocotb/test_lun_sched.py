"""cocotb tests for rtl/nand_ctrl/lun_sched.sv: throughput and mixed read/program/erase."""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus

PAGE, NBYTES, T_R = 64, 64, 4000      # page, bytes per read, tR in ns


async def setup(dut, dies):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.req_valid.value = 0
    dut.req_op.value = 0
    dut.plane_shift.value = 2               # 4 pages per block in the model
    dut.wr_valid.value = 0
    dut.wr_data.value = 0
    dut.rst_n.value = 0
    rb = RbBus(dut, 8)
    models = []
    for ce in range(dies):
        m = NandModel(dut, page_size=PAGE, ce=ce, rb=rb, t_r_ns=T_R)
        for row in (0, 1, 3):                      # preload; row 2 stays erased for programs
            m.mem[row] = bytearray((ce * 31 + row * 7 + i) & 0xFF for i in range(PAGE))
        cocotb.start_soon(m.run())
        models.append(m)
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return models


RD, PG, ER, RD2 = 0, 1, 2, 3


async def run_mixed(dut, reqs):
    """Feed (op, ce, row, data) requests through the scheduler.

    Program data is served from a per-die write buffer when the scheduler asks
    for it (wr_req/wr_ce). Returns completions [(op, ce, row, fail, read_bytes)],
    elapsed ns and bus utilization.
    """
    pending = list(reqs)
    done, cur = [], []
    inflight = {}                                   # ce -> (op, row)
    wbuf = {}                                       # ce -> bytes still to send
    t0, busy, cycles = get_sim_time("ns"), 0, 0
    dut.wr_valid.value = 0
    while len(done) < len(reqs):
        # A die takes a new request once its previous one has completed (the
        # DUT's req_ready follows the same rule), so present only then.
        fire = bool(pending) and pending[0][1] not in inflight
        if fire:
            op, ce, row, data = pending[0]
            dut.req_valid.value, dut.req_ce.value, dut.req_op.value = 1, ce, op
            dut.req_row.value = row
            dut.req_len.value = len(data) if op == PG else NBYTES
        else:
            dut.req_valid.value = 0
        await RisingEdge(dut.clk)
        cycles += 1
        busy += int(dut.bus_busy.value)
        if fire:
            op, ce, row, data = pending.pop(0)
            inflight[ce] = (op, row)
            if op == PG:
                wbuf[ce] = list(data)
        # write buffer: present the next byte for the die being programmed
        if int(dut.wr_ready.value):
            wbuf[int(dut.wr_ce.value)].pop(0)
        if int(dut.wr_req.value) and wbuf.get(int(dut.wr_ce.value)):
            dut.wr_valid.value, dut.wr_data.value = 1, wbuf[int(dut.wr_ce.value)][0]
        else:
            dut.wr_valid.value = 0
        if int(dut.dout_valid.value):
            cur.append(int(dut.dout_data.value))
        if int(dut.cpl_valid.value):
            ce = int(dut.cpl_ce.value)
            op, row = inflight.pop(ce)
            assert int(dut.cpl_op.value) == op, "completion op mismatch"
            done.append((op, ce, row, int(dut.cpl_fail.value), cur if op in (RD, RD2) else None))
            if op in (RD, RD2):
                cur = []
        assert cycles < 400000, "timeout"
    dut.req_valid.value = 0
    return done, get_sim_time("ns") - t0, busy / cycles


async def run_reads(dut, reqs):
    done, t, u = await run_mixed(dut, [(RD, ce, row, None) for ce, row in reqs])
    return [(ce, row, d) for _, ce, row, _, d in done], t, u


def expect(ce, row):
    return [(ce * 31 + row * 7 + i) & 0xFF for i in range(NBYTES)]


@cocotb.test()
async def eight_dies_saturate_bus(dut):
    """16 reads on 1 die vs 16 reads spread over 8 dies: bus stays saturated."""
    await setup(dut, dies=8)
    one = [(0, (0, 1, 3)[r % 3]) for r in range(16)]
    res1, t1, u1 = await run_reads(dut, one)
    for ce, row, data in res1:
        assert data == expect(ce, row), f"data mismatch die {ce} row {row}"

    eight = [(r % 8, (0, 1)[r // 8]) for r in range(16)]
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


@cocotb.test()
async def mixed_program_erase_read(dut):
    """Per die: program row 2, read it back; erase block 0, read row 1 as 0xFF; reads elsewhere."""
    models = await setup(dut, dies=8)
    pat = {ce: [(ce * 11 + i * 5 + 1) & 0xFF for i in range(NBYTES)] for ce in range(8)}
    reqs = []
    for ce in range(8):
        reqs += [(PG, ce, 2, pat[ce]), (RD, ce, 3, None)]
    for ce in range(8):
        reqs += [(RD, ce, 2, None), (ER, ce, 0, None)]
    for ce in range(8):
        reqs += [(RD, ce, 1, None)]
    done, t, u = await run_mixed(dut, reqs)
    assert len(done) == len(reqs)
    fails = [d for d in done if d[3]]
    assert not fails, f"status FAIL reported: {fails}"
    for op, ce, row, _, data in done:
        if op != RD:
            continue
        if row == 2:
            assert data == pat[ce], f"die {ce}: programmed data not read back"
        elif row == 3:
            assert data == expect(ce, 3), f"die {ce}: row 3 corrupted"
        elif row == 1:
            assert data == [0xFF] * NBYTES, f"die {ce}: row 1 not erased"
    ops = {o: sum(1 for d in done if d[0] == o) for o in (RD, PG, ER)}
    dut._log.info(f"mixed: {len(done)} requests ({ops[RD]} read, {ops[PG]} program, "
                  f"{ops[ER]} erase) in {t:.0f} ns, bus {u:.0%}")


@cocotb.test()
async def two_plane_reads_one_die(dut):
    """One die: 8 single-plane reads vs 4 two-plane reads of the same pages."""
    await setup(dut, dies=1)                       # rows 0,1,3 preloaded; row 4+ = plane 1
    single = [(RD, 0, r, None) for r in (0, 4, 1, 5, 0, 4, 1, 5)]
    done1, t1, _ = await run_mixed(dut, single)
    paired = [(RD2, 0, r, None) for r in (0, 1, 0, 1)]
    done2, t2, _ = await run_mixed(dut, paired)
    for op, ce, row, _, data in done2:
        assert data[:NBYTES] == expect(ce, row), f"plane 0 data wrong, row {row}"
        assert data[NBYTES:] == [0xFF] * NBYTES, f"plane 1 data wrong, row {row + 4} (erased page)"
    dut._log.info(f"8 single-plane reads {t1:.0f} ns, 4 two-plane reads {t2:.0f} ns, "
                  f"speedup {t1 / t2:.2f}x")
    assert t1 / t2 > 1.3, f"two-plane speedup only {t1 / t2:.2f}x"
