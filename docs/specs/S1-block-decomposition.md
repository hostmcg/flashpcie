# S1 Block decomposition and interface list

Status: DRAFT v0.1, Dec 11, 2026. Assumes the baseline in P0.1.

## 1. Blocks

| # | Block | Function | Proto implementation | Owner of detail spec |
| --- | --- | --- | --- | --- |
| B1 | PCIe endpoint + DMA | Gen5 x16 (proto), Gen6 x16 (target); host DMA engine | Vendor hard IP + vendor DMA | S2 |
| B2 | NVMe front end | Admin/IO queues, doorbells, PRP/SGL, arbitration, namespaces | Our RTL | S2 |
| B3 | Command scheduler | Splits host commands into NAND ops, QoS, read/write balance | Our RTL | S2/S4 |
| B4 | FTL | L2P mapping, wear leveling, GC, bad blocks, journaling | Firmware on embedded Arm cores + HW L2P assist | S4 |
| B5 | DRAM subsystem | L2P table, write buffer, metadata | Agilex 5 hard DDR5 controller, x32 + ECC (Dec 19) | S5 |
| B6 | Buffer manager + datapath | Data staging, CRC/end-to-end protection | Our RTL | S2 |
| B7 | ECC (LDPC) | Encode/decode, soft-decode retry | Licensed IP or open LDPC for proto | S3 |
| B8 | NAND channel controller x48 | ONFI/Toggle sequencer, timing, per-die queues | Our RTL | S3 |
| B9 | NAND PHY | DQ/DQS timing, training | FPGA I/O primitives | S3 |
| B10 | Near-flash vector engine | Filter, compression, KV-cache ops on the read path | Our RTL v0 | S6 |
| B11 | Power tree + PLP | VRMs, sequencing, hold-up caps, aux power input | Board | S7 |
| B12 | Clocks and reset | PCIe refclk, NAND/DDR clocks, PERST# handling | Board + RTL | S8 |
| B13 | Board management | MCU, SMBus/NVMe-MI, temp/power telemetry, firmware update | Board + MCU firmware | S8 |
| B14 | On-card PCIe switch | Fan-out to 4 FPGAs (proto Option B only) | Gen5 switch part | S2 |
| B15 | Mechanical/thermal | Full-length card, heatsink, airflow, bracket | Board | S9 |

## 2. Interfaces

| ID | From | To | Interface | Width / rate (proto Gen5) | Notes |
| --- | --- | --- | --- | --- | --- |
| I1 | Host | B1 | PCIe Gen5 x16 | ~56 GB/s practical | Gen6 later |
| I2 | B1 | B2 | AXI4 / AXI4-Stream | 1024-bit @ 500 MHz | 2048-bit for Gen6 |
| I3 | B2 | B3 | Command queue (internal) | 64B NVMe commands | |
| I4 | B3 | B4 | Firmware mailbox + HW L2P lookup | AXI4-Lite + AXI4 | Lookup latency budget TBD |
| I5 | B4/B6 | B5 | DDR controller AXI | 512-bit+ | L2P ~1 GB DRAM per TB at 4 KB mapping |
| I6 | B6 | B7 | AXI4-Stream | Per channel group | |
| I7 | B7 | B8 | AXI4-Stream | Per channel | |
| I8 | B8 | B9 | Internal PHY interface | 8-bit DDR @ 1600-2400 MT/s on FPGA | 3600-4800 MT/s on SoC |
| I9 | B9 | NAND | ONFI 5.x / Toggle | 48 channels | Vendor-dependent |
| I10 | B6 | B10 | AXI4-Stream (in-line) | Full read rate | Bypass when idle |
| I11 | B13 | Host/BMC | SMBus / I2C, NVMe-MI | - | |
| I12 | B14 | B1 (x4 FPGAs) | PCIe Gen5 x4 per FPGA (Option B) | ~14 GB/s each | Host sees 4 controllers on proto |

## 3. Risks raised by this decomposition

1. **DRAM size:** 4 KB mapping means about 48 GB of DRAM for 48 TB, and about 80 GB at 80 TB. A 16 KB indirection unit cuts that by 4x but hurts small random writes. Decided in S5.
2. **LDPC:** this is the biggest single block of IP. Licensing it versus using an open implementation for the prototype is a make/buy decision for C1.
3. **Option B shows the host 4 NVMe controllers.** Presenting them as one namespace needs a host-side layer or switch-side aggregation. That's fine for the prototype but has to be fixed in the SoC.
4. **Vector engine power** competes with NAND power inside 250 W. It's budgeted in S7.

## 4. Next specs in order

S2 (host/NVMe) and S3 (NAND channel) first, since BOM and RTL depend on them. Then S5, S7, S4, S8, S6, S9.


## Feature control (added Dec 14, 2026)

Every block beyond plain NVMe sits behind a feature bit with three control levels: build, SKU and host. See S11.
