# S2 Host PCIe + NVMe front end (prototype)

Status: DRAFT v0.1, Dec 11, 2026. Prototype topology from P0.3: host, then a Gen5 x16 switch on the card, then 4x Agilex 5 E-Series, each a separate NVMe controller.

## 1. Topology

```
Host root port ── PCIe 5.0 x16 ──► On-card switch (upstream Gen5 x16)
                                     ├─ Gen4 x4 ─► FPGA0  NVMe ctrl, 12 NAND ch
                                     ├─ Gen4 x4 ─► FPGA1  NVMe ctrl, 12 NAND ch
                                     ├─ Gen4 x4 ─► FPGA2  NVMe ctrl, 12 NAND ch
                                     └─ Gen4 x4 ─► FPGA3  NVMe ctrl, 12 NAND ch
```

- Switch candidates (SC1): Broadcom PEX89000 Gen5 family or Microchip Switchtec Gen5 PFX family. Requirements: x16 upstream; at least 4 downstream ports, x4, that negotiate down to Gen4; on-chip refclk distribution; SMBus management.
- Spare lanes (16 of 48 on PEX89048): reserved for x8 per FPGA in the paid-tool upgrade, or for a second x16 upstream partition to an unpopulated MCIO cable footprint (R-HOST-2).

## 2. Bandwidth budget per FPGA

| Item | Value |
| --- | --- |
| Gen4 x4 raw | 7.88 GB/s per direction |
| Practical, MPS 256-512 B | ~7.0-7.4 GB/s |
| Card total, 4 FPGAs | ~28-30 GB/s read |
| Write target share | 16 GB/s / 4 = 4 GB/s per FPGA (fits) |
| Internal datapath | 256-bit AXI4-Stream @ 400 MHz = 12.8 GB/s (1.7x headroom) |

## 2a. Random-read IOPS (decided: maximum, link-bound)

| Level | 4 KiB random read |
| --- | --- |
| Host link, Gen4 x4 per FPGA | ~1.8M IOPS per FPGA, ~7M per card |
| NAND capability per FPGA (96 dies, independent-plane reads, ~90K IOPS per die) | ~8-9M IOPS, so NAND is not the limit |
| Production Gen6 x16 | ~28M link-bound; target ≥25M |

Design rules that follow:
- The read path stays fully in hardware (S4).
- SQ fetch, PRP walk and CQ post are sized for 2M commands/s per FPGA.
- 4 KiB reads from a 16 KiB mapping unit need no read-modify-write; only writes pay that.
- NAND must support independent plane reads (SC5 selection rule).

## 3. PCIe endpoint

- Agilex 5 PCIe 4.0 x4 hard IP, endpoint mode.
- DMA: Altera AXI Multichannel DMA for PCI Express. Its license is auto-fetched at no cost by Quartus Pro, so no paid IP is needed.
- BAR0: 16 KiB, standard NVMe register map, doorbell stride 4 B (CAP.DSTRD = 0).
- MSI-X: 64 vectors.
- Class code 01-08-02 (NVMe).

## 4. NVMe feature set

| Area | v0 (first bring-up) | v1 |
| --- | --- | --- |
| Spec base | NVMe 2.0 base + NVM command set | |
| Queues | Admin + up to 64 IO SQ/CQ pairs, depth up to 1024 | |
| Data pointers | PRP (4 KiB pages, CC.MPS = 0) | SGL |
| LBA format | 4096 B | + metadata / PI |
| MDTS | 128 KiB | 512 KiB |
| Namespaces | 1 per controller | |
| Admin commands | Identify, Create/Delete IO SQ/CQ, Get/Set Features, Get Log Page (SMART, error), Abort, Async Event (stub) | Format NVM, FW download/commit |
| IO commands | Read, Write, Flush | Dataset Management (TRIM), Write Zeroes |
| Interrupts | MSI-X, per-CQ vector | Interrupt coalescing |

## 5. RTL blocks (all vendor-neutral except the IP wrapper)

| Block | Function |
| --- | --- |
| `pcie_wrap_agx5` | Only vendor-specific piece. Wraps PCIe hard IP + MCDMA into neutral AXI. Swap for Agilex 7 / Versal later. |
| `nvme_regs` | Controller registers, CC/CSTS state machine, doorbells |
| `sq_fetch` | Round-robin arbitration across SQs; fetches 64 B SQEs in bursts of up to 8 |
| `prp_walker` | Resolves PRP1/PRP2/PRP lists into DMA descriptors |
| `cmd_dispatch` | Admin commands to firmware mailbox; IO commands to scheduler (I3) |
| `cq_post` | 16 B CQEs, phase tag, MSI-X trigger |
| `dma_mux` | Shares MCDMA between PRP fetch, data and CQ writes; reads prioritized |

## 6. Host view and software

