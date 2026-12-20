"""cocotb tests for rtl/vec/vec_kvgather.sv (S6 F3): paged KV-cache gather / scatter.

A Python media model takes tagged page requests, waits a random read/program
time, and returns read beats out of order and interleaved across pages. Host
DMA ports have random backpressure. Checks: every page lands at base + i*PAGE
(gather) or at its LBA (scatter), never more than MAXOUT requests in flight,
error reporting, and how well requests overlap.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles

MAXOUT = 8


class Env:
    def __init__(self, dut, seed, t_media=(5, 40), stall=0.2, fail_lba=None):
        self.dut, self.rnd = dut, random.Random(seed)
        self.media, self.host = {}, {}                   # lba -> [beats]; addr -> beat
        self.t_media, self.stall, self.fail_lba = t_media, stall, fail_lba
        self.inflight, self.peak = {}, 0                 # tag -> job
        self.reqs = []                                   # lbas in request order
        self.tags = set()                                # every tag the engine issued

    def beats(self, shift):
        return 1 << shift

    async def run(self, shift):
        d, rnd = self.dut, self.rnd
        reading = []                                     # gather jobs: [tag, lba, ready_at, next_beat]
        wq = []                                          # scatter jobs waiting for data: [tag, lba, beats]
        cpl = []                                         # scatter completions: [due, tag, lba]
        rq = []                                          # host DMA read data queue
        cyc = 0
        d.mreq_ready.value = d.mrd_valid.value = d.mcpl_valid.value = 0
        d.dma_wready.value = d.dma_rready.value = d.dma_rdvalid.value = 0
        d.mwr_ready.value = 0
        while True:
            # drive inputs for this cycle
            d.mreq_ready.value = int(rnd.random() > self.stall)
            d.dma_wready.value = int(rnd.random() > self.stall)
            d.dma_rready.value = 1
            d.mwr_ready.value = int(rnd.random() > self.stall)
            ready = [j for j in reading if j[2] <= cyc]
            if ready:
                j = rnd.choice(ready)                    # interleave pages
                n = self.beats(shift)
                d.mrd_valid.value, d.mrd_tag.value = 1, j[0]
                d.mrd_data.value = self.media.get(j[1], [0] * n)[j[3]]
                d.mrd_last.value = int(j[3] == n - 1)
                d.mrd_fail.value = int(j[3] == n - 1 and j[1] == self.fail_lba)
            else:
                j = None
                d.mrd_valid.value = 0
            due = [c for c in cpl if c[0] <= cyc]
            c0 = due[0] if due else None
            d.mcpl_valid.value = int(c0 is not None)
            if c0:
                d.mcpl_tag.value, d.mcpl_fail.value = c0[1], int(c0[2] == self.fail_lba)
            if rq and rnd.random() > self.stall:
                d.dma_rdvalid.value, d.dma_rdata.value = 1, rq[0]
            else:
                d.dma_rdvalid.value = 0
            await RisingEdge(d.clk)
            cyc += 1
            assert cyc < 100_000, "command never finished (hung)"
            # sample handshakes
            if int(d.mreq_valid.value) and int(d.mreq_ready.value):
                tag, lba, wr = int(d.mreq_tag.value), int(d.mreq_lba.value), int(d.mreq_write.value)
                assert tag not in self.inflight, f"tag {tag} reused while in flight"
                self.inflight[tag] = lba
                self.tags.add(tag)
                self.peak = max(self.peak, len(self.inflight))
                self.reqs.append(lba)
                if wr:
                    wq.append([tag, lba, []])
                else:
                    reading.append([tag, lba, cyc + rnd.randint(*self.t_media), 0])
            if j is not None and int(d.mrd_ready.value):
                j[3] += 1
                if j[3] == self.beats(shift):
                    reading.remove(j)
                    del self.inflight[j[0]]
            if c0 is not None:
                cpl.remove(c0)
                del self.inflight[c0[1]]
            if int(d.dma_wvalid.value) and int(d.dma_wready.value):
                self.host[int(d.dma_waddr.value)] = int(d.dma_wdata.value)
            if int(d.dma_rvalid.value) and int(d.dma_rready.value):
                a, n = int(d.dma_raddr.value), int(d.dma_rlen.value) // 32
                rq += [self.host.get(a + 32 * k, 0) for k in range(n)]
            if int(d.dma_rdvalid.value) and int(d.dma_rdready.value):
                rq.pop(0)
            if int(d.mwr_valid.value) and int(d.mwr_ready.value):
                job = wq[0]
                job[2].append(int(d.mwr_data.value))
                if int(d.mwr_last.value):
                    assert len(job[2]) == self.beats(shift), "page length"
                    self.media[job[1]] = job[2]
                    wq.pop(0)
                    cpl.append([cyc + rnd.randint(*self.t_media), job[0], job[1]])
            if int(d.done.value):
                return cyc, int(d.done_err.value)


async def setup(dut, shift):
    cocotb.start_soon(Clock(dut.clk, 2.5, units="ns").start())
    for s in ("tbl_we", "cmd_valid", "mreq_ready", "mrd_valid", "mwr_ready", "mcpl_valid",
              "dma_wready", "dma_rready", "dma_rdvalid"):
        getattr(dut, s).value = 0
    dut.cfg_page_shift.value = shift
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)


async def load_table(dut, lbas):
    for i, l in enumerate(lbas):
        dut.tbl_we.value, dut.tbl_idx.value, dut.tbl_lba.value = 1, i, l
        await RisingEdge(dut.clk)
    dut.tbl_we.value = 0


async def command(dut, env, direction, lbas, base, shift):
    await load_table(dut, lbas)
    dut.cmd_valid.value, dut.cmd_dir.value = 1, direction
    dut.cmd_npages.value, dut.cmd_base.value = len(lbas), base
    task = cocotb.start_soon(env.run(shift))
    await RisingEdge(dut.clk)
    dut.cmd_valid.value = 0
    return await task


def page(rnd, n):
    return [rnd.getrandbits(256) for _ in range(n)]


@cocotb.test()
async def gather_out_of_order(dut):
    shift = 3                                            # 8 beats per page in this test
    await setup(dut, shift)
    env = Env(dut, seed=1)
    lbas = random.Random(1).sample(range(1000, 5000), 40)     # scattered block table
    for l in lbas:
        env.media[l] = page(env.rnd, 8)
    base = 0x1_0000_0000
    cyc, err = await command(dut, env, 0, lbas, base, shift)
    assert err == 0
    for i, l in enumerate(lbas):
        got = [env.host.get(base + i * 256 + 32 * k) for k in range(8)]
        assert got == env.media[l], f"page {i} (LBA {l}) not at base + {i}*PAGE"
    assert env.reqs == lbas, "requests must follow the block table order"
    assert env.peak <= MAXOUT, f"{env.peak} requests in flight"
    # performance contract (V1): with slow media the engine keeps all MAXOUT tags busy
    assert env.tags == set(range(MAXOUT)), f"tags used {sorted(env.tags)}, want all {MAXOUT}"
    assert env.peak == MAXOUT, f"peak {env.peak} in flight, want {MAXOUT}"
    dut._log.info(f"gather 40 pages: {cyc} cycles, peak {env.peak} in flight")


@cocotb.test()
async def scatter_then_gather(dut):
    shift = 3
    await setup(dut, shift)
    env = Env(dut, seed=2)
    rnd = random.Random(2)
    lbas = rnd.sample(range(0, 4096), 33)
    base = 0x2000_0000
    pages = [page(rnd, 8) for _ in lbas]
    for i, p in enumerate(pages):
        for k, b in enumerate(p):
            env.host[base + i * 256 + 32 * k] = b
    cyc, err = await command(dut, env, 1, lbas, base, shift)
    assert err == 0
    for i, l in enumerate(lbas):
        assert env.media.get(l) == pages[i], f"page {i} not written to LBA {l}"
    assert env.peak > 1, "programs should overlap"
    dut._log.info(f"scatter 33 pages: {cyc} cycles, peak {env.peak} programs in flight")
    base2 = 0x3000_0000                                  # read them back in reverse order
    cyc, err = await command(dut, env, 0, lbas[::-1], base2, shift)
    assert err == 0
    for i, p in enumerate(pages[::-1]):
        assert [env.host.get(base2 + i * 256 + 32 * k) for k in range(8)] == p, f"round trip page {i}"


@cocotb.test()
async def errors_reported(dut):
    shift = 2
    await setup(dut, shift)
    env = Env(dut, seed=3, fail_lba=77)
    lbas = [10, 77, 12]
    for l in lbas:
        env.media[l] = page(env.rnd, 4)
    _, err = await command(dut, env, 0, lbas, 0x1000, shift)
    assert err == 1, "a failed media read must set done_err"
    env2 = Env(dut, seed=4)
    _, err = await command(dut, env2, 0, [10, 12], 0x1000, shift)
    assert err == 0, "done_err must clear on the next command"


@cocotb.test()
async def overlap_hides_read_time(dut):
    """64 pages of 32 beats, read time 100-200 cycles: with 8 in flight the
    engine should approach one beat per clock instead of paying tR per page."""
    shift = 5
    await setup(dut, shift)
    env = Env(dut, seed=5, t_media=(100, 200), stall=0.0)
    lbas = list(range(64))
    for l in lbas:
        env.media[l] = page(env.rnd, 32)
    cyc, err = await command(dut, env, 0, lbas, 0, shift)
    beats = 64 * 32
    serial = 64 * (150 + 32)
    dut._log.info(f"gather 64 x 1 KiB pages, tR 100-200 cycles: {cyc} cycles for {beats} beats "
                  f"({beats / cyc:.2f} beats/clk); one page at a time would take ~{serial}")
    assert err == 0 and cyc < serial / 3, "requests did not overlap"
