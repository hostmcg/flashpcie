# Document map

Updated Dec 26, 2026. Product name: Moonlight. Start with S0; it points to the owner of every detail.

## System and product

| Doc | What it is | Status |
| --- | --- | --- |
| [S0 System specification](S0-system-specification.md) | The whole system on one page: architecture, interfaces, functions, capacity, power, thermal, verification and compliance plan, open decisions | v0.6, Dec 22 |
| [Design readiness review](https://claude.ai/artifact/YPgfkzJou6o6vhMXaFR5ye) (claude.ai doc) | Critical path, missing vendor data, analyses, tests, tools, order of work | Dec 20 |
| [System block diagram](../diagrams/system-block-diagram.svg) | Card-level block diagram; regenerate with `docs/diagrams/system_block_diagram.py` | Dec 19 |
| [P0.1 Requirements baseline](P0.1-requirements-baseline.md) | Approved product requirements and bandwidth math | Approved Dec 11 |
| [P0.3 Board feasibility and FPGA choice](P0.3-board-feasibility-and-fpga-choice.md) | Why 4x Agilex 5 behind a switch | Dec 11 |
| [M1 CXL memory positioning](M1-cxl-memory-positioning.md) | Market for CXL memory expanders; Moonlight as the tier behind them; five joint-use modes; Host Memory Buffer in CXL memory; Moonlight-M; restore-vs-recompute value model; value proposition | v0.2, Dec 20 |
| [M2 Competitive re-evaluation](M2-competitive-reevaluation.md) | Dec 2026 landscape (245 TB SSDs, Gen6 SSDs, Kioxia GP, WEKA, Pliops, CMX, Phison); head-to-head; strategy options A/B/C | v0.1, Dec 20 |
| [M3 GB300 side-by-side and pitch](M3-gb300-side-by-side-and-pitch.md) | Slot audit, latency, Moonlight node beside GB300 racks, pitch summary, multi-card agent addendum | v0.1, Dec 22 + Dec 23 addendum |
| [M4 Value and moat](M4-value-and-moat.md) | Performance, energy and cost of a flash KV tier; Moonlight against commodity SSDs; moat test | v0.1, Dec 24 |
| [M5 Hybrid strategy and moat](M5-hybrid-strategy-and-execution-moat.md) | Options A + B combined; moat against Pliops and NVIDIA; section 6a checks it against the S20 tests | Proposal v0.1, Dec 26 |
| [P2 Performance model](P2-performance-model.md) | Read, write and IOPS per stage, with binding limits | v0.1, Dec 14 |
| [Preliminary datasheet](https://claude.ai/artifact/SRPsgi9yBLABgY1XPcGgrD) (claude.ai doc) | Moonlight datasheet, all values marked as targets or estimates | Rev 0.3, Dec 20 |
| [Product brief](https://claude.ai/artifact/DCA7uqZYbxisvpZT5Cnyzb) (claude.ai design; source in docs/marketing/brief) | One-page marketing brief, Letter | Dec 19 |

## Block specs

| Doc | Block | Status |
| --- | --- | --- |
| [S1 Block decomposition](S1-block-decomposition.md) | Blocks B1-B15 and interfaces I1-I12 | v0.1 |
| [S2 Host and NVMe front end](S2-host-nvme-frontend.md) | PCIe endpoint, NVMe feature set, vendor commands C1h-C3h | Built in RTL |
| [S3 NAND channel controller](S3-nand-channel-controller.md) | ONFI sequencer, scheduler, pin budget, ECC | Built in RTL (no PHY, no LDPC) |
| [S4 Firmware and FTL](S4-firmware-ftl-partition.md) | FTL, GC, endurance and write amplification | Built in C |
| [S5 DRAM and mapping table](S5-dram-mapping-table.md) | L2P sizing; DDR5 x32+ECC per FPGA | v0.2, Dec 19 |
| [S6 Near-flash vector engine](S6-near-flash-vector-engine.md) | Filter, KV gather/scatter, MXFP8 | F1, F3, F4 built in RTL |
| [S7 Power tree and budget](S7-power-tree-and-budget.md) | Card power, rails, input stage | v0.1 + Dec 19 updates |
| [S8 Clocks, reset, management](S8-clocks-reset-management.md) | Clock tree, configuration, MCU, debug | v0.1 |
| [S9 Mechanical and thermal](S9-mechanical-thermal.md) | Envelope, airflow, heatsinks, cooling sweep, rev C cooling and NAND package model | v0.3, Dec 20 |
| [S11 Feature control and workloads](S11-feature-control-and-workloads.md) | Build x SKU x host feature gating; workload catalogue | v0.1, built |
| [S14 NAND die vs package](S14-nand-die-vs-package-roadmap.md) | Vendor packages, known-good die, wafers, stacked flash (HBF); roadmap and SoC NAND requirements | v0.1, Dec 20 |
| [S15 NVIDIA integration and NIXL plug-in](S15-nvidia-integration-nixl-plugin.md) | GDS recipe, Moonlight NIXL backend (striping without RAID0, FP8 transform), Dynamo/LMCache, upstreaming | v0.1, Dec 20 |
| [S16 Small-block GPU-initiated mode](S16-small-block-gpu-initiated-mode.md) | 512 B reads for NVIDIA SCADA / Storage-Next; SLC partition, codewords, 64-channel option | v0.1, Dec 20 |
| [S17 CXL.mem memory mode](S17-cxl-mem-mode.md) | Moonlight-M back end: HDM decode, DRAM page cache over flash, write-back, flush; RTL `rtl/cxl/cxl_mem_ctrl.sv`, 6 tests | v0.1, Dec 22 |
| [S18 Card-to-card fabric](S18-card-fabric.md) | Link choice beyond PCIe (scale-up Ethernet proposed), 64-card rack concept and drawings | Proposal v0.1, Dec 24 |
| [S19 Llama 4 at maximum users](S19-llama4-max-users.md) | KV data flow, users per rack, what breaks first, proposed card changes | Analysis v0.1, Dec 24 |
| [S20 Trace tests and plan](S20-trace-tests-and-plan.md) | Cache tests on real public traces, corrections to S18/S19/M4, moat candidate, gated plan | Proposal v0.1, Dec 25 |
| [S21 KV-native flash layout and capacity](S21-kv-native-flash-layout-and-capacity.md) | Chunk-mapped cache layout (no GC copies, WA 1.0, table 76x smaller in test), card optimizations in priority order, capacity plan; firmware `fw/kvlog`, 8 tests | v0.1, Dec 26 |
| [S22 Single-FPGA alternatives, Option C](S22-single-fpga-alternatives-option-c.md) | Why 4 FPGAs; single-FPGA alternatives A-E; Option C in detail: KV engine on the Agilex 7 I-Series dev kit with 4 Gen5 drives (data path, RTL reuse, BOM ~$15-25k, plan to S20 Gate 2) | Proposal v0.1, Dec 26 |

## Board

| Doc | What it is | Status |
| --- | --- | --- |
| [S12 PCB and schematic plan](S12-pcb-schematic-plan.md) | Schematic as code, power SPICE, PLP | Dec 17 + Dec 19 PLP update |
| [S13 PCBA rev B layout](S13-pcba-revB-layout.md) | Thermal-lane placement, JLCPCB stackup and rules, pours, IR drop; addenda for DDR5 x32, switch package, PLP bank and cooling | Dec 18 + two Dec 19 addenda |
| [P1 PCBA placement package](P1-pcba-placement-package.md) | Rev A placement. **Superseded by S13 for placement**; sections 4.1-4.3 (pin-out, switch port map, FPGA pin plan) still apply | Rev A |

## Verification

| Doc | What it is | Status |
| --- | --- | --- |
| [V1 Verification report](V1-verification-report.md) ([doc](https://claude.ai/artifact/Kup3VeDr3fFzEjiyhWSkg4)) | 55 tests (6 CXL added Dec 22), coverage, mutants, gaps, what is not verified; plus fw/kvlog host tests (8, Dec 26) | v1.0, Dec 19 + Dec 22 addendum |
