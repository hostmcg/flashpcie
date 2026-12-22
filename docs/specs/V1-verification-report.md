# V1 Verification report: FPGA RTL and firmware

Status: v1.0, Dec 19, 2026. Commit 7f6b742. Reproduce with the commands in section 8.

## Bottom line

- **All 49 RTL tests pass** across 8 testbench tops, and both firmware host-test suites pass. Every RTL top lints clean under Verilator `-Wall`.
- **Coverage, merged over all tests:** 89.5% line+branch (667 of 745 points) and 62.8% toggle.
  - Of the 78 uncovered points, 57 sit inside functions with early `return`. Verilator 5.020 does not count those, and mutants M07-M10 prove the branches are exercised.
  - 21 points are real gaps, listed in section 6.
- **18 of 18 injected bugs (mutants) are caught.** Two needed new or tighter tests; both now fail on the bug.
- **This verification found no RTL bugs.** The new tests confirm correct behaviour under DMA backpressure, on every queue-creation argument error, and on every vendor-command argument error.
- **Not yet verified:**
  - synthesis and timing (needs Quartus Pro on the AWS VM; the open-source Yosys parser rejects the RTL's SystemVerilog casts);
  - the vendor-IP wrappers (PCIe hard IP + MCDMA, EMIF, NAND PHY), LDPC, HPS integration;
  - anything above one slice (switch, 4 slices, MCU).

## 1. Scope

| Layer | Files | Lines | Verified here |
| --- | --- | --- | --- |
| NAND sequencer | `rtl/nand_ctrl/nand_seq.sv` | 408 | yes |
| Per-die scheduler | `rtl/nand_ctrl/lun_sched.sv` | 297 | yes (1-plane and 4-plane builds) |
| NVMe front end | `rtl/host_nvme/nvme_ctrl.sv` | 617 | yes |
| Slice top (datapath, L2P, GC ports) | `rtl/top/slice_top.sv` | 401 | yes, end to end with 8 NAND die models |
| Vector engine | `rtl/vec/vec_filter.sv`, `vec_fp8.sv`, `vec_kvgather.sv` | 595 | yes |
| FTL and GC firmware (C99) | `fw/ftl`, `fw/gc` | 336 | host tests; GC also drives the RTL through ctypes |
| PCIe/MCDMA wrapper, EMIF, NAND PHY, LDPC, HPS glue | not written | — | no |

Test code: 2,545 lines of cocotb tests and a behavioural ONFI NAND model (SDR and NV-DDR, independent planes, per-die R/B#).

## 2. Regression results

Verilator 5.020, cocotb 1.9.2. Every test ran with line and toggle coverage instrumented.

| Testbench top | Tests | Pass | What it covers |
| --- | --- | --- | --- |
| nand_seq | 8 | 8 | ONFI read, program, erase, status, two-plane read, SDR and NV-DDR data |
| lun_sched | 3 | 3 | per-die queues across 8 dies, bus sharing |
| lun_sched_ampi (NPL=4) | 5 | 5 | independent plane reads, 78h polling, steady-state efficiency at QD 128 |
| nvme_ctrl | 9 | 9 | registers, Identify, admin and I/O queues, PRP and PRP lists to 128 KiB, phase wrap, errors, feature control; **new:** queue-creation argument errors, DMA backpressure |
| vec_filter | 4 | 4 | predicates, SELECT/BITMAP, gaps and backpressure, counters |
| vec_fp8 | 3 | 3 | MXFP8 E4M3 quantize/dequantize, bit-exact vs exact-fraction reference |
| vec_kvgather | 4 | 4 | out-of-order gather, scatter, errors, overlap; **new check:** all 8 tags used under slow media |
| slice_top | 13 | 13 | NVMe to NAND end to end: striping, unaligned reads, throughput, slow media (SDR and DDR), overwrites, GC copy/erase/reuse, FILTER, KV GATHER/SCATTER, feature matrix, sustained random overwrite with the C GC firmware; **new:** vendor-command argument errors |
| **Total** | **49** | **49** | |

The firmware host tests pass:
- `fw/ftl`: page map, greedy and cost-benefit GC, hot/cold streams, wear, bad blocks, trim, WA probe.
- `fw/gc`: slice GC firmware at 4 spare ratios.

The slice suite runs one test per call, because the cloud environment restarted twice during long background runs. Results: `sim/cocotb/slice_runs/*.xml`.

## 3. Coverage

Merged across all 49 tests (`sim/cocotb/coverage_report.py`). A point counts as hit if any test hit it, so `nand_seq` gets credit from its own tests and from the slice tests.

| Module | Line + branch | Toggle |
| --- | --- | --- |
| nand_seq | 169/179, 94.4% | 205/393, 52.2% |
| lun_sched | 49/55, 89.1% | 617/1391, 44.4% |
| nvme_ctrl | 239/272, 87.9% (77.2% before the new tests) | 1630/2746, 59.4% |
| slice_top | 68/71, 95.8% | 913/2040, 44.8% |
| vec_filter | 47/59, 79.7% | 1184/1700, 69.6% |
| vec_fp8 | 59/72, 81.9% | 1304/1332, 97.9% |
| vec_kvgather | 36/37, 97.3% | 1298/1777, 73.0% |
| **Total** | **667/745, 89.5%** | **7151/11379, 62.8%** |

How to read it:
- **Low toggle on wide buses is expected.** Address and LBA high bits do not toggle on a model with 8 dies and a 64-block store. It is not a functional gap.
- **Function bodies are under-counted.** 57 uncovered line points are `if ... return` lines inside SystemVerilog functions:
  - the predicate table in `vec_filter`;
  - the rounding and saturation paths in `vec_fp8`;
  - the Identify data function in `nvme_ctrl`;
  - the opcode maps in `lun_sched` and `nand_seq`.

  The tests check these values directly (Identify bytes, filter results against Python, FP8 bit-exact). Mutating them makes tests fail (section 4). Verilator 5.020 does not credit early returns inside functions.

## 4. Mutation testing (do the tests catch bugs?)

`sim/cocotb/mutation_test.py` injects one bug at a time into a scratch copy of the RTL and runs the owning tests.

| ID | Module | Injected bug | Result |
| --- | --- | --- | --- |
| M01 | nand_seq | READ confirm 30h sent as 31h | caught (6/8 tests fail) |
| M02 | nand_seq | change-read-column confirm E0h sent as E1h | caught |
| M03 | lun_sched | plane-1 transfer addresses plane 0 | caught |
| M04 | lun_sched | status polling with no back-off (performance bug) | caught |
| M05 | nvme_ctrl | CQ phase tag not inverted on wrap | caught (3/7) |
| M06 | nvme_ctrl | PRP2 treated as a data pointer for 3-page transfers | caught |
| M07 | vec_filter | `<` predicate includes equality | caught |
| M08 | vec_filter | `>=` predicate drops equality | caught |
| M09 | vec_fp8 | E4M3 saturation threshold off by one exponent | caught |
| M10 | vec_fp8 | dequantize saturates one binade early | caught |
| M11 | vec_kvgather | tag carries the wrong page index | caught |
| M12 | vec_kvgather | tag 0 never used: 7 requests in flight instead of 8 | **survived at first**; caught after the new tag-usage check |
| M13 | slice_top | GC race check ignores the row: a host overwrite during a GC copy is lost | caught |
| M14 | slice_top | overwrite does not invalidate the old copy for GC | caught |
| M15 | nvme_ctrl | Create I/O CQ accepts a non-contiguous queue | caught by new test |
| M16 | nvme_ctrl | KV gather/scatter accept a misaligned block table | caught by new test |
| M17 | nvme_ctrl | FILTER reads past the end of the namespace | caught by new test |
| M18 | nvme_ctrl | SQ fetch ignores DMA ready, so the request is lost under backpressure | caught by new test |

## 5. Tests added in this pass

| Test | Closes | Result on current RTL |
| --- | --- | --- |
| `nvme_ctrl.admin_argument_errors_and_registers` | 11 Create I/O CQ/SQ argument cases (bad QID, size 0, not contiguous, missing CQ, duplicate) and register read-back | pass |
| `nvme_ctrl.dma_backpressure_io` | Host drops DMA ready and withholds read data 40% of cycles; Identify, queue creation, 2-page PRP and 32-page PRP-list I/O must stay exact | pass |
| `slice_top.vendor_command_argument_errors` | 14 argument checks on C1h/C2h/C3h (namespace, length, alignment, partial table entries, range) return the right status and never reach NAND | pass |
| `vec_kvgather.gather_out_of_order` (tightened) | all 8 tags used and peak 8 in flight with slow media | pass |

The host model's DMA responder now takes a backpressure probability (`Host.dma(bp=...)`); the default of 0 keeps every earlier test unchanged.

## 6. Remaining gaps (21 real points), in priority order

| Gap | Points | Next step |
| --- | --- | --- |
| NAND program/read failure end to end: NVMe status Write Fault / Unrecovered Read Error, GC copy failure, scatter program failure | nvme_ctrl 317, 582; slice_top 340, 348; vec_kvgather 176 | Add status-fail injection to `nand_model.py`; one slice test per path |
| DMA backpressure at slice level: block-table fetch for gather/scatter | nvme_ctrl 487-488 | Run the slice vendor tests with `bp` > 0 |
| Write-data stalls into the NAND sequencer (`din_valid` low mid-page) | nand_seq 317, 375 | Random gaps on the write data path in the nand_seq test |
| Less common commands: Set Features with an unknown FID, Get Features FID 7, an unknown I/O opcode, CC.EN cleared with queues live | nvme_ctrl 331, 398, 401, 462 | Extend the admin argument test |
| Scheduler and datapath corners: plane ready at the first poll, write buffer full, FILTER finishing on a partial beat, BITMAP vs SELECT mode switch | lun_sched 279, slice_top 369, nvme_ctrl 291, vec_filter 130 | Targeted directed tests |
| FSM `default` arms (unreachable by design) | nand_seq 403, nvme_ctrl 345, 606 | Waive |

## 7. Not verified yet (needs hardware IP or tools)

| Item | Why not yet | Plan |
| --- | --- | --- |
| Synthesis, fit and timing on Agilex 5 | Quartus Pro is not in this environment. Yosys 0.x (yowasp) rejects the size casts (`6'(x)`) the RTL uses. | Quartus Pro on the AWS VM (P0.2); a `sv2v` pass would also let Yosys give an early size estimate |
| PCIe hard IP + MCDMA wrapper (`pcie_wrap_agx5`) | Wrapper not written; vendor simulation models needed | R1 on the dev kit |
| NAND PHY and DQS training | Needs the B32A pin and I/O data (ball coordinates still missing) | After the pin plan |
| LDPC | Make/buy decision C1 open | — |
| DDR5 EMIF, HPS firmware integration | Vendor IP | R1 |
| Multi-slice, switch, management MCU | Board level | Bring-up B1-B4 |
| Formal proofs (queue pointers, tag reuse, phase) | No formal tool installed | SymbiYosys after `sv2v`, or Questa Formal if licensed |

## 8. How to reproduce

```
cd sim/cocotb
COVERAGE=1 ./run_all.sh                      # 49 tests + firmware, coverage_<top>.dat per top (~35-40 min)
python3 coverage_report.py coverage_*.dat slice_runs/coverage_*.dat   # table, coverage_summary.json, coverage_uncovered.txt
python3 mutation_test.py                      # 18 mutants in /tmp/mut, mutation_results.json (~6 min)
for t in nand_seq lun_sched nvme_ctrl slice_top vec_filter vec_fp8 vec_kvgather; do
  verilator --lint-only -Wall ../../rtl/*/*.sv --top-module $t; done
```

## Dec 22 addendum: CXL.mem back end

New top `cxl_mem_ctrl` (S17) with 6 cocotb tests, all passing: cache hits and misses, 1,500 random reads and writes over 3 seeds against a byte-level golden model with eviction and write-back, out-of-range and disabled accesses, flash fill failures, flush, and write-back failures. Three planted bugs were each caught. The suite is now 55 tests (`run_all.sh`).
