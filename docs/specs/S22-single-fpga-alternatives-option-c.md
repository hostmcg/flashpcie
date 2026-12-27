# S22 Single-FPGA alternatives, and Option C in detail (KV engine on a dev kit with drives)

Status: PROPOSAL v0.1, Dec 26, 2026. Does not replace the current 4 x Agilex 5 board (S0, S13). Prices are distributor listings on Dec 26, 2026, or labelled estimates. Bandwidth figures are arithmetic, not measured.

## 1. Why the current board has four FPGAs

Agilex 5 E-Series parts have PCIe 4.0 x4 per device and about 500 GPIO, enough for 12 NAND channels each. The free Quartus Pro licence and small packages made four identical slices behind a PEX89072 the cheapest route to 48 channels (P0.3, Dec 11). The limit for any single FPGA is pins: raw NAND costs about 25 pins per channel in our design, so 48 channels need about 1,200, more than any single FPGA package offers.

## 2. Alternatives (summary)

| | FPGAs | NAND channels | Host link | Capacity | Tools | Best for |
| --- | --- | --- | --- | --- | --- | --- |
| Current: 4 x Agilex 5 E | 4 + switch | 48 | Gen4 x4 each (~56 GB/s after stage 1) | 48 TB | Free | Raw-NAND and endurance work |
| A: 2 x Agilex 5 D (768 HSIO, up to 6 x Gen4 x8) | 2 + switch | 48 | 2 x Gen4 x8 each (~64 GB/s) | 48 TB | Paid (check) | Same goals, half the chips |
| B: 1 x Agilex 7 I (720 GPIO, R-tile Gen5 x16 + CXL) | 1 | ~24 | Gen5 x16 | 24–48 TB | Paid | One controller, CXL mode |
| **C: 1 FPGA + 4 drives, on the Agilex 7 I dev kit** | 1 | 0 | Gen5 x16 | Drives (to ~1 PB QLC) | Paid (1 year with kit) | Proving the KV engine soonest |
| D: 1 x Versal Premium Gen 2 (Gen6, CXL 3.1) | 1 | 0 or ~24 | Gen6 x16 (2 x 8) | Drives or 24–48 TB | Paid | Gen6 step before the SoC |
| E: merchant SSD controllers + small FPGA | 1 + controllers | via controllers | Gen5/6 | 48+ TB | Paid | Only if a vendor opens its firmware |

## 3. Option C in detail

### 3.1 What it is

The KV engine runs in one Agilex 7 I-Series FPGA. The FPGA is a PCIe Gen5 x16 **endpoint** to the server and a Gen5 x16 **root port** to four Gen5 x4 NVMe drives. To the server it looks like one NVMe drive with Moonlight's KV commands. No custom board: Altera's I-Series development kit already has both links.

```
 GPU server (e.g. SYS-522GA-NRT)                Agilex 7 I-Series dev kit (AGIB027)
 ┌───────────────┐   Gen5 x16   ┌──────────────────────────────────────────────┐   Gen5 x16 (4 x4)   ┌──────────┐
 │ CPU / GPUs    │◄────────────►│ R-tile 14C: endpoint                         │                     │ drive 0  │
 │ NIXL back end │  edge finger │  NVMe front end (nvme_ctrl, widened)         │                     │ drive 1  │
 │ stock nvme    │              │  KV engine: map lookup, gather, admission    │◄──── MCIO cable ───►│ drive 2  │
 │ driver + GDS  │              │  SRAM cut-through buffers (287 Mb on chip)   │  R-tile 15C:        │ drive 3  │
 └───────────────┘              │  NVMe initiator to the drives                │  root port          └──────────┘
                                │  HPS (4 x Cortex-A53): kvlog, control plane  │
                                │  DDR4 DIMMs: map and metadata only           │
                                └──────────────────────────────────────────────┘
```

### 3.2 Hardware facts it rests on

- Kit device AGIB027 in the 2957A package, 56 x 45 mm. R-tile 14C: PCIe/CXL x16 to the edge connector (endpoint, x1–x16). R-tile 15C: two 74-pin MCIO connectors, PCIe/CXL x16, endpoint or root port.
- R-tile supports Gen5 x16 and bifurcation of 2 x 8 endpoint or 4 x 4 root port, so one x16 root port can serve four x4 drives. **To confirm on the kit:** 4 x 4 root-port mode on the MCIO tile, and the MCIO pin-out for four drives.
- AGI 027: 287 Mb on-chip memory (about 36 MB) and a quad-core Cortex-A53 HPS. Board memory is DDR4 on DIMMs.

### 3.3 Data path

- **Cut-through, not through DDR.** Two DDR4 DIMM channels cannot carry 56 GB/s in and 56 GB/s out at once. Drive data lands in on-chip SRAM chunk buffers and leaves for the host or GPU straight away. In-flight data at 56 GB/s and ~100 µs of drive latency is about 5.6 MB, well inside 36 MB. DDR4 holds the chunk map and metadata only.
- **Reads:** host FETCH(chunk ids) or a plain NVMe read → map lookup → per-drive NVMe reads (chunks striped over the four drives) → drive DMA into SRAM → DMA to the host or GPU address in the host's PRP list.
- **Writes:** host KEEP(id, lifetime) → admission (lifetime 0 skipped) → append to the chosen drive's log → trim of whole erase-unit-sized regions on eviction, which keeps the drives' write amplification near 1 (S20).
- **GPU direct:** the server sees one NVMe controller, so GPUDirect Storage P2PDMA works without the RAID0 problem (S15). The FPGA writes into GPU memory addresses that the host supplies.

