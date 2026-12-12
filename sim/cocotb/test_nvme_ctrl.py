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


class Host:
    def __init__(self, dut):
        self.dut, self.mem, self.irqs = dut, bytearray(1 << 20), 0
        self.sq_tail = self.cq_head = 0
        self.phase = 1

    # ---------- memory + DMA responder ----------
    def w32(self, a, v): self.mem[a:a + 4] = struct.pack("<I", v & 0xFFFFFFFF)
    def r32(self, a): return struct.unpack("<I", self.mem[a:a + 4])[0]

    async def dma(self):
        d = self.dut
        d.dma_rd_ready.value, d.dma_wr_ready.value, d.dma_rd_dvalid.value = 1, 1, 0
        queue = []
        while True:
            await RisingEdge(d.clk)
            if int(d.dma_wr_valid.value):
                self.w32(int(d.dma_wr_addr.value), int(d.dma_wr_data.value))
            if int(d.dma_rd_valid.value):
                a, n = int(d.dma_rd_addr.value), int(d.dma_rd_len.value)
                queue += [self.r32(a + 4 * i) for i in range(n // 4)]
            if int(d.irq.value):
                self.irqs += 1
            if queue:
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

    # ---------- admin queue ----------
    async def submit(self, opc, cid, prp1=0, cdw10=0):
        a = ASQ + self.sq_tail * 64
        self.mem[a:a + 64] = bytes(64)
        self.w32(a, opc | (cid << 16))
        self.w32(a + 24, prp1 & 0xFFFFFFFF); self.w32(a + 28, prp1 >> 32)
        self.w32(a + 40, cdw10)
        self.sq_tail = (self.sq_tail + 1) % QSIZE
        await self.wr(0x1000, self.sq_tail)

    async def completion(self, timeout=20000):
        a = ACQ + self.cq_head * 16
        for _ in range(timeout):
            await RisingEdge(self.dut.clk)
            dw3 = self.r32(a + 12)
            if (dw3 >> 16) & 1 == self.phase:
                cqe = dict(cid=dw3 & 0xFFFF, sc=(dw3 >> 17) & 0xFF, p=(dw3 >> 16) & 1,
                           sqhd=self.r32(a + 8) & 0xFFFF)
                self.cq_head = (self.cq_head + 1) % QSIZE
                if self.cq_head == 0:
                    self.phase ^= 1
                await self.wr(0x1004, self.cq_head)
                return cqe
        raise AssertionError("no completion")


async def bring_up(dut):
    cocotb.start_soon(Clock(dut.clk, 4, units="ns").start())      # 250 MHz
    for s in ("reg_wr", "reg_rd", "reg_addr", "reg_wdata"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    h = Host(dut)
    cocotb.start_soon(h.dma())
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
