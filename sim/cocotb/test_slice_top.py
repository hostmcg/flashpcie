"""End-to-end slice test (R6): NVMe host -> nvme_ctrl -> block buffer -> lun_sched -> 8 NAND dies.

slice_top maps log-structured: each written block goes to the next free page of
the next free die, and the L2P table is updated when the program passes. A
monitor records the map events slice_top sends to firmware; each test checks the
data the host reads back and also that each mapped page in the die models holds
that LBA's data, so a mapping bug can't hide behind a symmetric one on the read path.
"""
import ctypes
import os
import struct
import subprocess

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge, FallingEdge, ReadOnly
from cocotb.utils import get_sim_time

from nand_model import NandModel, RbBus
from test_nvme_ctrl import Host, enable, make_io_queues

DIES, PAGE = 8, 4096


async def bring_up(dut, t_r_ns=4000, t_prog_ns=8000, mask=0xFF, free=None, strobe=2, ddr=0, t_ddr=1,
                   feat_allow=0xFFFF):
    """free: {die: [blocks]} firmware hands the allocator at start (default: blocks 0-7 on every die)."""
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())       # 100 MHz NAND-side clock in v0
    for s in ("reg_wr", "reg_rd", "reg_addr", "reg_wdata"):
        getattr(dut, s).value = 0
    for sig, v in dict(t_wp=strobe, t_wh=strobe, t_rp=strobe, t_reh=strobe, t_whr=8, t_wb=10).items():
        getattr(dut, sig).value = v
    dut.plane_shift.value = 2                                       # 4 pages per block in the model
    dut.alloc_mask.value = mask
    dut.ddr_en.value, dut.t_ddr.value, dut.dqs_i.value = ddr, t_ddr, 0
    dut.feat_allow.value = feat_allow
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
            if hasattr(h, "prog"):
                h.prog[new[0]] += 1
            if hasattr(h, "on_map"):
                h.on_map(lba, new, old)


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


async def slow_media_32k(dut, ddr):
    """32 KiB (one block per die) with tPROG 2 ms and tR 400 us. Returns (write us, read us)."""
    h, models = await bring_up(dut, t_r_ns=400_000, t_prog_ns=2_000_000, ddr=ddr)
    n, lba = 8, 0
    data = pattern(n, 0x3C + ddr)
    t0 = get_sim_time("ns")
    await wr(h, 0x70, lba, data)
    t1 = get_sim_time("ns")
    assert await rd(h, 0x71, lba, n) == data, "read-back mismatch"
    t2 = get_sim_time("ns")
    check_dies(models, h, lba, data)
    return (t1 - t0) / 1000, (t2 - t1) / 1000


@cocotb.test()
async def overlap_with_slow_media(dut):
    """SDR page transfers (164 us per 4 KiB in the model) with tPROG 2 ms and tR 400 us:
    with a buffer per die the program and read times overlap across dies."""
    w, r = await slow_media_32k(dut, ddr=0)
    dut._log.info(f"slow media, SDR, 32 KiB: write {w:.0f} us, read {r:.0f} us")


@cocotb.test()
async def ddr_with_slow_media(dut):
    """Same as above with NV-DDR page data (one byte per clock: 41 us per 4 KiB)."""
    w, r = await slow_media_32k(dut, ddr=1)
    dut._log.info(f"slow media, DDR, 32 KiB: write {w:.0f} us ({32768 / w:.0f} MB/s), "
                  f"read {r:.0f} us ({32768 / r:.0f} MB/s)")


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