### 3.4 Control plane

- Chunk granularity makes software control practical: at 56 GB/s and 1 MiB chunks the card handles about 53,000 commands per second, within reach of the HPS cores. kvlog (S21) runs there and owns chunk id → (drive, LBA).
- Small 4 KiB reads at millions per second need the hardware path: map cache in SRAM and the NVMe initiator issuing drive commands without the HPS.

### 3.5 What carries over from the repo, and what changes

| Block | Option C |
| --- | --- |
| `nvme_ctrl.sv` front end, vendor commands, S11 feature control | Reused; host wrapper moves from GTS Gen4 x4 to R-tile Gen5 x16; datapath widened (about 112 bytes per cycle at 500 MHz → 1,024-bit bus) |
| `vec_kvgather`, `vec_filter` | Reused (GATHER; ASK/near-flash search later) |
| `fw/kvlog` | Reused on the HPS, with drives as the media |
| New: NVMe initiator | Submission/completion rings in SRAM, doorbells, PRP lists pointing at SRAM buffers; root-port side |
| New: SRAM buffer manager | Chunk buffers with credits between drive DMA and host DMA |
| New: KEEP / FETCH / DROP decode | Vendor opcodes 0xC4–0xC6 (S21, pending approval) |
| `nand_seq`, `lun_sched`, slice NAND datapath, GC ports | Not used in Option C; kept for the raw-NAND board |

### 3.6 Expected performance (arithmetic)

| | Value | Limit |
| --- | --- | --- |
| Read | up to ~56 GB/s | Gen5 x16 on both sides; four Gen5 x4 drives rated around 14 GB/s each |
| Write | ~30–40 GB/s | Drive write rate (varies by model) |
| Extra latency of the FPGA hop | about 1–2 µs with cut-through | Estimate; measure at M2 |
| 1 MiB chunk transfer | ~19 µs at 56 GB/s | |

### 3.7 Bill of materials and budget

| Item | Cost | Note |
| --- | --- | --- |
| Agilex 7 I-Series dev kit DK-DEV-AGI027-RA-B | ~$9,500 (US listing of the earlier RA version); RA-B listed at £7,672 ex VAT, 11-week lead time | The RA version is marked obsolete; order RA-B. Includes a one-year Quartus Pro licence |
| Quartus Prime Pro renewal | ~$3,600–4,000 per year | Price from 2021 listings; confirm |
| 4 x Gen5 x4 enterprise SSDs, 7.68 TB each | ~$4,000–12,000 | Prices vary widely (M4 price caution) |
| MCIO x16 to 4 x U.2/E3.S cabling or adapter, drive power | ~$300–800 (estimate) | Must match the kit's MCIO pin-out |
| Host | Existing GPU server with a full-length slot | Check the kit's length, power and airflow |
| **Total hardware** | **~$15,000–25,000** | Plus engineering time |

### 3.8 Plan

It fits S20 Gate 2 (Sep 30, 2027; FPGA interface test).

| Step | Exit test |
| --- | --- |
| M0 (now–Mar 2027): order the kit (11 weeks), drives and cables; port the host wrapper and write the NVMe initiator in simulation | cocotb tests for the initiator and the buffer manager pass |
| M1: link up; FPGA proxies one drive | fio passes, data compare clean |
| M2: four drives striped | Read at least 45 GB/s; FPGA hop latency measured |
| M3: KV mode (kvlog on HPS, KEEP/FETCH/DROP, NIXL back end, GDS to a GPU) | Dynamo/LMCache restores KV from the kit |
| M4: trace runs and GPU benchmark against a plain NVMe node | The M3 kill line: at least 30 % better tokens per dollar, or stop |

### 3.9 Risks and limits

- **Tests the engine, not the moat.** No NAND control, so short-retention programming and the endurance claim (M5) are not exercised. The raw-NAND board stays for that.
- Gen5 only (~56 GB/s); Gen6 needs Option D or the SoC.
- Kit-specific unknowns: 4 x 4 root-port mode on the MCIO tile, physical fit and airflow in a GPU server.
- The FPGA hop adds latency and a failure point compared with drives behind a plain switch. The engine must earn it with fewer flash writes, prefix reuse and one-command restores.
- Paid tools after the first year.

## 4. Sources

- Altera Agilex 7 I-Series dev kit user guide (R-tile 14C/15C, MCIO, AGIB027 2957A, 56 x 45 mm); Agilex 7 device overview (I-Series GPIO counts, R-tile bifurcation, HPS); Intel ARK (AGI 027: 287 Mb on-chip memory, quad-core Cortex-A53); Agilex 5 device overview and D-Series product table; AMD Versal Premium Gen 2 announcements; DigiKey listings for DK-DEV-AGI027-RA / RA-B; Intel licensing pages and community posts (Quartus Pro subscription, one-year licence with kits).
