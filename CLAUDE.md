# flash-card: context for Claude Code

Owner: Mike Gajjar. Claude runs the development and comes back to Mike only when stuck or for a key decision.
Mike wants status updates, honest numbers, no optimistic projections.

## Product
- x16 PCIe NVMe flash card with near-flash compute. 64 GB/s read, 16 GB/s write; stretch over 112 GB/s on Gen6.
- Prototype board (rev A):
  - Four identical 62 mm slices, each an Altera Agilex 5 E-Series 065A (B32A) with 3x DDR5 (x32+ECC, 8 GiB) and 6x 16-die TLC NAND packages on the bottom side.
  - Behind a Broadcom PEX89072 72-lane Gen5 switch.
  - 384 x 1 Tb dies: 52.8 TB raw, 48 TB usable.
  - Power ~153 W.
- Stages:
  - 0: Gen4 x4 per FPGA, ~30 GB/s.
  - 1: 2x x4, ~56 GB/s, same board.
  - 2: Gen6 rev B with Versal Premium Gen 2, ~80 GB/s.
  - 3: SoC, ≥112 GB/s.
- System spec: docs/specs/S0-system-specification.md; doc map docs/specs/README.md; block diagram docs/diagrams/; verification docs/specs/V1-verification-report.md (49 tests, coverage, mutants).
- Datasheet (doc): https://claude.ai/artifact/SRPsgi9yBLABgY1XPcGgrD; product brief (design): https://claude.ai/artifact/DCA7uqZYbxisvpZT5Cnyzb; block diagram page: https://claude.ai/artifact/KLbotdAkGxTUcYrsxPg1NR; V1 doc: https://claude.ai/artifact/Kup3VeDr3fFzEjiyhWSkg4
- Program plan / status sheet: https://claude.ai/artifact/BcLhX4NUQMC9qn7yvrhvdu. Plan tab rows: P0.1-P0.3 4-6, S1-S10 7-16, SC1-SC7 17-23, R1-R6 24-29, K1-K7 30-36, B1-B4 37-40, C1-C3 41-43. Column E is status, J is notes.
- Placement review page: https://claude.ai/artifact/E9FbmBdEndXBYZfAcxVCQL

## Decisions made by Mike
- Gen5-first; free tools (Agilex 5, free Quartus Pro), leave a path to paid tools.
- 1 DWPD for 5 years on KV-cache / large-block writes; ~0.4 DWPD on random writes accepted.
- No encryption. Max random-read IOPS. PLP if needed. Second x16 if needed (2x MCIO 8i).
- 72-lane switch. 16-die NAND packages. No QSFP28.
- Dev-kit allocation deferred.
- Dec 20: product name is **Moonlight**.
- Dec 20: rev C cooling (bottom duct 30 %, 1.5 mm Cu ribbed backplate, 0.5 mm 6 W/mK NAND pads) + NAND thermal node model; NAND case <= 70 C to 45 C inlet at 22 CFM (S9 s8).
- Dec 20: positioning = capacity tier behind CXL memory expanders, not a DRAM replacement (M1). Roadmap items R1-R10 in S0 s12 (HMB in CXL memory, DMA into CXL memory, SoC NAND PHY 4.8 GT/s + Toggle 6.0 SCA, HBF-class stacks on UCIe ~2028). NAND stays in vendor packages through the first SoC (S14).
- Dec 20: NVIDIA adoption = NIXL backend `MOONLIGHT` (S15; GDS P2PDMA does not support RAID0, so stripe in the plug-in) + small-block SCADA mode (S16). Value model `sim/value/kv_value.py`: break-even restore GB/s per node grows with GPU FLOPs (70B@32K: H100 7, B200 16, Rubin 62). `sim/perf/small_block.py`: TLC ~27 M 512 B IOPS, SLC partition 73-89 M, 64 ch/512 dies ~118 M.
- Dec 20: competitive re-eval (M2): 245-256 TB QLC SSDs ship; 4x Gen6 SSDs = 112 GB/s; Kioxia GP2 18 M 512 B IOPS; WEKA AMG, Pliops, CMX sell KV tiers. Recommended strategy B = in-node KV engine on commodity drives, raw NAND as SKU 2 (S0 decision 12, pending Mike).
- Dec 22 (Mike): PLP 20 caps + mandatory 90 W firmware flush cap (EOL 33.0 ms, 1.32x); split 12 V approved; single controller at stage 2; production chip 64 NAND ch / 512 dies / 64 TB (114 GB/s at 2,400 MT/s); standard vendor NAND packages; CXL.mem back end rtl/cxl/cxl_mem_ctrl.sv (S17, 6 tests). Repo: github.com/hostmcg/flashpcie (Claude GitHub app installed Dec 24; main pushed). Strategy A/B/C still open.
- Dec 19: DDR5 x32+ECC per FPGA (3 x16 parts, 32 Gb), keep 12 NAND channels (E-Series limit; S5 v0.2).
- Dec 19: stay on PEX89072 until Microchip/Astera give clear data (S13 addendum).
- Dec 19 (optimization, reversible): PLP bank 22 -> 28 caps (CPLP3 x6, CPLP4 x2); EOL hold-up 34.5 ms = 1.38x.

