"""cocotb tests for rtl/cxl/cxl_mem_ctrl.sv (S17): CXL.mem Type 3 back end, flash behind a DRAM page cache.

Python models: DRAM (line store, random latency and backpressure), flash (page store, random read and
program time, failure injection) and a host issuing MemRd / MemWr / MemWrPtl with random response
backpressure. A golden byte-level memory checks every read; after a flush, flash must hold exactly the
golden contents. Geometry under test: 4 sets x 2 ways x 4 lines (256 B pages), 64-page HDM range, so
evictions and dirty write-backs happen constantly.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles

SETS, WAYS, PL = 4, 2, 4
BASE = 0x1_0000_0000
NPAGES = 64
SIZE = NPAGES * PL * 64
FULL = (1 << 64) - 1


def pattern(page, off):
    return random.Random(page * 977 + off).getrandbits(512)


def merge(old, new, be):
    out = old
    for b in range(64):
        if (be >> b) & 1:
            m = 0xFF << (8 * b)
            out = (out & ~m) | (new & m)
    return out


class Env:
    def __init__(self, dut, seed, stall=0.25, t_dram=(1, 6), t_flash=(5, 30), fail_pages=(), wb_fail_pages=()):
        self.d, self.rnd = dut, random.Random(seed)
        self.stall, self.t_dram, self.t_flash = stall, t_dram, t_flash
        self.fail_pages, self.wb_fail_pages = set(fail_pages), set(wb_fail_pages)
        self.dram, self.flash = {}, {}
        self.golden = {}                                  # dpa line -> value
        self.flush_done = 0
        self.flash_reads = 0
        self.cyc = 0

    def flash_line(self, page, off):
        return self.flash[page][off] if page in self.flash else pattern(page, off)

    def gold(self, line):
        return self.golden.get(line, pattern(line // PL, line % PL))

    async def run_ops(self, ops, flush_at_end=False):
        """ops: list of (kind, hpa, data, be). Returns list of responses (poison, data) per op."""
        d, rnd = self.d, self.rnd
        dram_rsp = []                                    # [due, data]
        fill = None                                      # [page, ready_at, next]
        wb = None                                        # [page, beats]
        cpl = []                                         # [due, fail]
        results = []
        i, accepted, flush_req, flushing = 0, False, False, False
        while True:
            d.dram_req_ready.value = int(rnd.random() > self.stall)
            due = [r for r in dram_rsp if r[0] <= self.cyc]
            if due:
                d.dram_rsp_valid.value, d.dram_rsp_rdata.value = 1, due[0][1]
                dram_rsp.remove(due[0])
            else:
                d.dram_rsp_valid.value = 0
            d.fl_req_ready.value = int(rnd.random() > self.stall)
            if fill and fill[1] <= self.cyc and rnd.random() > self.stall:
                pg, nx = fill[0], fill[2]
                d.fl_rd_valid.value, d.fl_rd_data.value = 1, self.flash_line(pg, nx)
                d.fl_rd_last.value = int(nx == PL - 1)
                d.fl_rd_fail.value = int(nx == PL - 1 and pg in self.fail_pages)
            else:
                d.fl_rd_valid.value = 0
            d.fl_wr_ready.value = int(rnd.random() > self.stall)
            c0 = cpl[0] if cpl and cpl[0][0] <= self.cyc else None
            d.fl_cpl_valid.value = int(c0 is not None)
            d.fl_cpl_fail.value = int(bool(c0 and c0[1]))
            if i < len(ops) and not accepted:
                kind, hpa, data, be = ops[i]
                d.m2s_valid.value, d.m2s_write.value = 1, int(kind != "rd")
                d.m2s_addr.value, d.m2s_tag.value = hpa, i & 0xFFFF
                d.m2s_data.value, d.m2s_be.value = data, be
            else:
                d.m2s_valid.value = 0
            d.drs_ready.value = int(rnd.random() > self.stall)
            d.ndr_ready.value = int(rnd.random() > self.stall)
            d.cfg_flush.value = int(flush_req)
            flush_req = False
            await RisingEdge(d.clk)
            self.cyc += 1
            assert self.cyc < 400_000, "hung"
            if int(d.dram_req_valid.value) and int(d.dram_req_ready.value):
                ln = int(d.dram_req_line.value)
                if int(d.dram_req_write.value):
                    self.dram[ln] = merge(self.dram.get(ln, 0), int(d.dram_req_wdata.value), int(d.dram_req_wbe.value))
                else:
                    dram_rsp.append([self.cyc + rnd.randint(*self.t_dram), self.dram.get(ln, 0)])
            if int(d.fl_req_valid.value) and int(d.fl_req_ready.value):
                assert fill is None and wb is None, "overlapping flash jobs"
                pg = int(d.fl_req_page.value)
                if int(d.fl_req_write.value):
                    wb = [pg, []]
                else:
                    fill = [pg, self.cyc + rnd.randint(*self.t_flash), 0]
                    self.flash_reads += 1
            if fill and int(d.fl_rd_valid.value) and int(d.fl_rd_ready.value):
                fill[2] += 1
                if fill[2] == PL:
                    fill = None
            if wb and int(d.fl_wr_valid.value) and int(d.fl_wr_ready.value):
                wb[1].append(int(d.fl_wr_data.value))
                if int(d.fl_wr_last.value):
                    assert len(wb[1]) == PL, "write-back length"
                    failed = wb[0] in self.wb_fail_pages
                    if not failed:
                        self.flash[wb[0]] = wb[1]
                    cpl.append([self.cyc + rnd.randint(*self.t_flash), failed])
                    wb = None
            if c0 is not None:
                cpl.remove(c0)
            if i < len(ops) and not accepted and int(d.m2s_valid.value) and int(d.m2s_ready.value):
                accepted = True
            if int(d.drs_valid.value) and int(d.drs_ready.value):
                assert accepted and ops[i][0] == "rd", "unexpected DRS"
                assert int(d.drs_tag.value) == i & 0xFFFF, "DRS tag"
                results.append((int(d.drs_poison.value), int(d.drs_data.value)))
                i, accepted = i + 1, False
            if int(d.ndr_valid.value) and int(d.ndr_ready.value):
                assert accepted and ops[i][0] != "rd", "unexpected NDR"
                assert int(d.ndr_tag.value) == i & 0xFFFF, "NDR tag"
                results.append((0, None))
                i, accepted = i + 1, False
            if int(d.flush_done.value):
                self.flush_done += 1
                return results
            if i == len(ops) and not fill and not wb and not cpl:
                if flushing:
                    continue
                if not flush_at_end:
                    return results
                flush_at_end, flush_req, flushing = False, True, True


async def setup(dut, enable=1, base=BASE, size=SIZE, clock=True):
    if clock:                                            # once per test: the clock dies with the test
        cocotb.start_soon(Clock(dut.clk, 2.5, units="ns").start())
    for s in ("m2s_valid", "drs_ready", "ndr_ready", "dram_req_ready", "dram_rsp_valid", "fl_req_ready",
              "fl_rd_valid", "fl_wr_ready", "fl_cpl_valid", "fl_cpl_fail", "cfg_flush", "fl_rd_last", "fl_rd_fail"):
        getattr(dut, s).value = 0
    dut.cfg_enable.value, dut.cfg_hdm_base.value, dut.cfg_hdm_size.value = enable, base, size
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


def hpa(line):
    return BASE + line * 64


def check_reads(env, ops, res, poison_pages=()):
    """Replay ops on the golden model in order; check each read."""
    for (kind, a, data, be), (poison, val) in zip(ops, res):
        line = (a - BASE) // 64
        in_range = BASE <= a < BASE + SIZE
        page = line // PL
        bad = (not in_range) or page in poison_pages
        if kind == "rd":
            if bad:
                assert poison == 1 and val == 0, f"line {line}: expected poison"
            else:
                assert poison == 0, f"line {line}: unexpected poison"
                assert val == env.gold(line), f"line {line}: data mismatch"
        elif not bad:
            env.golden[line] = merge(env.gold(line), data, be)


@cocotb.test()
async def read_miss_then_hit(dut):
    await setup(dut)
    env = Env(dut, 1)
    ops = [("rd", hpa(5), 0, 0), ("rd", hpa(5), 0, 0), ("rd", hpa(6), 0, 0)]
    res = await env.run_ops(ops)
    check_reads(env, ops, res)
    assert int(dut.st_miss.value) == 1 and int(dut.st_hit.value) == 2, "line 6 shares line 5's page: one miss, two hits"
    assert env.flash_reads == 1


@cocotb.test()
async def random_read_write_with_evictions(dut):
    for seed in (2, 3, 4):
        await setup(dut, clock=(seed == 2))
        env = Env(dut, seed)
        rnd = random.Random(seed)
        ops = []
        for _ in range(500):
            line = rnd.randrange(NPAGES * PL) if rnd.random() < 0.6 else rnd.randrange(3 * PL)   # some locality
            r = rnd.random()
            if r < 0.5:
                ops.append(("rd", hpa(line), 0, 0))
            elif r < 0.8:
                ops.append(("wr", hpa(line), rnd.getrandbits(512), FULL))
            else:
                ops.append(("wrp", hpa(line), rnd.getrandbits(512), rnd.getrandbits(64)))
        res = await env.run_ops(ops, flush_at_end=True)
        check_reads(env, ops, res)
        assert env.flush_done == 1
        hits, misses = int(dut.st_hit.value), int(dut.st_miss.value)
        assert hits + misses == len(ops), "every in-range request is a hit or a miss"
        assert misses > 50 and int(dut.st_wb.value) > 20, "geometry should force evictions and write-backs"
        for page in range(NPAGES):                       # after the flush, flash == golden
            for off in range(PL):
                assert env.flash_line(page, off) == env.gold(page * PL + off), f"page {page} line {off} after flush"
        dut._log.info(f"seed {seed}: {hits} hits, {misses} misses, {int(dut.st_wb.value)} write-backs, {env.cyc} cycles")


@cocotb.test()
async def out_of_range_and_disabled(dut):
    await setup(dut)
    env = Env(dut, 5)
    ops = [("rd", BASE - 64, 0, 0), ("rd", BASE + SIZE, 0, 0), ("wr", BASE + SIZE + 64, 123, FULL),
           ("rd", hpa(1), 0, 0)]
    res = await env.run_ops(ops)
    check_reads(env, ops, res)
    assert int(dut.st_err.value) == 3 and env.flash_reads == 1
    await setup(dut, enable=0, clock=False)
    env = Env(dut, 6)
    res = await env.run_ops([("rd", hpa(1), 0, 0)])
    assert res[0][0] == 1 and env.flash_reads == 0, "disabled mode must poison and not touch flash"


@cocotb.test()
async def fill_failure_poisons_and_is_not_cached(dut):
    await setup(dut)
    env = Env(dut, 7, fail_pages={3})
    ops = [("rd", hpa(3 * PL), 0, 0), ("rd", hpa(3 * PL + 1), 0, 0), ("wr", hpa(3 * PL), 55, FULL), ("rd", hpa(0), 0, 0)]
    res = await env.run_ops(ops)
    check_reads(env, ops, res, poison_pages={3})
    assert env.flash_reads == 4, "a failed page is retried, never served from cache"
    assert int(dut.st_err.value) == 3
    env.fail_pages.clear()                               # media recovers (e.g. after read retry tables)
    ops = [("rd", hpa(3 * PL + 2), 0, 0)]
    res = await env.run_ops(ops)
    check_reads(env, ops, res)


@cocotb.test()
async def flush_writes_back_dirty_pages_once(dut):
    await setup(dut)
    env = Env(dut, 8)
    ops = [("wr", hpa(p * PL + 1), 1000 + p, FULL) for p in (0, 1, 2)] + [("rd", hpa(9 * PL), 0, 0)]
    res = await env.run_ops(ops, flush_at_end=True)
    check_reads(env, ops, res)
    assert env.flush_done == 1 and int(dut.st_wb.value) == 3, "three dirty pages written back"
    for p in (0, 1, 2):
        assert env.flash[p][1] == 1000 + p
    wb0 = int(dut.st_wb.value)
    await env.run_ops([], flush_at_end=True)
    assert int(dut.st_wb.value) == wb0, "a second flush has nothing to write"


@cocotb.test()
async def write_back_failure_is_counted(dut):
    await setup(dut)
    env = Env(dut, 9, wb_fail_pages={0})
    ops = [("wr", hpa(1), 77, FULL)]
    await env.run_ops(ops, flush_at_end=True)
    assert int(dut.st_wb.value) == 1 and int(dut.st_err.value) == 1, "failed write-back must be reported"