- On the prototype the host sees 4 NVMe controllers (4 block devices). Aggregate them with Linux md RAID0 or application-level striping, which fits KV-cache offload.
- Single-controller presentation is an SoC requirement (S1 risk 3).
- Stock Linux `nvme` driver; no custom driver for v0.
- Test with fio, nvme-cli, and `gdsio` for the GPUDirect Storage path.

## 7. Clocking and reset

- Common refclk from the slot, fanned out by the switch. No SRIS.
- **Risk, to verify on the datasheet:** FPGA configuration time vs PCIe enumeration. If an FPGA isn't configured when the switch's downstream port trains, the host misses it. Mitigations, in order:
  1. Fast configuration from QSPI so the FPGA is up before PERST# deassert plus training.
  2. Configuration via Protocol (CvP), if supported on Agilex 5.
  3. Downstream-port hot-plug in the switch, with the host rescanning.

## 8. Verification

- cocotb + Verilator on the AWS VM.
- A Python NVMe host model drives BAR writes and checks CQEs.
- PRP corner cases: page-crossing, list chaining, MDTS boundaries.
- On the dev kit: Linux nvme driver enumeration, then fio.

## 9. Open items

1. Switch part selection (SC1).
2. Agilex 5 configuration time / CvP (risk in section 7).
3. Whether each Agilex 5 can expose two x4 endpoints, giving ~60 GB/s on the card (P0.3).

## Vendor command: FILTER (0xC1), implemented Dec 13, 2026

This command runs the near-flash filter (S6 F1) over an LBA range on the I/O queue. It's in `rtl/host_nvme/nvme_ctrl.sv` and needs the block path (`USE_BLK=1`). Without it, the controller returns Invalid Opcode.

| Field | Meaning |
| --- | --- |
| CDW10-11 | SLBA |
| CDW12[15:0] | NLB, 0-based, at most 31 (same limit as a Read) |
| CDW13 | `[2:0]` op (1 EQ, 2 NE, 3 LT, 4 LE, 5 GT, 6 GE, 7 RANGE), `[3]` fp32, `[4]` 1 = BITMAP, 0 = SELECT |
| CDW14 / CDW15 | operand or range low / range high |
| PRP1 | 4 KiB result buffer, page-aligned |
| CQE DW0 | records matched |
| CQE DW1 | result dwords produced; above 1024 means the buffer was too small and the rest was dropped |

The blocks are read through the normal per-die path, so up to 8 reads are in flight. A 32-to-256-bit gearbox feeds `vec_filter`, and the results are written to the host one dword at a time.

Tested end to end in `sim/cocotb/test_slice_top.py::nvme_filter_end_to_end`. It writes 16 KiB of int32 records through NVMe, then runs FILTER in SELECT and BITMAP modes and checks the results against Python, including the CQE fields and an invalid-field case.

v1 will add:
- more predicates (a PRP-addressed predicate block);
- a result PRP list larger than 4 KiB.

## Vendor command: KV GATHER (0xC2), implemented Dec 14, 2026

This command is a Read whose blocks come from a block table, as in paged attention. The scattered pages of a KV cache come back as one contiguous host buffer.

| Field | Meaning |
| --- | --- |
| CDW10-11 | host address of the block table: one 32-bit LBA per entry, dword-aligned |
| CDW12[15:0] | NLB of the whole transfer (0-based, at most 31, as for a Read) |
| CDW13[1:0] | log2 of blocks per entry. A 16 KiB KV page of 4 KiB LBAs is one entry with value 2 |
| PRP1 / PRP2 / PRP list | the contiguous destination, as for a Read |

The controller DMAs the table in first and range-checks every entry's run (out of range returns LBA Out of Range). A length that isn't a whole number of entries returns Invalid Field. Then it reads through the normal per-die path, with up to 8 blocks in flight, and the data lands in table order.

Tested end to end in `test_slice_top.py::nvme_kv_gather_end_to_end`. Four 16 KiB KV pages are written to scattered LBA runs, then gathered in a shuffled table order into one 64 KiB buffer. The test also covers both error cases.

The standalone `vec_kvgather` (S6 F3) adds what this path doesn't do yet:
- data written to host addresses out of order;
- scatter, the write direction;
- FP8 inline.

It's the base for the v1 command.

## Vendor command: KV SCATTER (0xC3), implemented Dec 14, 2026

KV SCATTER is KV GATHER in the write direction. It uses the same fields and the same checks. The host data comes from PRP1, PRP2 or a PRP list, and each block is written to its table entry's run.

Tested in `test_slice_top.py::nvme_kv_scatter_then_gather`:
1. Scatter a 64 KiB buffer to 4 scattered 16 KiB runs.
2. Read each run with plain Reads.
3. Gather with the same table and compare byte for byte.