## Open decisions (waiting on Mike)
1. FP8 format: E4M3 (built) vs E5M2.
2. FP8 scale: strict OCP MX vs no-clip (recommended; `cfg_noclip` in vec_fp8).
3. On-media FP8 layout. Proposed: one 16 KiB media page = FP8 codes of two FP16 KV pages; scales in a per-sequence scale page.
4. Strategy: hybrid A+B with endurance-through-NAND-control moat proposed in M5 (Dec 26); A/B/C still open.
5. Still needed:
   - Agilex 5 B32A pin table and Altera/Broadcom contacts;
   - the PCI-SIG CEM drawing;
   - S10 spec sign-off;
   - an AWS VM (P0.2).

## Feature control (S11)
Every feature is gated three ways: build (`FEAT_PRESENT`), SKU (`feat_allow`) and host (Set Features 0xC0, lockable). Effective = all three ANDed. New features get a bit, a bypass, and on/off tests. See `docs/specs/S11-feature-control-and-workloads.md` for the map and the workload catalog.

## Repo map
- `docs/specs`: requirements (P0.1), block specs S1-S9, placement package (P1). Each spec ends with an implementation-status section.
- `rtl/nand_ctrl`:
  - `nand_seq.sv`: microcoded ONFI sequencer, SDR plus NV-DDR page data.
  - `lun_sched.sv`: per-die scheduler.
- `rtl/host_nvme/nvme_ctrl.sv`: NVMe front end. Admin and I/O queues, PRP lists up to 128 KiB, block port with 8 blocks in flight. Vendor opcodes FILTER 0xC1, KV GATHER 0xC2 and KV SCATTER 0xC3 (documented in S2).
- `rtl/top/slice_top.sv`: one FPGA slice.
  - NVMe → per-die 4 KiB buffers → scheduler → NAND.
  - Log-structured L2P map.
  - Firmware GC ports: free-block queues, copy, erase.
- `rtl/vec`: near-flash vector engine (S6).
  - `vec_filter`: F1, 8 lanes.
  - `vec_fp8`: F4, MXFP8 E4M3 quantize/dequantize.
  - `vec_kvgather`: F3, block-table gather/scatter.
- `fw/ftl`: C99 FTL (`make test`); `tools/wa_point` gives the write-amplification prediction.
- `fw/kvlog`: KV-native cache layout (S21): chunk map, FIFO eviction without copies, lifetime streams, admission; `make test` (8 tests); `tools/kv_point` compares with the page-mapped FTL.
- `fw/gc`: slice GC firmware (`slice_gc.c`) that drives slice_top's GC ports; `make test` runs the host test; the RTL test calls it via ctypes.
- `sim/cocotb`: tests; `nand_model.py` is a behavioural ONFI NAND, SDR and DDR.
- `hw/kicad`: `placement.py` → `placement.json` → `make_board.py` → `flash-card.kicad_pcb`; SVGs; KiCad 7 Python.
- `docs/costs/build_xlsx.py`: cost workbook and drawings.

## Tools and how to run
- Verilator 5.020 and cocotb 1.9.2. cocotb 2.x needs Verilator ≥ 5.036.
- KiCad 7 (pcbnew Python). LibreOffice for xlsx recalculation.
- Tests:
  - `cd sim/cocotb && QUICK=1 ./run_all.sh`: ~5 min, all unit tops plus the short slice tests.
  - `./run_all.sh`: full suite, 49 tests (lun_sched_ampi is a 4-plane variant of lun_sched), ~35 min. `COVERAGE=1` adds line/toggle coverage; `coverage_report.py` merges; `mutation_test.py` runs 18 mutants.
  - The runner fails if any declared test doesn't run.
- One top: `make TOPLEVEL=<top> [TESTCASE=a,b]`.
- Lint: `verilator --lint-only -Wall <files> --top-module <top>`. All tops lint clean.

## Conventions
- After a change: lint clean, run the affected top, then the full suite before committing.
- Check every new test by breaking the RTL on purpose; the test must fail.
- Each commit message says what changed and the test count.
- Update the spec's status section and the Plan sheet note for the task.

## Next steps
1. FP8 inline on gather/scatter, once the layout is decided.
2. FDP (feature bit 6) and multiple namespaces (S11 priority 2), pending Mike's call.
3. FPGA I/O PHY for NV-DDR (SERDES, DQS training), after the Agilex 5 pin/IO details arrive.
4. KiCad: schematic capture (K2) after S10 sign-off.

## Performance model
`python3 sim/perf/perf_model.py` gives per-stage read, write and IOPS with the binding limit; the write-up is in `docs/specs/P2-performance-model.md`. NAND tR and program-rate values are placeholders until the datasheet arrives. Rerun the model when they change.

## Rev B PCBA (2026-12-18, S13)
- Placement rev B in hw/kicad/placement.py (rev A kept). Board: `cd hw/kicad && python3 placement.py && python3 make_board.py`
  (14 layers JLC141611-2313A, pours from pours.py, rules from gen_rules.py). Routing on hold until ball maps arrive.
- Thermal: `sim/thermal/run.sh`. IR drop: `python3 sim/pdn/ir_drop.py` (tree.py reads its result for SPICE).
- Routing gate once routed: `python3 hw/kicad/check_routing.py`.
