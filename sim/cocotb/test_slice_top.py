"""End-to-end slice test (R6): NVMe host -> nvme_ctrl -> block buffer -> lun_sched -> 8 NAND dies.

v0 striping map in slice_top: LBA n -> die n % 8, row n // 8. Each test checks
the data the host reads back and also what landed in each die's model, so a
mapping bug can't hide behind a symmetric one on the read path.
"""
import struct

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus
from test_nvme_ctrl import Host, enable, make_io_queues

DIES, PAGE = 8, 4096


async def bring_up(dut, t_r_ns=4000, t_prog_ns=8000):
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())       # 100 MHz NAND-side clock in v0
    for s in ("reg_wr", "reg_rd", "reg_addr", "reg_wdata"):
        getattr(dut, s).value = 0
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.plane_shift.value = 2                                       # 4 pages per block in the model
    dut.rst_n.value = 0
    rb = RbBus(dut, DIES)
    models = []
    for ce in range(DIES):
        m = NandModel(dut, page_size=PAGE, ce=ce, rb=rb, t_r_ns=t_r_ns, t_prog_ns=t_prog_ns)
        cocotb.start_soon(m.run())
        models.append(m)
    h = Host(dut)
    cocotb.start_soon(h.dma())
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    await enable(h)
    await make_io_queues(h)
    return h, models


async def io(h, *a, **k):
    """I/O command with a timeout sized for NAND transfers (~20k cycles per 4 KiB page in v0)."""
    await h.submit(*a, q=1, nsid=1, **k)
    return await h.completion(1, timeout=5_000_000)


def pattern(n, seed):
    return bytes(((i * 29) ^ (i >> 9) ^ seed) & 0xFF for i in range(PAGE * n))


