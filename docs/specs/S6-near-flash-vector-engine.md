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

### F4 FP8 quantize / dequantize (Dec 13, 2026)

In RTL: `rtl/vec/vec_fp8.sv`, tested by `sim/cocotb/test_vec_fp8.py`.

- **Format: OCP Microscaling MXFP8 E4M3.** Each block of 32 elements shares a power-of-two E8M0 scale. This replaces the per-16 KiB-page scale in the table above, for three reasons:
  - it quantizes in one pass at line rate;
  - the scale is exact (it only shifts exponents);
  - it's a published format that Blackwell-class GPUs read natively.
- FP16 or BF16 in and out. Round to nearest even.
- Elements saturate at ±448. Dequantized values saturate at the format's largest finite value, never Inf.
- A block containing Inf or NaN produces a NaN scale, as the MX spec requires.
- 16 lanes, one beat per clock in both directions (515 cycles for 512 beats).
- Verification: bit-exact against an exact-fraction reference, on random, Gaussian, outlier and any-code inputs plus edge cases. Deliberately breaking round-to-even ties makes the tests fail.
- **Accuracy:** relative error on elements within 64x of their block's maximum.

| Input, scale rule | Mean error | Worst error | Worst error on the block's largest element |
| --- | --- | --- | --- |
| Gaussian FP16/BF16, MX standard | ~2.3% | 12.4% | 12.4% (13-20% of blocks clip at 448) |
| Gaussian FP16/BF16, no-clip | ~2.25% | 5.9% | 5.9% |
| With outliers, MX standard | ~2.3% | 12.2% | 12.2% |
| With outliers, no-clip | ~2.2% | 5.9% | 5.9% |

- **The clip issue.** The MX rule `k = floor(log2 max) - 8` puts the block maximum in [256, 512). E4M3 stops at 448, so a block maximum whose significand is above ~1.81 is clipped by up to 12.5%. In KV-cache, the block maximum is often the value that matters most.
  - `cfg_noclip=1` raises k by one in that case. The block maximum then loses at most half a step (≤ 6.25%), at the cost of one binade of resolution for the small values in that block.
  - Both settings are built and tested.
- **Open for Mike:**
  - E4M3 vs E5M2 (item 2 above). Only E4M3 is built.
  - Strict MX scale vs no-clip. No-clip proposed as the default: GPUs read the result the same way, since only the choice of scale changes.

### F3 KV-cache gather / scatter (Dec 13, 2026)

In RTL: `rtl/vec/vec_kvgather.sv`, tested by `sim/cocotb/test_vec_kvgather.py`.

- The host loads a block table (logical page i → media LBA, up to 64 entries in v0) and issues one command.
  - **Gather** reads the pages and DMAs page i to `base + i * PAGE`.
  - **Scatter** does the reverse.
- Up to 8 media requests are in flight. Read data may come back out of order and interleaved between pages. Each beat is tagged and goes straight to its host address, so no reorder buffer is needed.
- Page size is set at run time (16 KiB = `cfg_page_shift` 9).
- In simulation, 64 pages with a read time of 100–200 cycles gather in 2,295 cycles (0.89 beats per clock). One page at a time would take ~11,600.
- The tests cover:
  - out-of-order, interleaved returns and random backpressure;
  - a scatter followed by a gather in reverse table order;
  - error reporting;
  - a hang guard.
- Deliberately breaking the address calculation fails the tests.
- **v1 / open:** FP8 inline. Running `vec_fp8` on the gather/scatter stream needs a layout for codes plus scales on the media. Proposed: one 16 KiB media page holds the FP8 codes of two FP16 KV pages, with the 512 scale bytes in a per-sequence scale page. That halves media space and writes for KV-cache. To decide together with E4M3/E5M2.
