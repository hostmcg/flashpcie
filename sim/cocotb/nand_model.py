"""Behavioral ONFI NAND model (async interface) for cocotb.

Page data can also move in NV-DDR style when the DUT's ddr_en is 1: program
data is latched on every DQS edge from the controller, and read data is
driven on every RE# edge with a DQS toggle back to the controller.

Covers what nand_seq uses: RESET (FF), READ ID (90), PAGE READ (00/30),
two-plane READ (00/32 then 00/30), CHANGE READ COLUMN (05/E0, 06/E0),
PAGE PROGRAM (80/10), BLOCK ERASE (60/D0), READ STATUS (70).
Latches commands/addresses/data on WE# rising edge; drives DQ on RE# falling
edge. Models busy time (R/B# low) and NAND program semantics (bits only go
1 -> 0 until erased). Timing is coarse; vendor timing is cross-checked after
the NDA datasheet arrives (S3 section 6).
"""
import cocotb
from cocotb.triggers import RisingEdge, FallingEdge, Edge, Timer, First
from cocotb.utils import get_sim_time


class RbBus:
    """Drives the DUT's R/B# vector; each die owns one bit (open-drain style)."""

    def __init__(self, dut, n):
        self.dut, self.bits = dut, [1] * n
        dut.rb_n.value = (1 << n) - 1

    def set(self, i, v):
        self.bits[i] = v
        self.dut.rb_n.value = sum(b << k for k, b in enumerate(self.bits))


