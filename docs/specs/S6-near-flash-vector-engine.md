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
