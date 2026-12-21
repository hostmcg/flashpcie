# M1 Moonlight and CXL memory expanders: market, positioning and joint use

Status: v0.2, Dec 20, 2026 (section 9: restore-vs-recompute value model; section 10: value proposition by audience). v0.1 Dec 20. Owner of: market positioning against CXL memory expanders, joint-use modes, and the CXL/HMB roadmap items in S0 section 12. Prices and market sizes are as of the sources' dates; all Moonlight numbers are model outputs (P2), not measurements.

**Bottom line.** CXL memory expanders ("DDR accelerators") put 0.25–4 TB of DRAM behind an x16 slot at about 170–250 ns. Moonlight puts 48 TB of flash behind the same slot at tens of microseconds. That is 12–190 times the capacity per slot, at roughly 1/25–1/90 of the media cost per GB. Moonlight should be sold as the capacity tier behind CXL memory, not as a replacement for it. Together they take one inference server from a few TB of byte-addressable memory to about 100 TB of KV-cache and model capacity inside the node.

## 1. What a "DDR accelerator" is today

The products are CXL Type 3 memory expanders: a CXL controller plus DRAM on an add-in card or an E3.S module. The CPU sees the memory as a CPU-less NUMA node; applications use it with ordinary loads and stores.

| Product | Form | Link | Capacity | Bandwidth | Notes |
| --- | --- | --- | --- | --- | --- |
| [Samsung CMM-D 2.0](https://www.trendforce.com/news/2025/10/17/news-samsung-unveils-cxl-roadmap-cmm-d-2-0-samples-ready-3-1-targeted-for-year-end/) | E3.S module | CXL 2.0, PCIe Gen5 | 128/256 GB | up to 36 GB/s | CMM-D 3.0 on CXL 3.2 reportedly in mass production by end of 2026 ([TrendForce](https://www.trendforce.com/news/2026/07/21/news-samsung-reportedly-targets-2026-cxl-3-2-mass-production-sk-hynix-advances-new-ai-memory-architecture/)) |
| SK hynix CMM-DDR5 | E3.S module | CXL 2.0; gen 2 on CXL 3.2 | 96 GB; 256 GB (gen 2) | — | Gen-2 samples shown at HPED 2026 |
| Micron CZ120 | E3.S module | CXL 2.0 | 128/256 GB | — | CXL 3.1/3.2 parts in development |
| [Astera Labs Aurora A1000 (Leo)](https://www.asteralabs.com/wp-content/uploads/2025/05/PB_Leo_CXL_Smart_Memory_Controllers.pdf) | CEM x16 add-in card, 4 RDIMM slots | CXL 1.1/2.0 x16 | up to 2 TB | DDR5-5600, 2 channels | Leo 2 adds CXL 3.2/PCIe 6 and DDR4 reuse ([STH](https://www.servethehome.com/astera-labs-releases-leo-2-cxl-memory-controllers-and-leo-x-controller-for-rackscale-fabric-attached-memory/?type=Enterprise)) |
| Marvell Structera A 2504 | Controller for cards | CXL 2.0, PCIe 5.0 x16 | up to 4 TB (8 DIMMs) | 200 GB/s DRAM, 4x DDR5-6400 | 16 Arm Neoverse V2 cores: the "near-memory accelerator". Structera X adds inline LZ4 |
| [Samsung CMM-H](https://semiconductor.samsung.com/news-events/tech-blog/samsung-cxl-solutions-cmm-h/) | Add-in card | CXL Type 3 | DRAM cache + NAND | — | Hybrid. Cache-miss latency up to 200x higher (HPE/SYSTOR study). Research/sample status |

- **Market:** about USD 0.51 B in 2026, growing to 4.28 B by 2031 (52.9 % CAGR). Add-in cards held 63 % of 2025 shipments, DRAM-based modules 92 % of demand, and inference and model serving 43 % of the AI-workload segment (Mordor Intelligence). Fortune puts the wider CXL memory-expansion market at USD 1.35 B in 2026.
- **Main restraint:** latency. Local DDR5 is about 111–114 ns; ASIC CXL expanders measure about 239 ns on the same socket ([SupMario, arXiv 2409.14317](https://arxiv.org/pdf/2409.14317)); surveys use 170–250 ns ([arXiv 2412.20249](https://arxiv.org/pdf/2412.20249)).
- **Cost is now the other restraint.** DDR5 server memory is 9–13x its Nov 2022 street price (then about $4/GB), while a 30 TB TLC SSD is 6–7x (then $0.10–0.13/GB) ([Next Platform, Oct 2026](https://www.nextplatform.com/store/2026/10/08/memory-is-the-lynchpin-of-the-it-industry-and-doubly-so-for-ai/5301841)). Derived: DRAM about $36–52/GB against TLC flash about $0.60–0.90/GB, 40–90x per GB. Citi's projection of $1,586 for a 64 GB RDIMM in Q4 2026 (about $25/GB) gives the low end, about 25x.
- **The memory makers already plan a flash tier behind CXL DRAM.** SK hynix's inference tiering puts CXL hybrid memory between DDR and SSD and reports 35.7 % more throughput ([ITME, arXiv 2606.12556](https://arxiv.org/html/2606.12556v1)). Samsung's CMM-H does the same inside one device.

## 2. Moonlight against a CXL DRAM card, per x16 slot

| | CXL DRAM card | Moonlight (stage 1 / stage 3) |
| --- | --- | --- |
| Capacity | 0.25–4 TB | 48 TB (80+ TB with denser NAND, S14) |
| Media cost for a full slot (derived, Q4 2026) | 2 TB x $25–52/GB = $50k–104k | 48 TB x $0.30–0.90/GB = $14k–43k |
| Bandwidth | 36–64 GB/s (Gen5 link); 200 GB/s DRAM side on Structera | 56 GB/s (Gen5) / 114 GB/s (Gen6), model |
| Access | Load/store, 64-byte lines | NVMe blocks, 4 KiB and up; GPUDirect Storage |
| Latency | ~170–250 ns | tens of µs (NAND read; datasheet pending) |
| Random 4 KiB | n/a (byte addressable) | 13.3 M / 25.3 M IOPS, model |
| Persistence | Volatile | Persistent, with power-loss protection |
| Compute on card | Arm cores (Structera A only) | Filter, KV gather/scatter, MXFP8 convert (S6) |

What Moonlight does not do: pointer chasing, fine-grained random writes, or anything that needs sub-microsecond latency. Those stay in DRAM and CXL DRAM.

What Moonlight does better: capacity per slot, cost per GB, persistence, and bandwidth per dollar for large transfers. It also cuts bytes before they cross the link (filter, FP8 on KV), which CXL DRAM cannot.

## 3. Evidence that inference needs a tier behind DRAM

- On agentic workloads averaging about 50 K input tokens, CPU-memory KV offload alone gave 3.3x throughput on H100; adding an NVMe or CephFS tier took it to 5.8x when the working set no longer fit in CPU memory ([Red Hat, Nov 2026](https://developers.redhat.com/index%2ephp/articles/2026/11/02/benchmarking-tiered-kv-cache-offloading-h100-gpus-openshift-ai-3-5)).
- Restoring KV from a single SSD can be slower than recomputing it, because of the I/O bottleneck ([Tutti, arXiv 2605.03375](https://arxiv.org/pdf/2605.03375)). This is the case for Moonlight: 56–114 GB/s per slot instead of one SSD's ~14 GB/s.
- NVIDIA Dynamo's KV block manager already has the tiers: GPU (G1), pinned host memory (G2), local NVMe with optional GDS (G3), and remote storage (G4) ([KVBM design](https://docs.nvidia.com/dynamo/knowledge-base/modular-components/kvbm/kvbm-design.md)). CXL memory enlarges G2; Moonlight fills G3.
- NVIDIA CMX adds a pod-level flash context tier on BlueField-4 over Ethernet ([NVIDIA CMX](https://www.nvidia.com/en-us/data-center/ai-storage/cmx/)). Moonlight is the in-node equivalent: no network hop, and it works in servers without CMX.
- Samsung's CMM-D white paper shows KV offload into a CXL-switch memory pool with vLLM and LMCache ([Samsung, June 2026](https://download.semiconductor.samsung.com/resources/white-paper/Optimizing_KV_Cache_Offloading_to_CMM-D_in_a_CXL_Switch-based_Memory_Pool.pdf)). Its pool is the hot tier Moonlight sits behind.

## 4. Five ways Moonlight works with CXL memory

| # | Mode | What it needs | When |
| --- | --- | --- | --- |
| J1 | **Tier behind CXL DRAM.** Dynamo/LMCache place hot KV in GPU, warm in DRAM + CXL, cold in Moonlight | Nothing new: stock NVMe, GDS | Stage 0 |
| J2 | **Moonlight DMA straight into CXL memory.** CXL memory is ordinary host memory, so NVMe reads and the KV GATHER command (C2h) can target buffers pinned on the CXL NUMA node | Host buffers allocated on the CXL node (libnuma); demo and benchmark | Stage 1 |
| J3 | **FP8 on the way down.** KV evicted from CXL DRAM is stored as MXFP8 and widened on the way back (S6 F4) | FP8 format decision (S0 open decision 4) | Stage 1 |
| J4 | **L2P table in CXL memory (Host Memory Buffer).** The firmware keeps its mapping table in host memory, placed on the CXL node | NVMe HMB support in RTL and firmware; host driver placement; see section 5 | Stage 2 |
| J5 | **Filter feeds the accelerator.** Moonlight scans flash with its filter and writes only matching records into a Structera A's DRAM for its Arm cores | Filter (S6 F1, built); partner integration | Partner demo |

**Capacity example (one 2-socket inference server).**

| Tier | Media | Capacity | Latency | Cumulative |
| --- | --- | --- | --- | --- |
| Local DDR5 | 16 x 128 GB RDIMM | 2 TB | ~110 ns | 2 TB |
| CXL expanders | 2 x Aurora A1000, 2 TB each | 4 TB | ~250 ns | 6 TB |
| Moonlight | 2 cards, 48 TB each | 96 TB | tens of µs | 102 TB |

That is 17x the node's byte-addressable memory, using two more slots. With 80 TB-class Moonlight the total is about 166 TB (28x).

## 5. Host Memory Buffer in CXL memory (J4)

- **Why:** S5 had to drop the 4 KiB mapping unit when DDR5 went to x32 (8 GiB per FPGA). The 4 KiB table needs about 11.2 GiB per FPGA at 48 TB and about 18.7 GiB at 80 TB, or 45–75 GiB per card. A CXL card holds that many times over. Denser NAND (S14) pushes even the 16 KiB table close to the 8 GiB limit.
- **Precedent:** DapuStor's LMB work uses a CXL expander as SSD device memory for exactly this reason. Enterprise SSDs budget DRAM at 0.1 % of capacity, and on-board DRAM tops out around 32 GB ([LMB, arXiv 2406.02039](https://arxiv.org/pdf/2406.02039)).
- **Cost:** each mapping-cache miss becomes a PCIe read through the host to CXL memory. Estimate: 1–2 µs, against a 40–60 µs TLC read (placeholder until the NAND datasheet arrives). Lookup traffic at 25 M IOPS x 64 B is about 1.6 GB/s, small against the link.
- **Design rule:** the on-card DDR5 keeps a mapping cache and the 16 KiB mode as the default. HMB is an option for 4 KiB workloads and for capacity growth. If the host takes the HMB back (driver unload, power loss), the firmware falls back to 16 KiB mode or the on-card cache; the table is always rebuildable from flash.
- **Host work:** Linux's `nvme` driver limits HMB size (module parameter `max_host_mem_size_mb`) and allocates it from the device's local node. Placing it on the CXL node needs a driver patch or a vendor tool. To prototype on an Agilex dev kit before the board exists.

## 6. Moonlight-M: a CXL memory mode in the production SoC

- **Idea:** expose part of the flash as CXL.mem behind a DRAM cache, like Samsung CMM-H, but with 48 TB and the vector engine.
- **Blockers:** Agilex 5 has no CXL hard IP, so stages 0–1 cannot do it. CXL support on the stage-2 Versal Premium Gen 2 board must be checked. The production SoC would need a CXL controller and a much larger DRAM cache, because a cache miss costs tens of µs.
- **Decision for Mike:** include a CXL.mem mode in the SoC requirements, or keep Moonlight NVMe-only and partner with CXL vendors. Recommendation: keep it NVMe-only for the first SoC, but reserve the PCIe 6 controller option for CXL.

## 7. Competition and risks

Superseded in part by M2 (Dec 20): single 245–256 TB SSDs, Gen6 SSDs at 28 GB/s, Kioxia GP and WEKA/Pliops KV tiers change the comparison.


| Threat | What it is | Effect on Moonlight | Response |
| --- | --- | --- | --- |
| HBF (SanDisk, SK hynix) | Stacked NAND next to the accelerator over UCIe; up to 512 GB per stack, 0.4–3.0 TB/s ([OCP spec v0.7](https://www.opencompute.org/documents/ocp-hbf-architecture-specification-v0-7-0-final-pdf/)); devices sample 2027 | Takes the model-weight tier inside new accelerators | Moonlight serves installed GPUs and capacity beyond 512 GB per stack; consider HBF in the SoC (S14) |
| NVIDIA CMX | Pod-level flash KV tier on BlueField-4 | Competes for KV capacity in Rubin racks | In-node, lower latency, no network; works on non-Rubin servers |
| CMM-H-class hybrid CXL | DRAM cache over NAND, byte addressable | Same capacity story with load/store access | Moonlight-M (section 6) or partnership |
| DRAM price fall | DRAM forecast to fall ~53 % in 2028 (Notebookcheck, from analyst data) | Narrows the cost gap | Still 10x+ per GB; capacity per slot is unchanged |

## 8. Actions

1. Positioning line for the brief and datasheet: "The capacity tier behind your CXL memory: 48 TB per slot, 56–114 GB/s, persistent."
2. Approach Astera Labs, Marvell, Samsung and SK hynix as partners for J1/J2/J5 demos.
3. Firmware plan: J2 demo (stage 1), HMB support J4 (stage 2).
4. Add a CXL node to the lab test plan: one CXL AIC in the bring-up server.
5. Decide on Moonlight-M for the SoC (section 6).

## 9. Value model: when restoring KV beats recomputing it

Model: `sim/value/kv_value.py` (results `sim/value/results/kv_value.json`). For each model, GPU generation and context length it computes the restore bandwidth per 8-GPU node at which restoring a session's KV-cache takes as long as recomputing it (prefill). Above that, restore wins. Inputs: FP8 KV-cache; prefill MFU 0.35–0.60 (0.50 typical); dense FP8 peak per GPU of 1.98 PF (H100), 4.5 PF (B200) and 17.5 PF (Rubin, NVIDIA preliminary).

**Break-even restore bandwidth per node, GB/s (typical MFU):**

| Model, context | H100 | B200 | Rubin |
| --- | --- | --- | --- |
| Llama-3.1-8B, 32K | 21 | 48 | 187 |
| Llama-3.1-70B, 4K | 9 | 20 | 78 |
| Llama-3.1-70B, 32K | 7 | 16 | 62 |
| Llama-3.1-70B, 128K | 4 | 9 | 37 |
| DeepSeek-V3 (MLA), 32K | 2 | 4 | 16 |

**Findings:**

1. **Needed bandwidth grows with GPU compute.** Each GPU generation recomputes faster, so the tier must restore faster to stay ahead. One Gen5 SSD (about 14 GB/s) is below break-even for Llama-70B at 32K already on B200 and about 4x short on Rubin. This matches the finding that SSD restore can lose to recompute ([Tutti](https://arxiv.org/pdf/2605.03375)).
2. **Moonlight stays ahead through Rubin for large dense models.** Gen6 Moonlight (114 GB/s) covers every Llama-70B case and DeepSeek-V3. Small models on Rubin need 2 cards (228 GB/s) or more.
3. **Short contexts and small models need the most bandwidth;** long contexts need less, because attention makes recompute grow faster than the KV bytes.
4. **Compressed-KV models (MLA) need little bandwidth but benefit most from capacity:** one Moonlight holds about 41,700 DeepSeek-V3 sessions of 32K tokens against about 1,700 in 2 TB of host DRAM. For Llama-70B at 32K it is about 8,900 against 370.

**Prefill capacity one tier stands in for** (Llama-70B, 32K, every restore a cache hit): how many nodes' worth of prefill compute the tier replaces by restoring instead.

| Tier | GB/s | H100 node | B200 node | Rubin node |
| --- | --- | --- | --- | --- |
| 1 Gen5 SSD | 14 | 2.0 | 0.9 | 0.2 |
| 2 CXL DRAM cards | 72 | 10.2 | 4.5 | 1.2 |
| Moonlight stage 1 (Gen5) | 56 | 8.0 | 3.5 | 0.9 |
| Moonlight stage 3 (Gen6) | 114 | 16.2 | 7.1 | 1.8 |
| 2 x Moonlight stage 3 | 228 | 32.4 | 14.2 | 3.7 |

This is an upper bound: real value scales with the cache-hit rate of the workload. It is the number to measure first on hardware (S15 section 4).

## 10. Value proposition by audience

**Line:** "Moonlight turns one PCIe slot into 48 TB of GPU-ready context memory. Plug it into the GPU server you have, point Dynamo at it, and serve more users per GPU."

| Audience | What they get | Proof to show |
| --- | --- | --- |
| Inference operators | More concurrent long-context sessions per GPU; KV reused instead of recomputed; no storage network | Section 9; measured Dynamo throughput with and without Moonlight |
| Server makers | A differentiated HGX/MGX SKU with in-server context memory | Qualified configuration, stock driver, GDS |
| NVIDIA | More output per installed GPU; a G3 tier and Storage-Next device for servers without CMX | NIXL plug-in (S15), small-block mode (S16) |
| NAND vendors | 48–64 TB of their NAND per card; design partner for 2 Tb dies and SLC modes | S14 |
| CXL memory vendors | A capacity tier behind their DRAM | Sections 4–5 |

Sell throughput and cost per token, not latency: on latency, DRAM and CXL win.

## Sources

All linked inline. Market sizes: Mordor Intelligence, CXL memory module market (2026); Fortune Business Insights, CXL memory expansion market (2026). Price forecast: Notebookcheck, "DRAM crisis: analysts expect drastic price drop in 2028". CMM-H miss latency: HPE/SYSTOR CMM-H characterization study.
