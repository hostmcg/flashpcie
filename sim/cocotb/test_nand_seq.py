"""cocotb tests for rtl/nand_ctrl/nand_seq.sv against the behavioral NAND model."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles

from nand_model import NandModel

OP_RESET, OP_READ_ID, OP_READ, OP_PROGRAM, OP_ERASE, OP_STATUS = range(6)
PAGE = 256


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())   # 100 MHz
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.op_valid.value = 0
    dut.din_valid.value = 0
    dut.din_data.value = 0
    dut.rst_n.value = 0
    model = NandModel(dut, page_size=PAGE)
    cocotb.start_soon(model.run())
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return model


async def run_op(dut, code, row=0, col=0, length=0, data=None, timeout=20000):
    """Issue one op; feed program data; collect read data; return (bytes, status)."""
    while not int(dut.op_ready.value):
        await RisingEdge(dut.clk)
    dut.op_code.value, dut.op_ce.value = code, 0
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
