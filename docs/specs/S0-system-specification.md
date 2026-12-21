# S0 System specification: Moonlight, x16 NVMe flash card with near-flash compute

Status: v0.5, Dec 20, 2026 (competitive re-evaluation M2: strategy decision 12 pending). v0.4 Dec 20 (R11-R13: NVIDIA integration and small-block mode; S15, S16; value model in M1 s9). v0.3 Dec 20 (section 12 roadmap: CXL memory joint use, Host Memory Buffer, NAND die and stacked-flash options; M1, S14). v0.2 Dec 20 (product named Moonlight; rev C cooling, NAND thermal model refined). v0.1 Dec 19. Top-level document. It states what the system is and points to the spec that owns each detail. Where a number here and a block spec disagree, the block spec wins and this page is out of date.

Diagram: `docs/diagrams/system-block-diagram.svg` ([page](https://claude.ai/artifact/KLbotdAkGxTUcYrsxPg1NR)). Datasheet: [Moonlight preliminary datasheet](https://claude.ai/artifact/SRPsgi9yBLABgY1XPcGgrD). Verification: V1 (regenerate with `python3 docs/diagrams/system_block_diagram.py`).

## 1. What the system is

A full-height, full-length PCIe add-in card that puts 48 TB of TLC flash and a near-flash vector engine behind one x16 slot. It is built for AI inference servers that offload KV-cache and stream model or feature data from flash, and it also serves as a general high-bandwidth NVMe device.

Development runs in four stages on two boards (P2):

| Stage | Hardware | Host link | Seq. read (modelled, typical) | 4K random read (modelled) |
| --- | --- | --- | --- | --- |
| 0 | This board: 4x Agilex 5 behind a Gen5 switch, Gen4 x4 per FPGA | Gen5 x16 | 30 GB/s | 7.2 M IOPS |
| 1 | Same board, 2x Gen4 x4 per FPGA | Gen5 x16 | 56 GB/s | 13.3 M IOPS |
| 2 | Rev B board: Versal Premium Gen 2, Gen6 switch | Gen6 x16 | 82 GB/s | 17.8 M IOPS |
| 3 | Production SoC, single controller | Gen6 x16 | 114 GB/s | 25.3 M IOPS |

All performance numbers are model outputs (`sim/perf/perf_model.py`), with NAND timing placeholders until the NAND datasheet arrives (SC5). Nothing has been measured on hardware yet.

## 2. Architecture

- **Host side:** the slot's Gen5 x16 link goes to a Broadcom PEX89072 72-lane switch. Its ports: x16 up to the edge, x8 down to each of 4 slices (x4 active at stage 0), x16 to two MCIO 8i connectors for a second host link or expansion, and x8 spare (P1 4.2).
- **Slice (x4, identical):** one Agilex 5 E-Series 065A FPGA (B32A) with:
  - its own PCIe endpoint, NVMe controller, datapath, FTL firmware on the HPS Arm cores, LDPC, and vector engine;
  - 12 NAND channels to 6 bottom-side 16-die TLC packages (96 dies, 12 TB usable);
  - DDR5 x32+ECC (3 x16 parts, 32 Gb, 8 GiB) for the L2P table, write buffer and metadata;
  - its own VRMs, QSPI configuration flash, temperature sensor and an x4 MCIO expansion port.
- **On the prototype the host sees 4 NVMe controllers**, one per slice. They are aggregated by striping (Linux md RAID0 or the application). A single-controller view is an SoC requirement (S1 risk 3).
- **Management:** a Cortex-M MCU on 3.3 Vaux handles:
  - NVMe-MI over SMBus;
  - PMBus to every regulator, hot-swap and the PLP controller;
  - FPGA configuration and resets;
  - the power-fail broadcast;
  - temperature sensors, FRU EEPROM, LEDs and USB debug (S8).

## 3. External interfaces

| Interface | Spec | Notes | Owner |
| --- | --- | --- | --- |
| PCIe host link | CEM x16 edge, Gen5 (Gen6 at stage 2+); refclk common clock, no SRIS; lane reversal allowed | Upstream port of the switch | P1 4.1, S2 |
| Second host link / expansion | 2x MCIO 8i (x16), DNP on the prototype | From switch spare lanes | P1 4.2 |
| Per-slice expansion | MCIO 4i (x4 from the FPGA GTS), DNP | For test or a daughtercard | P1 |
| Management | SMBus (slot B5/B6): NVMe-MI basic in v0, full NVMe-MI in v1 | MCU | S8 |
| Out-of-band | 1GbE RJ45 on the bracket (management), USB-C debug | MCU, debug mux | S8, P1 |
| Power | Slot +12 V (66 W), +3.3 V, 3.3 Vaux; 12V-2x6 aux on the tail | The slices need the aux connector; the MCU keeps them off without it | S7, S12 |

## 4. Host-visible function

| Area | v0 (built in RTL and tested) | v1 (planned) |
| --- | --- | --- |
| Protocol | NVMe 2.0 base + NVM command set, stock Linux driver | |
| Queues | Admin + I/O SQ/CQ pairs, MSI-X per CQ | up to 64 pairs, depth 1024 |
| Data transfer | PRP lists up to MDTS 128 KiB | SGL, MDTS 512 KiB |
| I/O commands | Read, Write, Flush | Dataset Management (TRIM), Write Zeroes |
| Admin | Identify, Create I/O queues, Get/Set Features, error statuses | Format NVM, FW download/commit, SMART/log pages in full |
| Vendor commands | FILTER 0xC1, KV GATHER 0xC2, KV SCATTER 0xC3 (S2) | inline FP8 on gather/scatter |
| Vector engine | F1 filter (8 lanes, SELECT/BITMAP), F3 KV gather/scatter, F4 MXFP8 E4M3 quantize/dequantize (S6) | compression, vector search assist |
| Feature control | Every feature gated by build x SKU x host; Set/Get Features 0xC0/0xC1 with lock; Identify vendor report (S11) | FDP (bit 6), multiple namespaces, ZNS, KV command set |
| Mapping | Log-structured L2P, 16 KiB indirection unit (the only mode since the Dec 19 DDR5 change) | |

## 5. Capacity, endurance and data integrity

| Item | Value | Owner |
| --- | --- | --- |
| Raw / usable | 384 x 1 Tb TLC dies = 52.8 TB raw, 48 TB usable (~10% OP) | P0.1 |
| Growth | ~80-105 TB with 2 Tb dies in the same footprints | P1 |
| Endurance | 1 DWPD for 5 years on KV-cache / log-structured / large-block writes; ~0.4 DWPD on small random writes | S4 |
| Write amplification (measured in the FTL model) | 1.00 sequential / KV log; 3.9-4.5 random at 10% OP | S4 |
| ECC | LDPC: hard-decision v0, soft-decision or licensed IP v1 (make/buy C1) | S3 |
| DRAM protection | DDR5 side-band ECC on the x32 interface | S5 |
| Power-loss protection | 28 x 470 µF polymer bank at 30 V; hold-up 34.5 ms at end of life against a 25 ms flush window (1.38x) | S7, S12, S13 |
| Encryption | None (decided Dec 11) | P0.1 |

**Proposed reliability targets (not yet approved):**
- UBER < 1 sector per 10^17 bits read.
- MTTF 2.0 M hours at 0-55 °C inlet, matching current Gen5 enterprise SSDs.
- These need the LDPC design and NAND data before they can be committed.

## 6. Power

| Item | Value | Owner |
| --- | --- | --- |
| Card power, prototype estimate | ~153 W: 4 slices x ~30 W + switch zone ~34 W | P1, S7 |
| Envelope | 150-250 W; the production SoC is near 250 W at the high end | S7 |
| Input split | Slot 12 V feeds the switch domain only; aux 12 V feeds the slices and PLP | S12 |
| Rails | 8 rail types per slice and switch; all pass SPICE (DC at the balls, Z(f) to 20 MHz, load step, ripple) | S12, S13 |
| Plane IR drop | Worst 27.6 mV on the 12 V bus; core rails ≤ 9.5 mV, 0.6 mV after remote sense | S13 |
| Power-up | All rails good 69 ms after 12 V; Agilex group order and CvP 10 ms window met | S12 |

## 7. Thermal and mechanical

| Item | Value | Owner |
| --- | --- | --- |
| Form factor | CEM full-height, full-length, 312 x 111.15 mm, dual-slot passive | S9 |
| PCB | 14 layers, 1.58 mm; JLCPCB FR-4 for the prototype, low-loss laminate for production | S13 |
| Airflow | Card tail to bracket; 18 CFM (~380 LFM) up to 40 °C inlet, 22 CFM at 45 °C | S9 |
| Cooling package (rev C) | Per-slice heatsink over FPGA + VRMs + DDR5; switch heatsink over its VRMs; bottom duct with 30 % of the air; 1.5 mm Cu ribbed backplate; 0.5 mm 6 W/mK NAND pads | S9 s8 |
| Junction / case at 35 °C inlet, 18 CFM | FPGA 70.0, switch 85.2, DDR5 68.7, VRM 91.5, NAND case 58.7 °C | S9 s8 |
| Same at 45 °C inlet, 22 CFM | FPGA 77.4, switch 92.5, DDR5 76.3, VRM 98.8, NAND case 66.7 °C | S9 s8 |

**NAND is within its 70 °C case limit across 0-45 °C inlet.** This holds with the rev C cooling stack and the refined NAND package model (S9 section 8). A standard-temperature NAND part works; an 85 °C part is optional margin. The switch regulators now have the smallest margin at 45 °C inlet: 6.2 °C at 22 CFM.

## 8. Firmware and software

| Layer | Runs on | Status |
| --- | --- | --- |
| NVMe front end, datapath, L2P, NAND sequencing | FPGA RTL (SystemVerilog) | Built, tested in simulation (V1) |
| FTL policy, GC (greedy, reserve block, die masking, hot/cold streams) | HPS Arm cores, C99 | Built, host-tested; GC drives the RTL in co-simulation |
| Board management, NVMe-MI, PMBus, sequencing | MCU | Specified (S8), not written |
| Host | Stock Linux `nvme` driver; md RAID0 across 4 controllers; fio, nvme-cli, gdsio | |

## 9. Verification and compliance plan

- **Pre-silicon:** cocotb + Verilator, 46 tests across 8 RTL tops plus firmware host tests, with line and toggle coverage (V1). Power integrity in ngspice; IR drop and thermal in in-house solvers; KiCad DRC with 218 rules.
- **Hardware bring-up (R1, B1-B4):** dev-kit PCIe enumeration and NVMe with fio; NAND PHY training on a single package; then the full board.
- **Compliance targets for the product:**
  - PCI-SIG Gen5 (then Gen6) compliance and the CEM electrical spec;
  - NVMe 2.0 conformance (UNH-IOL);
  - NVMe-MI;
  - FCC Part 15 Class A, CE, UL/IEC 62368-1, RoHS and REACH;
  - OCP Datacenter NVMe SSD spec where it applies.
  
  None of these has been started. They belong to the MVP plan.

## 10. Open decisions (waiting on Mike)

1. **NAND temperature grade:** rev C makes a 70 °C part workable to 45 °C inlet (section 7); 85 °C is optional margin.
2. **PLP:** the Dec 19 change adds 6 caps (28 in total), which gives 1.38x at end of life without shedding flush power. The alternative is the 90 W flush cap in firmware. Keep both, or revert the caps.
3. Approval of the split 12 V domains (S12).
4. FP8 format, scale and on-media layout (S6).
5. GitHub repository access.
6. Vendor data:
   - PEX89072 and NAND ball maps (NDA);
   - the B32A ball-coordinates file (`altera-pbc-b32a-a5e.xlsx`).
7. Switch alternatives (Microchip PM50068, Astera PF5/PF60641L): staying on the PEX89072 until those vendors provide data.
8. **CXL memory mode (Moonlight-M) in the production SoC**, or NVMe-only with CXL partners (M1 section 6). Recommendation: NVMe-only first, PCIe 6 controller option kept open for CXL.
9. **NAND form for production:** vendor packages (recommended) or custom packages from known-good die or wafers at volume (S14).
10. **Production controller channel count:** 48 channels (today's layout) or 64 channels and 512 dies, which small-block mode needs to pass 100 M reads/s (S16). Needs a board study: 32 NAND packages against 24.
11. **Single controller at stage 2** instead of stage 3 (R11): moves NVMe aggregation into the Versal design.
12. **Strategy after the Dec 2026 competitive re-evaluation (M2):** A) raw-NAND card as specified; B) in-node KV-cache engine card on commodity Gen6/QLC/XL-Flash drives, raw NAND as a later cost-down SKU (recommended); C) partner or license. Single 245–256 TB SSDs and 4x Gen6 SSDs (112 GB/s) now match Moonlight's capacity and bandwidth claims.