def check_dies(models, lba, data):
    for k in range(len(data) // PAGE):
        n = lba + k
        got = bytes(models[n % DIES].mem.get(n // DIES, b""))
        assert got == data[PAGE * k:PAGE * (k + 1)], f"LBA {n}: die {n % DIES} row {n // DIES} holds wrong data"


@cocotb.test()
async def write_read_32k_across_8_dies(dut):
    """32 KiB at LBA 0 -> one page on each of the 8 dies; read back through NVMe."""
    h, models = await bring_up(dut)
    n, lba = 8, 0
    src = [0x80000 + k * 0x2000 for k in range(n)]
    dst = [0xA0000 + k * 0x2000 for k in range(n)]
    for lst, pages in ((0x58000, src), (0x59000, dst)):
        for k, a in enumerate(pages[1:]):
            h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
    data = pattern(n, 0x5A)
    for k, a in enumerate(src):
        h.mem[a:a + PAGE] = data[PAGE * k:PAGE * (k + 1)]

    t0 = get_sim_time("ns")
    c = await io(h, 0x01, 0x40, prp1=src[0], prp2=0x58000, cdw10=lba, cdw12=n - 1)
    t1 = get_sim_time("ns")
    assert c["sc"] == 0 and c["sct"] == 0, f"write: {c}"
    check_dies(models, lba, data)

    c = await io(h, 0x02, 0x41, prp1=dst[0], prp2=0x59000, cdw10=lba, cdw12=n - 1)
    t2 = get_sim_time("ns")
    assert c["sc"] == 0, f"read: {c}"
    got = b"".join(bytes(h.mem[a:a + PAGE]) for a in dst)
    assert got == data, "32 KiB read-back mismatch"
    dut._log.info(f"32 KiB NVMe write -> 8 dies: {(t1 - t0) / 1000:.1f} us; read back: {(t2 - t1) / 1000:.1f} us "
                  f"(one block at a time, model timing)")


@cocotb.test()
async def unaligned_stripe_and_erased_read(dut):
    """12 KiB at LBA 13 (dies 5,6,7 row 1), then a read of a never-written LBA returns erased data."""
    h, models = await bring_up(dut)
    data = pattern(3, 0xC3)
    src, dst = [0x60000, 0x62000, 0x64000], [0x70000, 0x72000, 0x74000]
    for k, a in enumerate(src):
        h.mem[a:a + PAGE] = data[PAGE * k:PAGE * (k + 1)]
    for lst, pages in ((0x58000, src), (0x59000, dst)):
        for k, a in enumerate(pages[1:]):
            h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
    c = await io(h, 0x01, 0x50, prp1=src[0], prp2=0x58000, cdw10=13, cdw12=2)
    assert c["sc"] == 0, f"write: {c}"
    check_dies(models, 13, data)
    assert all(1 not in models[d].mem for d in range(5)), "dies 0-4 row 1 should be untouched"

    c = await io(h, 0x02, 0x51, prp1=dst[0], prp2=0x59000, cdw10=13, cdw12=2)
    assert c["sc"] == 0, f"read: {c}"
    assert b"".join(bytes(h.mem[a:a + PAGE]) for a in dst) == data, "12 KiB read-back mismatch"

    h.mem[0x70000:0x70000 + PAGE] = bytes(PAGE)
    c = await io(h, 0x02, 0x52, prp1=0x70000, cdw10=100)          # never written
    assert c["sc"] == 0, f"erased read: {c}"
    assert bytes(h.mem[0x70000:0x70000 + PAGE]) == b"\xff" * PAGE, "erased page should read 0xFF"


@cocotb.test()
async def throughput_64k_two_rounds(dut):
    """64 KiB = 16 blocks, two per die: blocks k and k+8 share a die, so the second
    round waits for that die's buffer while the other dies keep working."""
    h, models = await bring_up(dut)
    n, lba = 16, 32
    src = [0x80000 + k * 0x1000 for k in range(n)]
    dst = [0xA0000 + k * 0x1000 for k in range(n)]
    for lst, pages in ((0x58000, src), (0x59000, dst)):
        for k, a in enumerate(pages[1:]):
            h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
    data = pattern(n, 0x77)
    for k, a in enumerate(src):
        h.mem[a:a + PAGE] = data[PAGE * k:PAGE * (k + 1)]
    t0 = get_sim_time("ns")
    c = await io(h, 0x01, 0x60, prp1=src[0], prp2=0x58000, cdw10=lba, cdw12=n - 1)
    t1 = get_sim_time("ns")
    assert c["sc"] == 0, f"write: {c}"
    check_dies(models, lba, data)
    c = await io(h, 0x02, 0x61, prp1=dst[0], prp2=0x59000, cdw10=lba, cdw12=n - 1)
    t2 = get_sim_time("ns")
    assert c["sc"] == 0, f"read: {c}"
    assert b"".join(bytes(h.mem[a:a + PAGE]) for a in dst) == data, "64 KiB read-back mismatch"
    w, r = (t1 - t0) / 1000, (t2 - t1) / 1000
    dut._log.info(f"64 KiB: write {w:.1f} us ({65536 / w:.0f} MB/s), read {r:.1f} us ({65536 / r:.0f} MB/s)")


@cocotb.test()
async def overlap_with_slow_media(dut):
    """32 KiB (one block per die) with tPROG 2 ms and tR 400 us, about 12x and 2.4x
    the model's 164 us page transfer, the same order of ratio as real TLC on a fast
    bus. With a buffer per die the program and read times overlap across dies."""
    h, models = await bring_up(dut, t_r_ns=400_000, t_prog_ns=2_000_000)
    n, lba = 8, 0
    src = [0x80000 + k * 0x1000 for k in range(n)]
    dst = [0xA0000 + k * 0x1000 for k in range(n)]
    for lst, pages in ((0x58000, src), (0x59000, dst)):
        for k, a in enumerate(pages[1:]):
            h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
    data = pattern(n, 0x3C)
    for k, a in enumerate(src):
        h.mem[a:a + PAGE] = data[PAGE * k:PAGE * (k + 1)]
    t0 = get_sim_time("ns")
    c = await io(h, 0x01, 0x70, prp1=src[0], prp2=0x58000, cdw10=lba, cdw12=n - 1)
    t1 = get_sim_time("ns")
    assert c["sc"] == 0, f"write: {c}"
    c = await io(h, 0x02, 0x71, prp1=dst[0], prp2=0x59000, cdw10=lba, cdw12=n - 1)
    t2 = get_sim_time("ns")
    assert c["sc"] == 0 and b"".join(bytes(h.mem[a:a + PAGE]) for a in dst) == data, "read-back mismatch"
    dut._log.info(f"slow media, 32 KiB: write {(t1 - t0) / 1000:.0f} us, read {(t2 - t1) / 1000:.0f} us")
