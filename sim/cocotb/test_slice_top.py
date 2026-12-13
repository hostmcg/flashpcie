"""End-to-end slice test (R6): NVMe host -> nvme_ctrl -> block buffer -> lun_sched -> 8 NAND dies.

slice_top maps log-structured: each written block goes to the next free page of
the next free die, and the L2P table is updated when the program passes. A
monitor records the map events slice_top sends to firmware; each test checks the
data the host reads back and also that each mapped page in the die models holds
that LBA's data, so a mapping bug can't hide behind a symmetric one on the read path.
"""
import struct

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, FallingEdge, ReadOnly
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus
from test_nvme_ctrl import Host, enable, make_io_queues

DIES, PAGE = 8, 4096


async def bring_up(dut, t_r_ns=4000, t_prog_ns=8000, mask=0xFF, free=None):
    """free: {die: [blocks]} firmware hands the allocator at start (default: blocks 0-7 on every die)."""
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())       # 100 MHz NAND-side clock in v0
    for s in ("reg_wr", "reg_rd", "reg_addr", "reg_wdata"):
        getattr(dut, s).value = 0
    for sig, v in dict(t_wp=2, t_wh=2, t_rp=2, t_reh=2, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.plane_shift.value = 2                                       # 4 pages per block in the model
    dut.alloc_mask.value = mask
    for sig in ("fw_free_valid", "fw_free_die", "fw_free_blk", "fw_cmd_valid", "fw_cmd_op",
                "fw_cmd_die", "fw_cmd_row", "fw_cmd_lba"):
        getattr(dut, sig).value = 0
    dut.rst_n.value = 0
    rb = RbBus(dut, DIES)
    models = []
    for ce in range(DIES):
        m = NandModel(dut, page_size=PAGE, ce=ce, rb=rb, t_r_ns=t_r_ns, t_prog_ns=t_prog_ns)
        cocotb.start_soon(m.run())
        models.append(m)
    h = Host(dut)
    cocotb.start_soon(h.dma())
    h.map, h.stale, h.fwcpl = {}, [], []
    cocotb.start_soon(map_monitor(dut, h))
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    for die, blks in (free if free is not None else {d: range(8) for d in range(DIES)}).items():
        for b in blks:
            await fw_free(dut, die, b)
    await enable(h)
    await make_io_queues(h)
    return h, models


async def io(h, *a, **k):
    """I/O command with a timeout sized for NAND transfers (~20k cycles per 4 KiB page in v0)."""
    await h.submit(*a, q=1, nsid=1, **k)
    return await h.completion(1, timeout=5_000_000)


def pattern(n, seed):
    return bytes(((i * 29) ^ (i >> 9) ^ seed) & 0xFF for i in range(PAGE * n))


async def map_monitor(dut, h):
    """Firmware's view: L2P updates and stale pages, from slice_top's map events."""
    while True:
        await RisingEdge(dut.clk)
        if int(dut.fw_cpl_valid.value):
            h.fwcpl.append(dict(op=int(dut.fw_cpl_op.value), fail=int(dut.fw_cpl_fail.value),
                                stale=int(dut.fw_cpl_stale.value)))
        if int(dut.map_upd.value):
            lba, new = int(dut.map_lba.value), (int(dut.map_die.value), int(dut.map_row.value))
            old = (int(dut.map_old_die.value), int(dut.map_old_row.value)) if int(dut.map_old_valid.value) else None
            assert old == h.map.get(lba), f"LBA {lba}: old location {old} != firmware's {h.map.get(lba)}"
            if old:
                h.stale.append(old)
            h.map[lba] = new


async def fw_free(dut, die, blk):
    """Firmware hands an erased block to a die's allocator."""
    await FallingEdge(dut.clk)
    dut.fw_free_valid.value, dut.fw_free_die.value, dut.fw_free_blk.value = 1, die, blk
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.fw_free_valid.value = 0


async def fw_cmd(dut, h, op, die, row, lba=0, timeout=200_000):
    """Firmware GC command (0 copy, 1 erase); returns its completion."""
    while True:                                                  # wait for the die's buffer
        await FallingEdge(dut.clk)
        dut.fw_cmd_die.value = die
        await ReadOnly()
        if int(dut.fw_cmd_ready.value):
            break
    await FallingEdge(dut.clk)
    n = len(h.fwcpl)
    dut.fw_cmd_valid.value, dut.fw_cmd_op.value, dut.fw_cmd_row.value, dut.fw_cmd_lba.value = 1, op, row, lba
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.fw_cmd_valid.value = 0
    for _ in range(timeout):
        await RisingEdge(dut.clk)
        if len(h.fwcpl) > n:
            c = h.fwcpl[n]
            assert c["op"] == op, f"completion for the wrong command: {c}"
            return c
    raise AssertionError(f"no firmware completion for op {op} die {die} row {row}")


def check_dies(models, h, lba, data):
    locs = set()
    for k in range(len(data) // PAGE):
        n = lba + k
        assert n in h.map, f"LBA {n} never mapped"
        d, r = h.map[n]
        got = bytes(models[d].mem.get(r, b""))
        assert got == data[PAGE * k:PAGE * (k + 1)], f"LBA {n}: die {d} row {r} holds wrong data"
        locs.add((d, r))
    assert len(locs) == len(data) // PAGE, "two LBAs mapped to one page"
    return locs


async def wr(h, cid, lba, data, base=0x80000, lst=0x58000):
    n = len(data) // PAGE
    pages = [base + k * 0x1000 for k in range(n)]
    for k, a in enumerate(pages):
        h.mem[a:a + PAGE] = data[PAGE * k:PAGE * (k + 1)]
    for k, a in enumerate(pages[1:]):
        h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
    prp2 = pages[1] if n == 2 else (lst if n > 2 else 0)
    c = await io(h, 0x01, cid, prp1=pages[0], prp2=prp2, cdw10=lba, cdw12=n - 1)
    assert c["sc"] == 0 and c["sct"] == 0, f"write LBA {lba}: {c}"


async def rd(h, cid, lba, n, base=0xC0000, lst=0x59000):
    pages = [base + k * 0x1000 for k in range(n)]
    for a in pages:
        h.mem[a:a + PAGE] = bytes(PAGE)
    for k, a in enumerate(pages[1:]):
        h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
    prp2 = pages[1] if n == 2 else (lst if n > 2 else 0)
    c = await io(h, 0x02, cid, prp1=pages[0], prp2=prp2, cdw10=lba, cdw12=n - 1)
    assert c["sc"] == 0 and c["sct"] == 0, f"read LBA {lba}: {c}"
    return b"".join(bytes(h.mem[a:a + PAGE]) for a in pages)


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
    check_dies(models, h, lba, data)

    c = await io(h, 0x02, 0x41, prp1=dst[0], prp2=0x59000, cdw10=lba, cdw12=n - 1)
    t2 = get_sim_time("ns")
    assert c["sc"] == 0, f"read: {c}"
    got = b"".join(bytes(h.mem[a:a + PAGE]) for a in dst)
    assert got == data, "32 KiB read-back mismatch"
    dut._log.info(f"32 KiB NVMe write -> 8 dies: {(t1 - t0) / 1000:.1f} us; read back: {(t2 - t1) / 1000:.1f} us")


@cocotb.test()
async def unaligned_stripe_and_erased_read(dut):
    """12 KiB at LBA 13, then a read of a never-written LBA returns erased data without a NAND read."""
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
    check_dies(models, h, 13, data)

    c = await io(h, 0x02, 0x51, prp1=dst[0], prp2=0x59000, cdw10=13, cdw12=2)
    assert c["sc"] == 0, f"read: {c}"
    assert b"".join(bytes(h.mem[a:a + PAGE]) for a in dst) == data, "12 KiB read-back mismatch"

    t0 = get_sim_time("ns")
    assert await rd(h, 0x52, 100, 1) == b"\xff" * PAGE, "unmapped LBA should read 0xFF"
    dt = get_sim_time("ns") - t0
    assert dt < 100_000, f"unmapped read took {dt} ns: it should not wait for the NAND"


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
    check_dies(models, h, lba, data)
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


@cocotb.test()
async def overwrite_and_mixed(dut):
    """Rewrite LBAs: reads return the newest data, old pages go stale (and still hold
    the old data in NAND until firmware erases them), mapped and unmapped mixed in one read."""
    h, models = await bring_up(dut)
    a, b, c3 = pattern(8, 0x11), pattern(3, 0x22), pattern(1, 0x33)
    await wr(h, 0x80, 40, a)                                   # LBAs 40-47
    first = {lba: h.map[lba] for lba in range(40, 48)}
    await wr(h, 0x81, 42, b)                                   # overwrite 42-44
    await wr(h, 0x82, 44, c3)                                  # overwrite 44 again
    want = a[:2 * PAGE] + b[:2 * PAGE] + c3 + a[5 * PAGE:]
    assert await rd(h, 0x83, 40, 8) == want, "read after overwrite returned old data"
    check_dies(models, h, 40, want)
    assert sorted(h.stale[:3]) == sorted(first[l] for l in (42, 43, 44)), f"stale pages wrong: {h.stale}"
    assert len(h.stale) == 4, f"expected 4 stale pages, got {h.stale}"     # 42, 43, 44, then 44's second copy
    for l in (42, 43):                                          # log-structured: old copy untouched
        d, r = first[l]
        assert bytes(models[d].mem[r]) == a[(l - 40) * PAGE:(l - 39) * PAGE], f"old copy of LBA {l} changed"
    # 4 blocks straddling mapped (46, 47) and never-written (48, 49)
    assert await rd(h, 0x84, 46, 4) == a[6 * PAGE:] + b"\xff" * (2 * PAGE), "mixed mapped/unmapped read wrong"
    dut._log.info(f"overwrite: {len(h.map)} LBAs mapped, {len(h.stale)} stale pages for firmware GC")


@cocotb.test()
async def gc_copy_erase_reuse(dut):
    """Firmware GC on one die (4 pages per block). Host fills blocks 0-2, rewrites
    make stale pages, firmware copies the valid ones into a reserve block, erases
    blocks 0 and 1, hands them back, and the host keeps writing: 24 pages
    programmed into 16 pages of blocks. Includes a copy that loses the race to a
    host rewrite (must not move the LBA)."""
    h, models = await bring_up(dut, mask=0x01, free={0: [0, 1, 2]})
    a, b = pattern(8, 0x41), pattern(4, 0x42)
    await wr(h, 0x90, 0, a)                                     # LBAs 0-7 -> blocks 0, 1
    await wr(h, 0x91, 0, b[:2 * PAGE])                          # rewrite 0, 1 -> block 2
    await wr(h, 0x92, 4, b[2 * PAGE:])                          # rewrite 4, 5 -> block 2
    await ClockCycles(dut.clk, 2)
    assert int(dut.die_full.value) & 1, "die 0 should be out of free blocks"
    assert all(d == 0 for d, _ in h.map.values()), "mask should keep everything on die 0"

    def valid_in(blk):                                          # firmware: LBAs still in a block
        return sorted((r, lba) for lba, (d, r) in h.map.items() if d == 0 and r // 4 == blk)

    await fw_free(dut, 0, 3)                                    # reserve block for GC
    c = await fw_cmd(dut, h, 0, 0, 0, lba=0)                    # stale source: LBA 0 moved to block 2
    assert c == dict(op=0, fail=0, stale=1), f"stale copy: {c}"
    assert h.map[0][1] // 4 == 2, "a stale copy must not move the LBA"
    for blk in (0, 1):
        for row, lba in valid_in(blk):
            c = await fw_cmd(dut, h, 0, 0, row, lba=lba)
            assert c == dict(op=0, fail=0, stale=0), f"copy LBA {lba}: {c}"
            assert h.map[lba][1] // 4 != blk, f"LBA {lba} still in victim block {blk}"
        assert not valid_in(blk), f"block {blk} still holds valid pages"
        c = await fw_cmd(dut, h, 1, 0, blk * 4)                 # erase
        assert c == dict(op=1, fail=0, stale=0), f"erase block {blk}: {c}"
        assert not any(r // 4 == blk for r in models[0].mem), f"block {blk} not erased in the model"
        await fw_free(dut, 0, blk)

    more = pattern(7, 0x43)
    await wr(h, 0x93, 8, more)                                  # LBAs 8-14 into the reclaimed pages
    await ClockCycles(dut.clk, 2)
    assert int(dut.die_full.value) & 1, "7 reclaimed pages should be used up exactly"
    want = b[:2 * PAGE] + a[2 * PAGE:4 * PAGE] + b[2 * PAGE:] + a[6 * PAGE:] + more
    assert await rd(h, 0x94, 0, 15) == want, "data wrong after GC"
    check_dies(models, h, 0, want)
    dut._log.info(f"GC: 24 pages programmed into 16 pages of blocks; {len(h.stale)} stale events, "
                  f"{sum(1 for c in h.fwcpl if c['op'] == 0)} copies, {sum(1 for c in h.fwcpl if c['op'] == 1)} erases")
