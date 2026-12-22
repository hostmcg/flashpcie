# S15 NVIDIA software integration: GDS, NIXL plug-in, Dynamo and LMCache

Status: v0.1, Dec 20, 2026. Owner of: how Moonlight plugs into NVIDIA's inference storage stack. Inputs: S2 (NVMe front end), S6 (KV gather, MXFP8), M1 (positioning). NIXL details are from the public repository (ai-dynamo/nixl, main branch, Dec 20, 2026): `docs/BackendGuide.md`, `src/api/cpp/backend/backend_engine.h`, `src/api/cpp/nixl_types.h`, and the `cuda_gds`, `posix`, `nvcomp`, `gusli` and `infinia` plug-ins. **Dec 22: single-controller view confirmed for stage 2 (phase P3 now lands on the Versal board).**

**Goal.** A Dynamo or LMCache user adds Moonlight with one line of configuration and gets the card's full bandwidth into GPU memory, with no RAID layer and no Moonlight-specific application code.

**Why a plug-in is needed.** On the prototype the host sees 4 NVMe controllers. The current GPUDirect Storage path (NVMe P2PDMA, which removes the custom MOFED patches and nvidia-fs) does not support RAID0 or multipath NVMe ([GDS known limitations](https://docs.nvidia.com/gpudirect-storage/release-notes/known-limitations.html)). Dynamo's KV block manager writes its local-disk tier through NIXL, POSIX or GDS ([KVBM design](https://docs.nvidia.com/dynamo/v1.0.1/design-docs/component-design/kvbm-design.md)), and LMCache picks a NIXL backend by name (`GDS`, `GDS_MT`, `POSIX`, `HF3FS`) ([LMCache NIXL backend](https://docs.lmcache.ai/kv_cache/storage_backends/nixl.html)). A Moonlight NIXL backend therefore reaches both, as DDN's Infinia plug-in does ([DDN](https://www.ddn.com/blog/ddn-becomes-the-first-storage-vendor-natively-integrated-into-nvidia-kv-cache-management/)).

## 1. Phases

| Phase | When | What the user runs | Moonlight work |
| --- | --- | --- | --- |
| P0 Works today | Stage 0 | md RAID0 over the 4 namespaces, XFS, GDS in nvidia-fs mode (not P2PDMA mode); NIXL `GDS` backend | None. Document the recipe and cufile.json |
| P1 Moonlight backend | Stage 0–1 | NIXL backend `"MOONLIGHT"`; no RAID; GDS P2PDMA mode | Plug-in: striping over the 4 slices, cuFile batch I/O per slice |
| P2 Card features | Stage 1 | Same backend; FP8 via a second backend name with explicit hint | KV GATHER via NVMe passthrough; `"MOONLIGHT_FP8"` transform backend |
| P3 One controller | Stage 2 | Plain NIXL `GDS` also works at full speed | Single-controller NVMe view (S0 R11); plug-in keeps FP8 and gather |
| P4 GPU-initiated I/O | Stage 3 | SCADA / Storage-Next client | Small-block mode (S16) |

P0 caveat: GDS's NVMe patch on Linux 6.17 and later has a known issue with drives that support SGLs when nvidia-fs mode is on. Moonlight v0 uses PRP lists only (S0 section 4), so this does not apply until SGL support is enabled in v1. Keep SGL switchable in the feature-control registers (S11).

## 2. Plug-in design (P1)

**Interface.** A NIXL storage backend implements the South Bound API and declares the `LOCAL` capability; `NOTIF` is optional. A storage backend like GDS needs only six methods besides trivial connect/disconnect: `registerMem`, `deregisterMem`, `prepXfer`, `postXfer`, `checkXfer`, `releaseReqH` (BackendGuide). The plug-in also exports `nixl_plugin_init` / `nixl_plugin_fini` and is loaded from `NIXL_PLUGIN_DIR`. The plug-in API version must equal the core's exactly, so out-of-tree plug-ins must be rebuilt on every API bump. That is the main reason to upstream (section 5).

| Item | Choice |
| --- | --- |
| Backend name | `MOONLIGHT` (P1); `MOONLIGHT_FP8` (P2) |
| Capabilities | `LOCAL`; later `COMPLETION` (callbacks instead of polling) and `PREP_RAW_DESCS` (zero-copy request build). `MOONLIGHT_FP8` adds `TRANSFORM`, so NIXL only uses it on explicit request, like the `nvcomp` plug-in |
| Memory types | `VRAM_SEG`, `DRAM_SEG`, `FILE_SEG` (P1); `BLK_SEG` for raw-volume use (P2) |
| Parameters (`get_backend_options`) | `slices` (paths or namespaces, default auto-discovered by Moonlight PCI ID), `stripe_kib` (default 2048), `batch_limit`, `queue_depth_per_slice`, `fp8` (off) |
| Registration | One logical FILE_SEG maps to 4 backing files, one per slice, each on its own XFS (or a raw namespace in P2). Each gets its own cuFile handle; GPU buffers are registered once with `cuFileBufRegister` |
| Striping | Logical offset → slice = (offset / stripe) mod 4. Default stripe 2 MiB, so a KV block lands on one slice and consecutive blocks spread over all four. A descriptor that crosses a stripe boundary is split in `prepXfer` |
| Transfer | `prepXfer` builds one cuFile batch per slice; `postXfer` submits all four with `cuFileBatchIOSubmit`; `checkXfer` polls all four and returns done when all complete; any slice error fails the request with that slice named in the log |
| DRAM targets | Same path: cuFile accepts host memory. CXL memory is host memory, so KV can land on a CXL node (M1 J2) |
| Telemetry | Per-slice bytes, I/Os and latency through NIXL telemetry; slice temperature and wear from NVMe log pages via a side channel, not per transfer |
| Code base | Derived from the in-tree `cuda_gds` plug-in (Apache-2.0), which already owns registration and the cuFile driver lifecycle, plus a striping layer |

**Why striping in the plug-in beats RAID0.** It keeps GDS on the P2PDMA path (no nvidia-fs, no MOFED patches), puts each slice on its own queue set, and lets the plug-in place KV blocks so that a session's blocks spread across all four slices.

## 3. Card features through NIXL (P2)

| Feature | Mechanism | Open point |
| --- | --- | --- |
| KV GATHER (C2h) | One NVMe vendor command collects scattered KV pages into one contiguous buffer. Issued through Linux NVMe passthrough (io_uring command) by the plug-in when a request has many small descriptors | Passthrough into GPU memory needs a P2PDMA-mapped buffer; P2 targets host and CXL memory first |
| FP8 on the card | Data stored as MXFP8 on flash; widened to BF16 on read, narrowed on write (S6 F4). Exposed as backend `MOONLIGHT_FP8` with `TRANSFORM` | FP8 format and scale layout: S0 open decision 4 |
| Filter (C1h) | Not a NIXL transfer. Separate Python and C API for analytics and retrieval pipelines | Later |

## 4. Validation plan

1. P0 recipe on a GPU server with GDS: `gdsio` read/write sweeps, then NIXL `nixlbench` and `kvbench` (both in the NIXL repository), then Dynamo KVBM with the disk tier on Moonlight.
2. P1: same runs with backend `MOONLIGHT`; pass if it matches or beats P0 and needs no RAID.
3. End-to-end: Dynamo or LMCache with vLLM, multi-turn workload with long shared prefixes; report time to first token and throughput with and without Moonlight. Use the value model (`sim/value/kv_value.py`, M1 section 9) to pick contexts where restore should win.
4. Test platform: any PCIe Gen5 GPU server with a free full-length x16 slot under the same PCIe switch as the GPUs.

## 5. Upstreaming and certification

- Submit the plug-in to ai-dynamo/nixl as an in-tree plug-in, as `infinia`, `doca_memos`, `gusli` and others are. In-tree plug-ins are rebuilt with every release, which avoids the strict API-version break.
- Each plug-in needs a README with Overview, Dependencies, Build Instructions, API Reference and Example Usage (BackendGuide).
- Join NVIDIA Storage-Next (S16) and get listed with server makers' GDS-qualified configurations.

## 6. Effort estimate

| Item | Estimate |
| --- | --- |
| P0 recipe and benchmark scripts | 1 engineer-week |
| P1 plug-in, tests, README | 4–6 engineer-weeks |
| P2 gather and FP8 backends | 4 engineer-weeks after the FP8 decision |
| Upstream review | 2–4 weeks elapsed |

Estimates are mine, not quoted by anyone.

## 7. What was not done

Building NIXL and compiling the plug-in in this workspace was blocked by an automatic safety check, so the design is not yet compile-checked against the headers. That is the first P1 task on a development machine.
