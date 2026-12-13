# S6 Near-flash vector engine (prototype v0)

Status: DRAFT v0.1, Dec 11, 2026. The prototype engine lives inside each Agilex 5. Production uses a dedicated vector processor in the SoC.

## 1. Where it sits

```
NAND → ECC → [ vector engine ] → PCIe DMA → host / GPU (GPUDirect Storage)
              ▲ bypass when idle (zero added latency)
host → PCIe DMA → [ vector engine ] → write buffer → NAND   (compress / quantize on write)
```

- **Inline mode:** the transform is applied as data streams; the host still reads and writes by LBA.
- **Offload mode:** the host submits a compute command over a range and gets results (filter hits, gathered blocks).
- **Host API:**
  - v0: NVMe vendor-specific opcodes.
  - v1: map to the NVMe Computational Programs and Subsystem Local Memory command sets, so standard software stacks can drive it.

## 2. Throughput target

Line rate per FPGA is ~7.4 GB/s (Gen4 x4). The datapath is 256-bit at 400 MHz = 12.8 GB/s, so every function must keep up at ≥7.4 GB/s or fall back to bypass.

## 3. v0 functions

| # | Function | What it does | Sizing in Agilex 5 (estimate, confirm in synthesis) |
| --- | --- | --- | --- |
| F1 | Filter | Predicate scan on fixed-width records (int32/int64/fp32): =, <, >, range, AND/OR of up to 4 predicates. Returns bitmap or selected rows. | 8 x 32-bit lanes per cycle; logic + few DSPs |
| F2 | LZ4 decompress (read) / compress (write) | Transparent block compression | ~1-1.5 GB/s per engine, so 6 engines per FPGA |
| F3 | KV-cache gather/scatter | Assembles scattered 16 KiB KV pages (paged-attention block table) into contiguous buffers for the GPU, and the reverse on write | DMA descriptor engine + block table in DRAM |
| F4 | KV-cache quantize / dequantize | FP16/BF16 ↔ FP8 (and INT4 v1) with per-block scales | DSP blocks, 16 lanes per cycle |

## 4. Why F2 and F4 matter beyond compute

Storing KV-cache as FP8 instead of FP16, or LZ4-compressed, cuts the bytes written to NAND roughly 2x. That directly helps the **endurance risk in S4**, and doubles effective capacity and bandwidth for KV data. Worth weighing in the endurance decision.

## 5. v1 / research

- Sparse attention assist: score keys and return top-k token blocks, so only relevant KV pages cross PCIe.
- Zstd.
- User-loadable programs (NVMe Computational Programs).

## 6. Production engine (for C1)

- Dedicated vector processor: RISC-V V extension or custom SIMD, with local SRAM, beside the read path.
- Power budget 30-50 W (S7). This is the main lever if production exceeds 250 W.

## 7. Open items

1. Priority order of F1-F4 for your first demo (B4). I propose F3 + F4, the KV-cache story, first.
2. FP8 format (E4M3 vs E5M2) and scale granularity, matched to the inference stack you use.
3. Resource fit alongside NVMe + 12 NAND channels + LDPC in one Agilex 5. Check after first synthesis (R5).

## 8. R5 v0 status (Dec 13, 2026)

F1 filter is in RTL: `rtl/vec/vec_filter.sv`, tested by `sim/cocotb/test_vec_filter.py` against a Python reference.

- 8 x 32-bit lanes per beat, one beat per clock: **12.8 GB/s at 400 MHz**, measured in simulation with no gaps (16 KiB in 513 cycles).
- int32 and fp32 columns. Up to 4 predicates (=, !=, <, <=, >, >=, range), combined with AND or OR.
- Two outputs: SELECT (matching records, compacted into full beats) and BITMAP (one bit per record).
- Counters of records seen and records matched.
- fp32 compares use an order-preserving key: -0.0 < +0.0, and NaNs sort beyond infinity. That is documented, not IEEE semantics.
- int64 columns are v1.
- The tests cover random gaps and backpressure, every stream length from 1 to 40 records, and the counters. A deliberately broken comparison fails them.

### How it plugs into the slice

`slice_top`'s read stream is 32-bit (`blk_rdata`, one dword per clock). The plan for the next step:

1. A gearbox packs 8 dwords into a beat ahead of `vec_filter`.
2. A vendor NVMe opcode (v0, S2) carries the predicate set and a host result buffer. The controller reads the LBA range through the normal per-die path, feeds the stream through the filter, and DMAs only the results plus the two counters.
3. Plain reads bypass the engine, so there is no added latency when it's idle.

On the real card the NAND side runs much wider than the 32-bit simulation path, so the filter's 12.8 GB/s is above the ~7.4 GB/s Gen4 x4 line rate per FPGA, as section 2 requires.
