"""cocotb tests for rtl/nand_ctrl/nand_seq.sv against the behavioral NAND model."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus

(OP_RESET, OP_READ_ID, OP_READ, OP_PROGRAM, OP_ERASE, OP_STATUS,
 OP_READ_ISSUE, OP_READ_XFER, OP_PROG_ISSUE, OP_ERASE_ISSUE) = range(10)
PAGE = 256


async def setup(dut, dies=1, **kw):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())   # 100 MHz
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.op_valid.value = 0
    dut.din_valid.value = 0
    dut.din_data.value = 0
    dut.rst_n.value = 0
    rb = RbBus(dut, 4)
    models = [NandModel(dut, page_size=kw.get("page", PAGE), ce=i, rb=rb,
                        t_r_ns=kw.get("t_r_ns", 2000)) for i in range(dies)]
    for m in models:
        cocotb.start_soon(m.run())
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return models[0] if dies == 1 else models


async def run_op(dut, code, row=0, col=0, length=0, data=None, ce=0, timeout=20000):
    """Issue one op; feed program data; collect read data; return (bytes, status)."""
    while not int(dut.op_ready.value):
        await RisingEdge(dut.clk)
    dut.op_code.value, dut.op_ce.value = code, ce
    dut.op_row.value, dut.op_col.value, dut.op_len.value = row, col, length
    dut.op_valid.value = 1
    await RisingEdge(dut.clk)
    dut.op_valid.value = 0

    out, feed = [], list(data or [])
    dut.din_data.value = feed[0] if feed else 0
    dut.din_valid.value = 1 if feed else 0
    for _ in range(timeout):
        await RisingEdge(dut.clk)
        if feed and int(dut.din_ready.value):
            feed.pop(0)
            dut.din_valid.value = 1 if feed else 0
            dut.din_data.value = feed[0] if feed else 0
        if int(dut.dout_valid.value):
            out.append(int(dut.dout_data.value))
        if int(dut.done.value):
            return out, int(dut.done_status.value)
    raise AssertionError(f"op {code} timed out")


@cocotb.test()
async def reset_and_read_id(dut):
    model = await setup(dut)
    _, _ = await run_op(dut, OP_RESET)
    assert 0xFF in model.log, "RESET command not seen by NAND"
    ident, _ = await run_op(dut, OP_READ_ID, length=5)
    assert ident == NandModel.ID_BYTES, f"ID mismatch: {[hex(x) for x in ident]}"


@cocotb.test()
async def program_and_read_back(dut):
    await setup(dut)
    await run_op(dut, OP_RESET)
    random.seed(1)
    data = [random.randrange(256) for _ in range(PAGE)]
    row = 5                                   # block 1, page 1
    _, st = await run_op(dut, OP_PROGRAM, row=row, length=PAGE, data=data)
    assert st & 0x01 == 0, f"program FAIL bit set, status={st:#x}"
    assert st & 0x40, f"status not ready after program, status={st:#x}"
    got, _ = await run_op(dut, OP_READ, row=row, length=PAGE)
    assert got == data, "read-back mismatch"


@cocotb.test()
async def erase_restores_ff(dut):
    await setup(dut)
    await run_op(dut, OP_RESET)
    row = 9                                   # block 2, page 1
    await run_op(dut, OP_PROGRAM, row=row, length=16, data=[0x00] * 16)
    got, _ = await run_op(dut, OP_READ, row=row, length=16)
    assert got == [0x00] * 16
    _, st = await run_op(dut, OP_ERASE, row=8)  # any row in block 2
    assert st & 0x01 == 0
    got, _ = await run_op(dut, OP_READ, row=row, length=16)
    assert got == [0xFF] * 16, "erase did not restore 0xFF"


@cocotb.test()
async def read_status(dut):
    await setup(dut)
    await run_op(dut, OP_RESET)
    _, st = await run_op(dut, OP_STATUS)
    assert st == 0xE0, f"idle status {st:#x} != 0xE0"


async def wait_ready(dut, ce):
    """Poll READ STATUS on one die until its ready bit (SR[6]) is set."""
    while True:
        _, st = await run_op(dut, OP_STATUS, ce=ce)
        if st & 0x40:
            return st


@cocotb.test()
async def two_die_interleave(dut):
    """Two dies on one channel: overlapping tR must beat serial reads."""
    page, n = 64, 64
    await setup(dut, dies=2, page=page, t_r_ns=4000)
    for ce in (0, 1):
        await run_op(dut, OP_RESET, ce=ce)
    data = {ce: [(ce * 97 + i * 13) & 0xFF for i in range(n)] for ce in (0, 1)}
    for ce in (0, 1):
        _, st = await run_op(dut, OP_PROGRAM, row=3, length=n, data=data[ce], ce=ce)
        assert st & 0x01 == 0

    t0 = get_sim_time("ns")                       # serial: one die after the other
    ser = {}
    for ce in (0, 1):
        ser[ce], _ = await run_op(dut, OP_READ, row=3, length=n, ce=ce)
    t_serial = get_sim_time("ns") - t0

    t0 = get_sim_time("ns")                       # interleaved: issue both, then fetch
    for ce in (0, 1):
        await run_op(dut, OP_READ_ISSUE, row=3, ce=ce)
    got = {}
    for ce in (0, 1):
        await wait_ready(dut, ce)
        got[ce], _ = await run_op(dut, OP_READ_XFER, col=0, length=n, ce=ce)
    t_inter = get_sim_time("ns") - t0

    for ce in (0, 1):
        assert ser[ce] == data[ce], f"serial read mismatch on die {ce}"
        assert got[ce] == data[ce], f"interleaved read mismatch on die {ce}"
    dut._log.info(f"serial {t_serial:.0f} ns, interleaved {t_inter:.0f} ns, "
                  f"ratio {t_inter / t_serial:.2f}")
    assert t_inter < 0.8 * t_serial, "interleaving did not overlap die busy time"


@cocotb.test()
async def program_issue_overlaps(dut):
    """PROGRAM_ISSUE returns before tPROG ends; a second die starts meanwhile."""
    await setup(dut, dies=2, page=64)
    for ce in (0, 1):
        await run_op(dut, OP_RESET, ce=ce)
    t0 = get_sim_time("ns")
    for ce in (0, 1):
        await run_op(dut, OP_PROG_ISSUE, row=6, length=32, data=[ce + 1] * 32, ce=ce)
    t_issue = get_sim_time("ns") - t0
    assert t_issue < 4000, f"issue phase took {t_issue} ns, should not wait for tPROG"
    for ce in (0, 1):
        st = await wait_ready(dut, ce)
        assert st & 0x01 == 0
        got, _ = await run_op(dut, OP_READ, row=6, length=32, ce=ce)
        assert got == [ce + 1] * 32