class NandModel:
    ID_BYTES = [0x2C, 0xA4, 0x64, 0x32, 0xAA]   # placeholder manufacturer/device ID

    def __init__(self, dut, page_size=256, pages_per_block=4, blocks=8,
                 t_r_ns=2000, t_prog_ns=4000, t_bers_ns=6000, t_rst_ns=500,
                 ce=0, rb=None, planes=2, ampi=False):
        self.dut = dut
        self.ce = ce                       # which CE# bit selects this die
        self.rb = rb or RbBus(dut, 1)      # shared R/B# vector driver
        self.page_size = page_size
        self.ppb = pages_per_block
        self.blocks = blocks
        self.t = dict(r=t_r_ns, prog=t_prog_ns, bers=t_bers_ns, rst=t_rst_ns, dbsy=300)
        self.mem = {}                      # row -> bytearray
        self.cmd = None
        self.addr = []
        self.col = 0
        self.row = 0
        self.cache = bytearray(page_size)  # page register
        self.out = []                      # bytes queued for RE# reads
        self.status = 0xE0                 # ready, write-protect off, pass
        self.busy = False
        self.din_started = False
        self.log = []
        self.pagereg = bytearray([0xFF] * page_size)
        self.planes, self.ampi = planes, ampi      # ampi: independent (asynchronous) multi-plane reads
        self.pregs = {p: bytearray([0xFF] * page_size) for p in range(planes)}
        self.pbusy = [False] * planes
        self.trace = []
        self.mp_rows = []
        self.rb.set(ce, 1)
        dut.dq_i.value = 0

    def plane(self, row):
        return (row // self.ppb) % self.planes   # plane = block address low bits

    def page(self, row):
        return self.mem.setdefault(row, bytearray([0xFF] * self.page_size))

    async def _busy(self, ns, action):
        self.busy = True
        self.rb.set(self.ce, 0)
        self.status &= ~0x40
        await Timer(ns, units="ns")
        action()
        self.busy = False
        self.status |= 0x40
        self.rb.set(self.ce, 1)

    def _selected(self):
        return (int(self.dut.ce_n.value) >> self.ce) & 1 == 0

    def _ddr(self):
        # Interface mode. On hardware firmware switches the NAND with SET FEATURES
        # (timing mode) at init; here the DUT exports the mode it is using.
        sig = getattr(self.dut, "nand_ddr", None) if hasattr(self.dut, "nand_ddr") else getattr(self.dut, "ddr_en", None)
        return sig is not None and int(sig.value) == 1

    def _din(self, b):
        if self.cmd == 0x80:
            if not self.din_started:
                self.col = self.addr[0] | (self.addr[1] << 8)
                self.din_started = True
            if self.col < self.page_size:
                self.cache[self.col] = b
                self.col += 1

    async def _ddr_writer(self):
        """NV-DDR data in: latch DQ on both DQS edges."""
        while True:
            await Edge(self.dut.dqs_o)
            if self._selected() and self._ddr() and int(self.dut.dqs_oe.value) \
                    and not int(self.dut.cle.value) and not int(self.dut.ale.value):
                self._din(int(self.dut.dq_o.value))

    async def run(self):
        cocotb.start_soon(self._reader())
        if hasattr(self.dut, "dqs_o"):
            cocotb.start_soon(self._ddr_writer())
        while True:
            await RisingEdge(self.dut.we_n)
            if not self._selected():
                continue
            b = int(self.dut.dq_o.value)
            cle, ale = int(self.dut.cle.value), int(self.dut.ale.value)
            if cle:
                await self._on_cmd(b)
            elif ale:
                self.addr.append(b)
            elif not self._ddr():
                self._din(b)

    def _decode_addr(self, col_cycles, row_cycles):
        a = self.addr
        col = a[0] | (a[1] << 8) if col_cycles else 0
        r = a[col_cycles:col_cycles + row_cycles]
        row = r[0] | (r[1] << 8) | (r[2] << 16)
        return col, row

    async def _on_cmd(self, c):
        self.log.append(c)
        if c == 0xFF:
            self.cmd, self.addr, self.out = c, [], []
            cocotb.start_soon(self._busy(self.t["rst"], lambda: None))
        elif c == 0x90:
            self.cmd, self.addr, self.out = c, [], list(self.ID_BYTES)
        elif c in (0x00, 0x80, 0x60, 0x05, 0x06):
            self.cmd, self.addr = c, []
            if c == 0x80:
                self.cache = bytearray([0xFF] * self.page_size)
                self.din_started = False
        elif c == 0x32:                       # multi-plane: queue this plane, short tDBSY
            _, r = self._decode_addr(2, 3)
            self.mp_rows.append(r)
            cocotb.start_soon(self._busy(self.t["dbsy"], lambda: None))
        elif c == 0x30 and self.ampi and not self.mp_rows:   # independent read on one plane
            self.col, self.row = self._decode_addr(2, 3)
            p, r = self.plane(self.row), self.row
            assert not self.pbusy[p], f"AMPI read to busy plane {p}"
            assert not self.busy, "AMPI read while the die is busy with a program/erase"
            self.pbusy[p] = True
            self.trace.append((get_sim_time("ns"), "issue", p, r))
            self.rb.set(self.ce, 0)
            async def plane_read():
                await Timer(self.t["r"], units="ns")
                self.pregs[p] = bytearray(self.page(r))
                self.pbusy[p] = False
                self.trace.append((get_sim_time("ns"), "loaded", p, r))
                if not any(self.pbusy) and not self.busy:
                    self.rb.set(self.ce, 1)
            cocotb.start_soon(plane_read())
        elif c == 0x78:                       # read status enhanced: row follows
            self.cmd, self.addr = c, []
        elif c == 0x30:
            self.col, self.row = self._decode_addr(2, 3)
            rows, self.mp_rows = self.mp_rows + [self.row], []
            planes = [self.plane(r) for r in rows]
            assert len(set(planes)) == len(planes), "multi-plane read with two rows on one plane"
            def load():
                for r in rows:                  # every plane loads in the same tR
                    self.pregs[self.plane(r)] = bytearray(self.page(r))
                self.pagereg = self.pregs[self.plane(self.row)]
                self.out = list(self.pagereg[self.col:])
            cocotb.start_soon(self._busy(self.t["r"], load))
        elif c == 0x10:
            # data-in started at the column given in the address cycles
            _, self.row = self._decode_addr(2, 3)
            def prog():
                p = self.page(self.row)
                for i, v in enumerate(self.cache):
                    p[i] &= v                 # NAND: program only clears bits
            cocotb.start_soon(self._busy(self.t["prog"], prog))
        elif c == 0xD0:
            _, row = (0, self.addr[0] | (self.addr[1] << 8) | (self.addr[2] << 16))
            blk = row // self.ppb
            def erase():
                for p in range(self.ppb):
                    self.mem.pop(blk * self.ppb + p, None)
            cocotb.start_soon(self._busy(self.t["bers"], erase))
        elif c == 0xE0 and self.cmd == 0x06:  # change read column enhanced: plane by row
            self.col, r = self._decode_addr(2, 3)
            self.trace.append((get_sim_time("ns"), "xfer", self.plane(r), r))
            assert not self.pbusy[self.plane(r)], f"die {self.ce}: data out of plane {self.plane(r)} while it is still reading: {self.trace[-12:]}"
            self.out = list(self.pregs[self.plane(r)][self.col:])
        elif c == 0xE0:                       # change read column
            self.col = self.addr[0] | (self.addr[1] << 8)
            self.out = list(self.pagereg[self.col:])
        elif c == 0x70:
            self.out = [self.status]
        self.cmd = c

    async def _reader(self):
        while True:
            await Edge(self.dut.re_n)
            if not self._selected():
                continue
            falling = int(self.dut.re_n.value) == 0
            if self._ddr() and self.cmd not in (0x70, 0x78, 0x90):   # NV-DDR data out: every RE# edge
                self.dut.dq_i.value = self.out.pop(0) if self.out else 0xFF
                self.dut.dqs_i.value = 1 - int(self.dut.dqs_i.value)
                continue
            if not falling:
                continue
            if self.cmd == 0x70:
                self.dut.dq_i.value = self.status & ~(0x60 if any(self.pbusy) else 0)
            elif self.cmd == 0x78:
                r = self.addr[0] | (self.addr[1] << 8) | (self.addr[2] << 16)
                ready = not self.pbusy[self.plane(r)] and not self.busy
                self.trace.append((get_sim_time("ns"), "poll", self.plane(r), r, ready))
                self.dut.dq_i.value = (self.status & ~0x60) | (0x60 if ready else 0)
            elif self.out:
                self.dut.dq_i.value = self.out.pop(0)
            else:
                self.dut.dq_i.value = 0xFF