@cocotb.test()
async def nvme_filter_end_to_end(dut):
    """Vendor FILTER (0xC1): NVMe command -> NAND reads -> vec_filter -> results to host.
    16 KiB of int32 records written normally, then scanned with SELECT and BITMAP."""
    import random as _r
    h, models = await bring_up(dut, ddr=1)
    rnd = _r.Random(11)
    n = 4                                                       # blocks: 4096 records
    recs = [rnd.randrange(-1000, 1000) & 0xFFFFFFFF for _ in range(1024 * n)]
    data = b"".join(struct.pack("<I", v) for v in recs)
    await wr(h, 0xA0, 200, data)
    lo, hi = (-20) & 0xFFFFFFFF, 30                             # -20 <= x <= 30
    sel = [v for v in recs if -20 <= (v - (1 << 32) if v >> 31 else v) <= 30]
    res = 0xE0000
    h.mem[res:res + 4096] = bytes(4096)
    await h.submit(0xC1, 0xA1, q=1, nsid=1, prp1=res, cdw10=200, cdw12=n - 1, cdw13=7, cdw14=lo, cdw15=hi)
    c = await h.completion(1, timeout=5_000_000)
    assert c["sc"] == 0, f"FILTER: {c}"
    assert c["dw0"] == len(sel), f"matches {c['dw0']} vs {len(sel)}"
    assert c["dw1"] == len(sel), f"result dwords {c['dw1']}"
    got = [struct.unpack("<I", h.mem[res + 4 * i:res + 4 * i + 4])[0] for i in range(len(sel))]
    assert got == sel, "SELECT results differ from the Python reference"
    h.mem[res:res + 4096] = bytes(4096)                         # BITMAP mode
    await h.submit(0xC1, 0xA2, q=1, nsid=1, prp1=res, cdw10=200, cdw12=n - 1, cdw13=(1 << 4) | 7,
                   cdw14=lo, cdw15=hi)
    c = await h.completion(1, timeout=5_000_000)
    assert c["sc"] == 0 and c["dw0"] == len(sel) and c["dw1"] == 1024 * n // 32, f"BITMAP: {c}"
    bits = int.from_bytes(bytes(h.mem[res:res + 1024 * n // 8]), "little")
    want = sum(1 << i for i, v in enumerate(recs) if -20 <= (v - (1 << 32) if v >> 31 else v) <= 30)
    assert bits == want, "BITMAP differs from the Python reference"
    c = await io(h, 0xC1, 0xA3, prp1=res, cdw10=200, cdw12=0)   # no predicate
    assert c["sc"] == 0x02, f"FILTER with no predicate should be Invalid Field: {c}"
    dut._log.info(f"FILTER over {n * 4} KiB: {len(sel)} of {len(recs)} records matched, SELECT and BITMAP checked")


@cocotb.test()
async def nvme_kv_gather_end_to_end(dut):
    """Vendor KV GATHER (0xC2): 4 KV pages of 16 KiB (4 LBAs each) written to scattered
    LBA runs, then gathered in block-table order into one contiguous 64 KiB host buffer."""
    import random as _r
    h, models = await bring_up(dut, ddr=1)
    rnd = _r.Random(12)
    runs = rnd.sample(range(10, 200), 4)                       # KV page k lives at LBA 4*runs[k]
    kv = [pattern(4, 0x50 + k) for k in range(4)]
    for k, r in enumerate(runs):
        await wr(h, 0xB0 + k, 4 * r, kv[k])
    order = [2, 0, 3, 1]                                        # the sequence's block table
    table = 0xD0000
    for i, k in enumerate(order):
        h.w32(table + 4 * i, 4 * runs[k])
    dst = [0x100000 - 0x40000 + 0x1000 * j for j in range(16)]   # 16 host pages, contiguous
    for a in dst:
        h.mem[a:a + PAGE] = bytes(PAGE)
    lst = 0x59000
    for j, a in enumerate(dst[1:]):
        h.mem[lst + 8 * j:lst + 8 * j + 8] = struct.pack("<Q", a)
    t0 = get_sim_time("ns")
    c = await io(h, 0xC2, 0xB8, prp1=dst[0], prp2=lst, cdw10=table, cdw12=15, cdw13=2)
    dt = (get_sim_time("ns") - t0) / 1000
    assert c["sc"] == 0, f"KV GATHER: {c}"
    got = b"".join(bytes(h.mem[a:a + PAGE]) for a in dst)
    assert got == b"".join(kv[k] for k in order), "gathered buffer is not the KV pages in table order"
    # checks: an entry past the namespace, and a length that is not whole entries
    h.w32(table + 4, 4096 - 2)
    c = await io(h, 0xC2, 0xB9, prp1=dst[0], prp2=lst, cdw10=table, cdw12=15, cdw13=2)
    assert c["sc"] == 0x80, f"table entry out of range should be LBA Out of Range: {c}"
    c = await io(h, 0xC2, 0xBA, prp1=dst[0], prp2=lst, cdw10=table, cdw12=14, cdw13=2)
    assert c["sc"] == 0x02, f"15 blocks with 4-block entries should be Invalid Field: {c}"
    dut._log.info(f"KV GATHER: 4 scattered 16 KiB pages -> one 64 KiB buffer in table order, {dt:.0f} us")


@cocotb.test()
async def nvme_kv_scatter_then_gather(dut):
    """Vendor KV SCATTER (0xC3) writes a contiguous 64 KiB host buffer to 4 scattered
    16 KiB runs named by a block table; KV GATHER (0xC2) with the same table reads it back."""
    import random as _r
    h, models = await bring_up(dut, ddr=1)
    rnd = _r.Random(13)
    runs = rnd.sample(range(10, 200), 4)
    table = 0xD0000
    for i, r in enumerate(runs):
        h.w32(table + 4 * i, 4 * r)
    data = pattern(16, 0x61)
    src = [0xC0000 + 0x1000 * j for j in range(16)]
    for j, a in enumerate(src):
        h.mem[a:a + PAGE] = data[PAGE * j:PAGE * (j + 1)]
    lst = 0x58000
    for j, a in enumerate(src[1:]):
        h.mem[lst + 8 * j:lst + 8 * j + 8] = struct.pack("<Q", a)
    c = await io(h, 0xC3, 0xC0, prp1=src[0], prp2=lst, cdw10=table, cdw12=15, cdw13=2)
    assert c["sc"] == 0, f"KV SCATTER: {c}"
    for i, r in enumerate(runs):                                # each KV page landed on its run
        got = await rd(h, 0xC1 + i, 4 * r, 4, base=0x80000, lst=0x5A000)
        assert got == data[16384 * i:16384 * (i + 1)], f"KV page {i} not at LBA {4 * r}"
    dst = [0xA0000 + 0x1000 * j for j in range(16)]
    for a in dst:
        h.mem[a:a + PAGE] = bytes(PAGE)
    lst2 = 0x59000
    for j, a in enumerate(dst[1:]):
        h.mem[lst2 + 8 * j:lst2 + 8 * j + 8] = struct.pack("<Q", a)
    c = await io(h, 0xC2, 0xC8, prp1=dst[0], prp2=lst2, cdw10=table, cdw12=15, cdw13=2)
    assert c["sc"] == 0, f"KV GATHER: {c}"
    assert b"".join(bytes(h.mem[a:a + PAGE]) for a in dst) == data, "scatter -> gather round trip differs"
    dut._log.info("KV SCATTER then GATHER: 64 KiB round trip through 4 scattered 16 KiB runs")


@cocotb.test()
async def feature_control_matrix(dut):
    """S11 defeature: turning one feature off leaves the others and plain I/O working;
    a SKU strap removes features the host can't turn back on; NV-DDR off falls back to
    SDR with the same data; the lock holds."""
    h, models = await bring_up(dut, ddr=1)
    c = await h.cmd(0x0A, 0xD0, cdw10=0xC1)
    assert c["dw0"] == 0x00370037, f"slice build: FILTER, GATHER, SCATTER, NV-DDR, multi-plane: {c['dw0']:#x}"
    data = pattern(4, 0x71)
    await wr(h, 0xD1, 40, data)
    table = 0xD0000
    h.w32(table, 40)

    async def filt(cid):
        h.mem[0xE0000:0xE1000] = bytes(PAGE)
        return await io(h, 0xC1, cid, prp1=0xE0000, cdw10=40, cdw12=3, cdw13=5, cdw14=0)

    async def gather(cid):                                      # one 4-block entry -> 16 KiB
        dst = [0xA0000 + 0x1000 * j for j in range(4)]
        for j, a in enumerate(dst[1:]):
            h.mem[0x59000 + 8 * j:0x59008 + 8 * j] = struct.pack("<Q", a)
        c = await io(h, 0xC2, cid, prp1=dst[0], prp2=0x59000, cdw10=table, cdw12=3, cdw13=2)
        return c, b"".join(bytes(h.mem[a:a + PAGE]) for a in dst)

    assert (await filt(0xD2))["sc"] == 0, "FILTER on"
    c = await h.cmd(0x09, 0xD3, cdw10=0xC0, cdw11=0x0036)      # FILTER off, rest on
    assert c["sc"] == 0 and int(dut.feat_eff.value) == 0x0036, c
    assert (await filt(0xD4))["sc"] == 0x01, "disabled FILTER must be Invalid Opcode"
    c, got = await gather(0xD5)
    assert c["sc"] == 0 and got == data, "KV GATHER must keep working with FILTER off"
    assert await rd(h, 0xD6, 40, 4) == data, "plain Read with FILTER off"
    await h.cmd(0x09, 0xD7, cdw10=0xC0, cdw11=0x0037)
    assert (await filt(0xD8))["sc"] == 0, "FILTER back on"

    dut.feat_allow.value = 0xFFE8                               # SKU: no vendor commands, no NV-DDR
    await ClockCycles(dut.clk, 2)
    assert int(dut.feat_eff.value) == 0x0020
    c = await h.cmd(0x09, 0xD9, cdw10=0xC0, cdw11=0x0037)
    assert c["sc"] == 0x02, f"host can't enable what the SKU strap removed: {c}"
    assert (await filt(0xDA))["sc"] == 0x01 and (await gather(0xDB))[0]["sc"] == 0x01
    d2 = pattern(4, 0x72)                                       # NV-DDR off: SDR transfers, same data
    await wr(h, 0xDC, 80, d2)
    assert await rd(h, 0xDD, 80, 4) == d2, "SDR fallback data"
    dut.feat_allow.value = 0xFFFF
    c = await h.cmd(0x09, 0xDE, cdw10=0xC0, cdw11=(1 << 31) | 0x0013)   # lock a profile: FILTER, GATHER, NV-DDR
    assert c["sc"] == 0 and int(dut.feat_eff.value) == 0x0013
    c = await h.cmd(0x09, 0xDF, cdw10=0xC0, cdw11=0x0037)
    assert c["sc"] == 0x0C, f"locked: {c}"
    dut._log.info("feature control: per-feature off/on, SKU strap, NV-DDR fallback and lock all checked")


# ---------------------------------------------------------------------------
# Sustained load: random overwrites with a background firmware GC model.

PPB, BLOCKS = 4, 8                                              # model geometry per die


class Firmware:
    """Drives slice_top's GC ports with the real firmware, fw/gc/slice_gc.c
    (built as a shared library and called through ctypes). The C code decides;
    this class only carries out its actions on the DUT and reports map events
    and completions back. Policy: greedy victim, one reserve block per die, GC on
    a die when its queued free blocks drop to 1, with the die masked from host
    writes while it is collected."""
    GC_LOW = 1

    class Act(ctypes.Structure):
        _fields_ = [("kind", ctypes.c_int32), ("die", ctypes.c_int32), ("blk", ctypes.c_int32),
                    ("row", ctypes.c_int32), ("lba", ctypes.c_uint32), ("mask", ctypes.c_uint32)]

    def __init__(self, dut, h, dies):
        here = os.path.dirname(os.path.abspath(__file__))
        gcdir = os.path.join(here, "..", "..", "fw", "gc")
        subprocess.run(["make", "-s", "-C", gcdir, "libslice_gc.so"], check=True)
        self.lib = ctypes.CDLL(os.path.join(gcdir, "libslice_gc.so"))
        self.lib.gc_next.restype = Firmware.Act
        self.lib.gc_sizeof.restype = ctypes.c_size_t
        self.g = ctypes.create_string_buffer(self.lib.gc_sizeof())
        assert self.lib.gc_init(self.g, len(dies), BLOCKS, PPB, self.GC_LOW) == 0
        self.dut, self.h = dut, h
        self.copies = self.erases = self.stale_copies = 0
        self.stop = False
        h.on_map = lambda lba, new, old: self.lib.gc_on_map(
            self.g, lba, new[0], new[1], int(old is not None), old[0] if old else 0, old[1] if old else 0)

    def queued(self, d):
        return self.lib.gc_queued(self.g, d)

    @property
    def busy(self):
        return bool(self.lib.gc_busy(self.g))

    async def idle(self, d):                                    # die d's buffer free (nothing in flight)
        while True:
            await FallingEdge(self.dut.clk)
            self.dut.fw_cmd_die.value = d
            await ReadOnly()
            if int(self.dut.fw_cmd_ready.value):
                await FallingEdge(self.dut.clk)                 # leave the read-only phase
                return

    async def step(self):
        """Carry out firmware actions until it has none; True if it did anything."""
        did = False
        while True:
            a = self.lib.gc_next(self.g)
            if a.kind == 0:
                return did
            did = True
            if a.kind == 1:
                await fw_free(self.dut, a.die, a.blk)
            elif a.kind == 2:
                await FallingEdge(self.dut.clk)
                self.dut.alloc_mask.value = a.mask
            elif a.kind == 3:
                await self.idle(a.die)
            elif a.kind == 4:
                c = await fw_cmd(self.dut, self.h, 0, a.die, a.row, lba=a.lba)
                assert not c["fail"], f"GC copy failed: {c}"
                self.copies += 1
                self.stale_copies += c["stale"]
                if c["stale"]:
                    self.h.prog[a.die] += 1
                self.lib.gc_on_cpl(self.g, 0, c["fail"], c["stale"])
            elif a.kind == 5:
                c = await fw_cmd(self.dut, self.h, 1, a.die, a.row)
                assert not c["fail"], f"erase failed: {c}"
                self.erases += 1
                self.lib.gc_on_cpl(self.g, 1, c["fail"], 0)
            assert self.lib.gc_check(self.g) == 0, "firmware counts inconsistent"

    async def start(self):
        await self.step()                                       # initial free blocks + mask

    async def run(self):
        while not self.stop:
            await ClockCycles(self.dut.clk, 50)
            await self.step()


def policy_model_wa(lbas, writes, seed=7, lbas_seq=None):
    """Same policy, no RTL: 2 dies x 8 blocks x 4 pages, one reserve per die,
    host writes rotate across dies (the masked die is skipped), greedy GC at
    queued <= 1. Long runs give the small-geometry expectation."""
    import random
    rnd = random.Random(seed)
    dies = (0, 1)
    loc, content = {}, {}                                       # lba -> (d, blk); (d, blk) -> set(lba)
    free = {d: list(range(BLOCKS - 1)) for d in dies}
    reserve = {d: BLOCKS - 1 for d in dies}
    open_ = {d: None for d in dies}
    fill = {}
    closed = {d: [] for d in dies}
    progs, nxt = 0, 0

    def place(d, lba):
        nonlocal progs
        if open_[d] is None:
            open_[d] = free[d].pop(0); fill[(d, open_[d])] = 0; content[(d, open_[d])] = set()
        b = open_[d]
        old = loc.get(lba)
        if old:
            content[old].discard(lba)
        loc[lba] = (d, b); content[(d, b)].add(lba); fill[(d, b)] += 1; progs += 1
        if fill[(d, b)] == PPB:
            closed[d].append(b); open_[d] = None

    def space(d):
        return open_[d] is not None or free[d]

    def gc(d):
        v = min(closed[d], key=lambda b: len(content[(d, b)]))
        if len(content[(d, v)]) == PPB:
            return False
        used = False
        if not free[d]:
            free[d].append(reserve[d]); used = True
        for lba in sorted(content[(d, v)]):
            place(d, lba)
        closed[d].remove(v)
        if used:
            reserve[d] = v
        else:
            free[d].append(v)
        return True

    def host(lba):
        nonlocal nxt
        for k in range(2):
            d = dies[(nxt + k) % 2]
            if space(d):
                place(d, lba); nxt = (d + 1) % 2
                break
        for d in dies:
            while len(free[d]) <= 1 and closed[d]:
                if not gc(d):
                    break

    for lba in range(lbas):
        host(lba)
    p0 = progs
    for i in range(writes):
        host(lbas_seq[i] if lbas_seq else rnd.randrange(lbas))
    return (progs - p0) / writes


@cocotb.test()
async def sustained_random_overwrite_with_gc(dut):
    """Random 4 KiB overwrites over 32 LBAs on 2 dies x 8 blocks x 4 pages (64 pages,
    100% over-provisioning, which this tiny geometry needs: 2 reserve + 2 open
    blocks out of 16) while the C firmware (fw/gc) garbage-collects in the background.
    Every read is checked against a host-side shadow copy. Strobes at 1 cycle
    halve the page transfer time to keep the run short."""
    import random
    rnd = random.Random(2026)
    L, N = 32, 48
    h, models = await bring_up(dut, mask=0x03, free={}, strobe=1)
    h.prog = {0: 0, 1: 0}
    fw = Firmware(dut, h, (0, 1))
    await fw.start()
    gc_task = cocotb.start_soon(fw.run())
    shadow = {}

    def blk(lba, gen):
        return bytes(((i * 7) ^ lba ^ (gen * 31) ^ (i >> 8)) & 0xFF for i in range(PAGE))

    async def write(lba, gen):
        await wr(h, 0x10 + gen % 0x40, lba, blk(lba, gen), base=0x80000 + (gen % 4) * 0x1000)
        shadow[lba] = blk(lba, gen)

    for lba in range(L):                                        # sequential fill
        await write(lba, 0)
    p0 = sum(h.prog.values())
    checks = 0
    for i in range(1, N + 1):
        await write(rnd.randrange(L), i)
        if i % 8 == 0:
            lba = rnd.randrange(L)
            assert await rd(h, 0x7F, lba, 1) == shadow[lba], f"LBA {lba} wrong after {i} random writes"
            checks += 1
    for _ in range(2000):                                       # let pending GC finish, as the model does
        await ClockCycles(dut.clk, 100)
        if not fw.busy and all(fw.queued(d) > fw.GC_LOW for d in (0, 1)):
            break
    fw.stop = True
    await gc_task
    nand_progs = sum(m.log.count(0x10) for m in models)
    assert nand_progs == sum(h.prog.values()), f"NAND saw {nand_progs} programs, map events say {sum(h.prog.values())}"
    for lba in range(0, L, 4):                                  # final full check, 16 KiB at a time
        n = min(4, L - lba)
        checks += 1
        assert await rd(h, 0x7E, lba, n) == b"".join(shadow[x] for x in range(lba, lba + n)), f"LBAs {lba}+ wrong"
    progs = sum(h.prog.values()) - p0
    wa = progs / N
    seq, r = [], random.Random(2026)                            # the LBAs this test wrote
    for i in range(1, N + 1):
        seq.append(r.randrange(L))
        if i % 8 == 0:
            r.randrange(L)
    exact = policy_model_wa(L, N, lbas_seq=seq)
    short = [policy_model_wa(L, N, seed) for seed in range(200)]
    lo, hi = min(short), max(short)
    steady = policy_model_wa(L, 20000)
    dut._log.info(f"sustained: {N} random writes, {progs} NAND programs -> WA {wa:.2f}; "
                  f"{fw.copies} GC copies ({fw.stale_copies} stale), {fw.erases} erases, {checks} read checks. "
                  f"Same policy without RTL: this LBA sequence {exact:.2f}; {N}-write runs WA {sum(short) / len(short):.2f} "
                  f"(range {lo:.2f}-{hi:.2f}, 200 seeds); steady state {steady:.2f}")
    # Background GC runs later than the model's instant GC, so more pages have gone
    # stale by the time a victim is copied: expect at or a little below the model.
    assert 0.9 * lo <= wa <= hi, f"RTL+firmware WA {wa:.2f} outside the policy model's range {lo:.2f}-{hi:.2f}"


@cocotb.test()
async def vendor_command_argument_errors(dut):
    """Every argument check on FILTER (C1h), KV GATHER (C2h) and KV SCATTER (C3h) returns its NVMe status
    without touching the media (V1 coverage closure: only one check per command had a test)."""
    h, models = await bring_up(dut)
    buf, table = 0xE0000, 0xD0000
    for i in range(8):
        h.w32(table + 4 * i, 4 * (10 + i))
    cmds_before = sum(len(m.log) for m in models)           # every NAND command byte the dies saw
    cases = []
    for opc, name in ((0xC1, "FILTER"), (0xC2, "GATHER"), (0xC3, "SCATTER")):
        base = dict(prp1=buf, cdw10=(64 if opc == 0xC1 else table), cdw12=3,
                    cdw13=(7 if opc == 0xC1 else 2), cdw14=0, cdw15=10)
        cases += [
            (f"{name} namespace 2", opc, dict(base, nsid=2), 0x0B),
            (f"{name} 32 blocks", opc, dict(base, cdw12=32), 0x02),
            (f"{name} buffer not 4 KiB aligned", opc, dict(base, prp1=buf + 0x200), 0x02),
        ]
        if opc != 0xC1:
            cases += [
                (f"{name} table not dword aligned", opc, dict(base, cdw10=table + 2), 0x02),
                (f"{name} partial table entry", opc, dict(base, cdw12=2), 0x02),
            ]
    cases += [("FILTER past the namespace", 0xC1, dict(prp1=buf, cdw10=4090, cdw12=7, cdw13=7), 0x80)]
    for i, (what, opc, args, sc) in enumerate(cases):
        nsid = args.pop("nsid", 1)
        await h.submit(opc, 0xC0 + i, q=1, nsid=nsid, **args)
        c = await h.completion(1, timeout=200_000)
        assert c["sct"] == 0 and c["sc"] == sc, f"{what}: expected sc {sc:#x}, got {c}"
    assert sum(len(m.log) for m in models) == cmds_before, "a rejected command reached the media"
    dut._log.info(f"{len(cases)} vendor-command argument checks return the right status")
