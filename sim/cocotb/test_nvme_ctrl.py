"""cocotb tests for rtl/host_nvme/nvme_ctrl.sv with a Python NVMe host model.

The host owns a sparse byte memory; a DMA responder serves the controller's
reads and writes from it, the way the PCIe hard IP + MCDMA will on hardware.
"""
import struct

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ClockCycles

ASQ, ACQ, BUF = 0x10000, 0x20000, 0x30000
QSIZE = 8


IOCQ, IOSQ = 0x40000, 0x50000


class Host:
    def __init__(self, dut):
        self.dut, self.mem, self.irqs, self.vecs = dut, bytearray(1 << 20), 0, []
        self.base = {0: (ASQ, ACQ), 1: (IOSQ, IOCQ)}
        self.size = {0: QSIZE, 1: QSIZE}
        self.sq_tail = {0: 0, 1: 0}
        self.cq_head = {0: 0, 1: 0}
        self.phase = {0: 1, 1: 1}

    # ---------- memory + DMA responder ----------
    def w32(self, a, v): self.mem[a:a + 4] = struct.pack("<I", v & 0xFFFFFFFF)
    def r32(self, a): return struct.unpack("<I", self.mem[a:a + 4])[0]

    async def dma(self, bp=0.0, seed=0):
        """DMA responder. bp > 0: each cycle the host drops dma_rd_ready / dma_wr_ready and withholds
        read data with probability bp (PCIe backpressure); a transfer happens only on valid AND ready."""
        import random as _r
        rnd = _r.Random(seed)
        d = self.dut
        rd_rdy, wr_rdy = 1, 1
        d.dma_rd_ready.value, d.dma_wr_ready.value, d.dma_rd_dvalid.value = rd_rdy, wr_rdy, 0
        queue = []
        while True:
            await RisingEdge(d.clk)
            if int(d.dma_wr_valid.value) and wr_rdy:
                self.w32(int(d.dma_wr_addr.value), int(d.dma_wr_data.value))
            if int(d.dma_rd_valid.value) and rd_rdy:
                a, n = int(d.dma_rd_addr.value), int(d.dma_rd_len.value)
                queue += [self.r32(a + 4 * i) for i in range(n // 4)]
            if int(d.irq.value):
                self.irqs += 1
                self.vecs.append(int(d.irq_vec.value))
            if bp:
                rd_rdy, wr_rdy = int(rnd.random() >= bp), int(rnd.random() >= bp)
                d.dma_rd_ready.value, d.dma_wr_ready.value = rd_rdy, wr_rdy
            if queue and (not bp or rnd.random() >= bp):
                d.dma_rd_dvalid.value, d.dma_rd_data.value = 1, queue.pop(0)
            else:
                d.dma_rd_dvalid.value = 0

    # ---------- BAR0 ----------
    async def wr(self, addr, data):
        d = self.dut
        d.reg_addr.value, d.reg_wdata.value, d.reg_wr.value = addr, data, 1
        await RisingEdge(d.clk)
        d.reg_wr.value = 0

    async def rd(self, addr):
        d = self.dut
        d.reg_addr.value, d.reg_rd.value = addr, 1
        await RisingEdge(d.clk)
        d.reg_rd.value = 0
        await RisingEdge(d.clk)
        return int(d.reg_rdata.value)

    # ---------- queues ----------
    async def submit(self, opc, cid, prp1=0, cdw10=0, q=0, nsid=0, prp2=0, cdw11=0, cdw12=0,
                     cdw13=0, cdw14=0, cdw15=0):
        a = self.base[q][0] + self.sq_tail[q] * 64
        self.mem[a:a + 64] = bytes(64)
        self.w32(a, opc | (cid << 16))
        self.w32(a + 4, nsid)
        self.w32(a + 24, prp1 & 0xFFFFFFFF); self.w32(a + 28, prp1 >> 32)
        self.w32(a + 32, prp2 & 0xFFFFFFFF); self.w32(a + 36, prp2 >> 32)
        self.w32(a + 40, cdw10); self.w32(a + 44, cdw11); self.w32(a + 48, cdw12)
        self.w32(a + 52, cdw13); self.w32(a + 56, cdw14); self.w32(a + 60, cdw15)
        self.sq_tail[q] = (self.sq_tail[q] + 1) % self.size[q]
        await self.wr(0x1000 + 8 * q, self.sq_tail[q])

    async def completion(self, q=0, timeout=40000):
        a = self.base[q][1] + self.cq_head[q] * 16
        for _ in range(timeout):
            await RisingEdge(self.dut.clk)
            dw3 = self.r32(a + 12)
            if (dw3 >> 16) & 1 == self.phase[q]:
                dw2 = self.r32(a + 8)
                cqe = dict(cid=dw3 & 0xFFFF, sc=(dw3 >> 17) & 0xFF, sct=(dw3 >> 25) & 7,
                           p=(dw3 >> 16) & 1, sqhd=dw2 & 0xFFFF, sqid=dw2 >> 16,
                           dw0=self.r32(a), dw1=self.r32(a + 4))
                self.cq_head[q] = (self.cq_head[q] + 1) % self.size[q]
                if self.cq_head[q] == 0:
                    self.phase[q] ^= 1
                await self.wr(0x1004 + 8 * q, self.cq_head[q])
                return cqe
        raise AssertionError(f"no completion on queue {q}")

    async def cmd(self, *a, **k):
        await self.submit(*a, **k)
        return await self.completion(k.get("q", 0))


async def bring_up(dut, bp=0.0):
    cocotb.start_soon(Clock(dut.clk, 4, units="ns").start())      # 250 MHz
    for s in ("reg_wr", "reg_rd", "reg_addr", "reg_wdata"):
        getattr(dut, s).value = 0
    dut.feat_allow.value = 0xFFFF
    dut.rst_n.value = 0
    h = Host(dut)
    cocotb.start_soon(h.dma(bp=bp))
    await ClockCycles(dut.clk, 4)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    return h


async def enable(h):
    await h.wr(0x24, ((QSIZE - 1) << 16) | (QSIZE - 1))        # AQA
    await h.wr(0x28, ASQ); await h.wr(0x2C, 0)
    await h.wr(0x30, ACQ); await h.wr(0x34, 0)
    await h.wr(0x14, (4 << 20) | (6 << 16) | 1)                # CC: IOCQES=4, IOSQES=6, EN
    for _ in range(100):
        if await h.rd(0x1C) & 1:
            return
    raise AssertionError("CSTS.RDY never set")


@cocotb.test()
async def registers_and_enable(dut):
    h = await bring_up(dut)
    cap = (await h.rd(0x04)) << 32 | await h.rd(0x00)
    assert cap & 0xFFFF == 1023, "MQES"
    assert (cap >> 16) & 1 == 1, "CQR"
    assert (cap >> 37) & 1 == 1, "CSS NVM"
    assert await h.rd(0x08) == 0x00020000, "VS 2.0"
    assert await h.rd(0x1C) & 1 == 0, "RDY before enable"
    await enable(h)
    await h.wr(0x14, 0)
    assert await h.rd(0x1C) & 1 == 0, "RDY after disable"


@cocotb.test()
async def identify_controller_and_namespace(dut):
    h = await bring_up(dut)
    await enable(h)
    await h.submit(0x06, 0x1234, prp1=BUF, cdw10=1)            # Identify Controller
    c = await h.completion()
    assert c["cid"] == 0x1234 and c["sc"] == 0 and c["p"] == 1 and c["sqhd"] == 1, c
    data = bytes(h.mem[BUF:BUF + 4096])
    assert data[4:24].decode().strip() == "FLASHCARD-PROTO-0001", data[4:24]
    assert data[24:64].decode().strip() == "FlashCard x16 NVMe prototype", data[24:64]
    assert data[77] == 5, "MDTS"
    assert data[512] == 0x66 and data[513] == 0x44, "SQES/CQES"
    assert struct.unpack("<I", data[516:520])[0] == 1, "NN"
    await ClockCycles(dut.clk, 4)                              # MSI-X follows the CQE write
    assert h.irqs >= 1, "no interrupt"

    await h.submit(0x06, 0x0002, prp1=BUF + 0x1000, cdw10=0)   # Identify Namespace
    c = await h.completion()
    assert c["sc"] == 0 and c["cid"] == 2, c
    ns = bytes(h.mem[BUF + 0x1000:BUF + 0x2000])
    nsze = struct.unpack("<Q", ns[0:8])[0]
    assert nsze == 2_929_687_500, nsze
    assert ns[130] == 12, "LBADS should be 12 (4 KiB)"
    dut._log.info(f"namespace: {nsze} x 4 KiB blocks = {nsze * 4096 / 1e12:.1f} TB")


@cocotb.test()
async def errors_and_phase_wrap(dut):
    h = await bring_up(dut)
    await enable(h)
    await h.submit(0x7F, 0x0010)                               # unsupported opcode
    c = await h.completion()
    assert c["sc"] == 0x01, f"expected Invalid Opcode, got {c}"
    await h.submit(0x06, 0x0011, prp1=BUF, cdw10=0x55)         # bad CNS
    c = await h.completion()
    assert c["sc"] == 0x02, f"expected Invalid Field, got {c}"
    phases = []
    for i in range(QSIZE + 2):                                 # wrap the CQ: phase must flip
        await h.submit(0x06, 0x100 + i, prp1=BUF, cdw10=1)
        c = await h.completion()
        assert c["cid"] == 0x100 + i and c["sc"] == 0, c
        phases.append(c["p"])
    assert 0 in phases and 1 in phases, f"phase tag never flipped: {phases}"


async def make_io_queues(h):
    c = await h.cmd(0x05, 0x20, prp1=IOCQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(5 << 16) | 0b11)
    assert c["sc"] == 0 and c["sct"] == 0, f"Create I/O CQ failed: {c}"
    c = await h.cmd(0x01, 0x21, prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(1 << 16) | 1)
    assert c["sc"] == 0 and c["sct"] == 0, f"Create I/O SQ failed: {c}"


@cocotb.test()
async def io_write_read_8k(dut):
    """Create an I/O queue pair, write 8 KiB through PRP1/PRP2, read it back."""
    h = await bring_up(dut)
    await enable(h)
    c = await h.cmd(0x01, 0x30, prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(1 << 16) | 1)
    assert (c["sct"], c["sc"]) == (1, 0x00), f"SQ before CQ should fail with CQ Invalid: {c}"
    await make_io_queues(h)
    src0, src1, dst0, dst1 = 0x60000, 0x62000, 0x70000, 0x73000     # PRP2 page not adjacent
    pat = bytes((i * 7 + 3) & 0xFF for i in range(8192))
    h.mem[src0:src0 + 4096] = pat[:4096]
    h.mem[src1:src1 + 4096] = pat[4096:]
    c = await h.cmd(0x01, 0x40, q=1, nsid=1, prp1=src0, prp2=src1, cdw10=3, cdw12=1)   # LBA 3-4
    assert c["sc"] == 0 and c["sqid"] == 1 and c["cid"] == 0x40, f"write: {c}"
    c = await h.cmd(0x02, 0x41, q=1, nsid=1, prp1=dst0, prp2=dst1, cdw10=3, cdw12=1)
    assert c["sc"] == 0 and c["cid"] == 0x41, f"read: {c}"
    got = bytes(h.mem[dst0:dst0 + 4096]) + bytes(h.mem[dst1:dst1 + 4096])
    assert got == pat, "8 KiB read-back mismatch"
    c = await h.cmd(0x02, 0x42, q=1, nsid=1, prp1=dst0, cdw10=4)               # just LBA 4
    assert bytes(h.mem[dst0:dst0 + 4096]) == pat[4096:], "single-block read of LBA 4 wrong"
    c = await h.cmd(0x00, 0x43, q=1, nsid=1)                                    # Flush
    assert c["sc"] == 0, f"flush: {c}"
    await ClockCycles(dut.clk, 4)
    assert 5 in h.vecs, f"I/O CQ interrupt vector 5 not seen: {set(h.vecs)}"


@cocotb.test()
async def io_errors_and_wrap(dut):
    h = await bring_up(dut)
    await enable(h)
    await make_io_queues(h)
    c = await h.cmd(0x02, 0x50, q=1, nsid=1, prp1=0x70000, cdw10=200)          # LBA beyond store
    assert c["sc"] == 0x80, f"expected LBA Out of Range: {c}"
    c = await h.cmd(0x02, 0x51, q=1, nsid=1, prp1=0x70000, cdw10=0, cdw12=32)  # 33 blocks > MDTS
    assert c["sc"] == 0x02, f"expected Invalid Field: {c}"
    c = await h.cmd(0x02, 0x54, q=1, nsid=1, prp1=0x70200, cdw10=0)            # unaligned PRP1 (v1)
    assert c["sc"] == 0x02, f"expected Invalid Field for unaligned PRP1: {c}"
    c = await h.cmd(0xC1, 0x55, q=1, nsid=1, prp1=0x70000, cdw10=0, cdw13=7)  # FILTER needs the NAND path
    assert c["sc"] == 0x01, f"FILTER without the block port should be Invalid Opcode: {c}"
    c = await h.cmd(0x02, 0x52, q=1, nsid=7, prp1=0x70000, cdw10=0)            # bad namespace
    assert c["sc"] == 0x0B, f"expected Invalid Namespace: {c}"
    c = await h.cmd(0x05, 0x53, prp1=IOCQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=0b11)
    assert (c["sct"], c["sc"]) == (1, 0x01), f"duplicate CQ should be Invalid QID: {c}"
    phases = []
    for i in range(QSIZE + 2):                                                 # wrap the I/O CQ
        c = await h.cmd(0x02, 0x60 + i, q=1, nsid=1, prp1=0x70000, cdw10=i % 16)
        assert c["sc"] == 0 and c["cid"] == 0x60 + i, c
        phases.append(c["p"])
    assert 0 in phases and 1 in phases, f"I/O CQ phase never flipped: {phases}"


@cocotb.test()
async def io_prp_list_128k(dut):
    """3-page and 32-page (MDTS) transfers through PRP lists with scattered pages."""
    h = await bring_up(dut)
    await enable(h)
    await make_io_queues(h)
    for n, lba in ((3, 10), (32, 20)):
        src = [0x80000 + k * 0x2000 for k in range(n)]                  # non-contiguous pages
        dst = [0xC0000 + k * 0x2000 for k in range(n)]
        pat = bytes(((i * 13) ^ (i >> 7) ^ n) & 0xFF for i in range(4096 * n))
        for k, a in enumerate(src):
            h.mem[a:a + 4096] = pat[4096 * k:4096 * (k + 1)]
        for lst, pages in ((0x58000, src), (0x59000, dst)):            # PRP lists: pages 1..n-1
            for k, a in enumerate(pages[1:]):
                h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
        c = await h.cmd(0x01, 0x70 + n, q=1, nsid=1, prp1=src[0], prp2=0x58000, cdw10=lba, cdw12=n - 1)
        assert c["sc"] == 0, f"{n}-page write: {c}"
        for a in dst:
            h.mem[a:a + 4096] = bytes(4096)
        c = await h.cmd(0x02, 0x90 + n, q=1, nsid=1, prp1=dst[0], prp2=0x59000, cdw10=lba, cdw12=n - 1)
        assert c["sc"] == 0, f"{n}-page read: {c}"
        got = b"".join(bytes(h.mem[a:a + 4096]) for a in dst)
        assert got == pat, f"{n}-page ({n * 4} KiB) read-back mismatch"
        dut._log.info(f"{n * 4} KiB through a PRP list: OK")


@cocotb.test()
async def features_get_set_lock(dut):
    """S11 feature control: Identify reports built/allowed/enabled, Set Features FID 0xC0
    enables only what is built and allowed, the lock holds until reset, FID 0x07 works."""
    h = await bring_up(dut)
    await enable(h)
    c = await h.cmd(0x0A, 0x70, cdw10=0xC1)                    # Get: allowed | built
    built, allowed = c["dw0"] & 0xFFFF, c["dw0"] >> 16
    assert c["sc"] == 0 and built == 0x0030 and allowed == 0x0030, f"store build has no vendor commands: {c}"
    c = await h.cmd(0x09, 0x71, cdw10=0x07, cdw11=0)          # Number of Queues
    assert c["sc"] == 0 and c["dw0"] == 0, c
    c = await h.cmd(0x09, 0x72, cdw10=0xC0, cdw11=0x0031)     # bit 0 (FILTER) is not built here
    assert c["sc"] == 0x02, f"enabling an absent feature must be Invalid Field: {c}"
    c = await h.cmd(0x09, 0x73, cdw10=0xC0, cdw11=0x0010)     # NV-DDR only
    assert c["sc"] == 0 and c["dw0"] == 0x0010, c
    assert int(dut.feat_eff.value) == 0x0010, "feat_eff must follow Set Features"
    dut.feat_allow.value = 0xFFEF                              # SKU strap removes NV-DDR
    await ClockCycles(dut.clk, 2)
    assert int(dut.feat_eff.value) == 0, "the strap must override the host's enable"
    dut.feat_allow.value = 0xFFFF
    c = await h.cmd(0x09, 0x74, cdw10=0xC0, cdw11=(1 << 31) | 0x0030)   # enable and lock
    assert c["sc"] == 0 and c["dw0"] == 0x80000030, c
    c = await h.cmd(0x09, 0x75, cdw10=0xC0, cdw11=0x0010)
    assert c["sc"] == 0x0C, f"a locked feature set must refuse changes (Command Sequence Error): {c}"
    c = await h.cmd(0x0A, 0x76, cdw10=0xC0)
    assert c["sc"] == 0 and c["dw0"] == 0x80000030, c
    c = await h.cmd(0x0A, 0x77, cdw10=0x99)
    assert c["sc"] == 0x02, f"unknown feature ID: {c}"
    await h.submit(0x06, 0x78, prp1=BUF, cdw10=1)              # Identify: vendor area bytes 3072+
    await h.completion()
    vs = [struct.unpack("<I", h.mem[BUF + 3072 + 4 * i:BUF + 3076 + 4 * i])[0] for i in range(4)]
    assert vs == [0x54414546, 0x0030, 0x0030, 0x80000030], [hex(v) for v in vs]


@cocotb.test()
async def admin_argument_errors_and_registers(dut):
    """Register read-back after enable, and every argument check on Create I/O CQ / SQ
    (V1 coverage closure: these status paths had no test)."""
    h = await bring_up(dut)
    await enable(h)
    assert await h.rd(0x14) == (4 << 20) | (6 << 16) | 1, "CC read-back"
    assert await h.rd(0x24) == ((QSIZE - 1) << 16) | (QSIZE - 1), "AQA read-back"
    assert (await h.rd(0x28), await h.rd(0x2C)) == (ASQ, 0), "ASQ read-back"
    assert (await h.rd(0x30), await h.rd(0x34)) == (ACQ, 0), "ACQ read-back"
    assert await h.rd(0x0C) == 0, "unmapped register reads 0"
    good_cq = dict(prp1=IOCQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(5 << 16) | 0b11)
    want = [  # (what, opcode, args, (sct, sc))
        ("CQ qid 2", 0x05, dict(good_cq, cdw10=((QSIZE - 1) << 16) | 2), (1, 0x01)),
        ("CQ size 0", 0x05, dict(good_cq, cdw10=1), (1, 0x02)),
        ("CQ not contiguous", 0x05, dict(good_cq, cdw11=(5 << 16) | 0b10), (0, 0x02)),
        ("CQ ok", 0x05, good_cq, (0, 0x00)),
        ("CQ twice", 0x05, good_cq, (1, 0x01)),
        ("SQ qid 2", 0x01, dict(prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 2, cdw11=(1 << 16) | 1), (1, 0x01)),
        ("SQ on CQ 2", 0x01, dict(prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(2 << 16) | 1), (1, 0x00)),
        ("SQ size 0", 0x01, dict(prp1=IOSQ, cdw10=1, cdw11=(1 << 16) | 1), (1, 0x02)),
        ("SQ not contiguous", 0x01, dict(prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(1 << 16)), (0, 0x02)),
        ("SQ ok", 0x01, dict(prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(1 << 16) | 1), (0, 0x00)),
        ("SQ twice", 0x01, dict(prp1=IOSQ, cdw10=((QSIZE - 1) << 16) | 1, cdw11=(1 << 16) | 1), (1, 0x01)),
    ]
    for i, (what, opc, args, exp) in enumerate(want):
        c = await h.cmd(opc, 0x60 + i, **args)
        assert (c["sct"], c["sc"]) == exp, f"{what}: expected sct/sc {exp}, got {c}"
    dut._log.info(f"{len(want)} Create I/O queue argument cases and 5 register read-backs checked")


@cocotb.test()
async def dma_backpressure_io(dut):
    """PCIe backpressure (V1 coverage closure): the host drops DMA ready and withholds read data 40 % of
    cycles. Identify, queue creation, 2-page PRP and 32-page PRP-list writes and reads must still be exact."""
    h = await bring_up(dut, bp=0.4)
    await enable(h)
    await h.submit(0x06, 0x10, prp1=BUF, cdw10=1)
    c = await h.completion(timeout=200_000)
    assert c["sc"] == 0 and bytes(h.mem[BUF + 4:BUF + 24]).decode().strip() == "FLASHCARD-PROTO-0001", c
    await make_io_queues(h)
    for n, lba in ((2, 5), (32, 20)):
        src = [0x80000 + k * 0x2000 for k in range(n)]
        dst = [0xC0000 + k * 0x2000 for k in range(n)]
        pat = bytes(((i * 7) ^ (i >> 5) ^ n) & 0xFF for i in range(4096 * n))
        for k, a in enumerate(src):
            h.mem[a:a + 4096] = pat[4096 * k:4096 * (k + 1)]
        p2w, p2r = (src[1], dst[1]) if n == 2 else (0x58000, 0x59000)
        if n > 2:
            for lst, pages in ((0x58000, src), (0x59000, dst)):
                for k, a in enumerate(pages[1:]):
                    h.mem[lst + 8 * k:lst + 8 * k + 8] = struct.pack("<Q", a)
        await h.submit(0x01, 0x40 + n, q=1, nsid=1, prp1=src[0], prp2=p2w, cdw10=lba, cdw12=n - 1)
        c = await h.completion(1, timeout=400_000)
        assert c["sc"] == 0, f"{n}-page write under backpressure: {c}"
        for a in dst:
            h.mem[a:a + 4096] = bytes(4096)
        await h.submit(0x02, 0x50 + n, q=1, nsid=1, prp1=dst[0], prp2=p2r, cdw10=lba, cdw12=n - 1)
        c = await h.completion(1, timeout=400_000)
        assert c["sc"] == 0, f"{n}-page read under backpressure: {c}"
        got = b"".join(bytes(h.mem[a:a + 4096]) for a in dst)
        assert got == pat, f"{n}-page read-back mismatch under backpressure"
    dut._log.info("2-page PRP and 32-page PRP-list I/O exact with 40 % DMA backpressure")