## 11. Document map

See `docs/specs/README.md` for every spec, its status and what it supersedes.

## 12. Roadmap beyond the stage table

Moonlight is positioned as the capacity tier behind CXL memory expanders, not as a DRAM replacement (M1). NAND stays in vendor packages through the first production SoC; the die roadmap sets SoC requirements (S14).

| Item | Stage | What it is | Owner |
| --- | --- | --- | --- |
| R1 Tier behind CXL DRAM | 0 | Hot KV in GPU, warm in DRAM + CXL, cold in Moonlight via Dynamo KVBM / LMCache; stock NVMe and GDS | M1 J1 |
| R2 DMA into CXL memory | 1 | NVMe reads and KV GATHER (C2h) into buffers pinned on the CXL NUMA node; demo and benchmark | M1 J2 |
| R3 FP8 on eviction | 1 | KV evicted from CXL DRAM stored as MXFP8, widened on the way back | M1 J3, S6 |
| R4 Host Memory Buffer | 2 | L2P table (4 KiB mode, or capacity beyond 96 TB) kept in host memory placed on the CXL node; on-card DDR5 keeps a mapping cache and 16 KiB mode | M1 section 5, S5 |
| R5 Filter into a CXL accelerator | Partner demo | Filter output written into a Marvell Structera A's DRAM | M1 J5 |
| R6 SoC NAND interface | 3 | 4.8 GT/s or faster; Toggle DDR 6.0 with SCA and ONFI NV-LPDDR4; at least 8 CE per channel (16 for 32-die packages) | S14 section 5 |
| R7 Denser NAND | 3 | 96 TB with 2 Tb dies or 32-die packages; DDR5 or HMB sized for the mapping table | S14 sections 3, 6 |
| R8 Custom NAND packages | 3+ (volume) | Known-good die or wafers packaged by an OSAT, if volume earns supply | S14 section 4 |
| R9 Stacked flash in the SoC package | 4 (about 2028) | HBF-class stacks (up to 512 GB, 0.4–3.0 TB/s) on UCIe as a hot read tier; reserve a UCIe port | S14 section 5 |
| R10 CXL memory mode | Decision | Moonlight-M: flash as CXL.mem behind a DRAM cache | M1 section 6 |
| R11 Single-controller NVMe view | 2 (moved up from 3) | One NVMe controller for the whole card, so GDS's P2PDMA path works without RAID0 | S15 section 1 |
| R12 Moonlight NIXL plug-in | 0–1 | NIXL backend `MOONLIGHT` striping over the 4 slices with cuFile batch I/O; `MOONLIGHT_FP8` transform backend; upstream to ai-dynamo/nixl | S15 |
| R13 Small-block GPU-initiated mode | 3 (demo at 0) | SLC hot partition, 512 B / 1 KiB codewords, GPU-resident queues; ~73-89 M 512 B reads/s at 48 channels, ~118 M at 64 | S16 |

**Value model (M1 section 9):** the restore bandwidth a GPU node needs to beat recompute grows with GPU compute. For Llama-70B at 32K: 7 GB/s on H100, 16 on B200, 62 on Rubin. One Gen5 SSD (14 GB/s) is already short on B200; Gen6 Moonlight (114 GB/s) stays ahead through Rubin.
