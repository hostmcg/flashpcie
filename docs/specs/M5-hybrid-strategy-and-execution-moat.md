# M5 Hybrid strategy (A + B) and the execution moat against Pliops and NVIDIA

Status: PROPOSAL v0.1, Dec 26, 2026. Not approved by Mike. Builds on M2, M3, M4, S18, S19. Moonlight figures are targets or arithmetic; nothing measured.

## 1. The combined product

One KV engine with two media back ends, sold as a node, run by open software inside NVIDIA's stack.

| Layer | What it is | Who it competes with |
| --- | --- | --- |
| Software | Open NIXL back end for Dynamo KVBM / KV Cache Runner and LMCache: write admission from agent hints, lifetime tags, 8-card striping, telemetry | Pliops FusIOnX (proprietary), WEKA, DDN; complements Dynamo |
| KV engine (FPGA, later chip) | GPU-callable key lookup, gather, lifetime-sorted placement, read-first scheduling, encryption | Pliops XDP-PRO ASIC; BlueField-4 / DOCA Memos |
| Media back end 1 (option B) | 4–8 commodity Gen5/Gen6 or QLC drives on the card's MCIO ports or in the node | Commodity nodes |
| Media back end 2 (option A) | Raw NAND managed by our FTL with short-retention, high-endurance programming | Nobody in the KV tier controls NAND today |
| Package | 2U context node beside GB200/GB300/HGX racks; card in MGX servers | CMX (Rubin only), Pliops appliance |

The rev B board already carries both back ends: the PEX89072 has x16 of MCIO for drives, and the four FPGAs drive 48 NAND channels. No board change is needed to prototype the hybrid.

## 2. Where Pliops and NVIDIA are strong, and where they are not

| | Pliops XDP LightningAI + FusIOnX | NVIDIA (Dynamo + CMX / BlueField-4) | Moonlight hybrid |
| --- | --- | --- | --- |
| Shipping | Yes; card in a 2U Dell server with 24 SSD slots, NVMe-oF to GPU nodes, Dynamo and vLLM integration | Dynamo KVBM on all platforms; CMX only with Vera Rubin | No (2027 software, 2027–28 hardware) |
| Software | Proprietary | Owns orchestration: KVBM, KV Cache Runner, agent-hint eviction (Dynamo 1.0), NVFP4 KV | Open back end that plugs into theirs |
| Media control | Commodity SSDs | Commodity SSDs via storage partners | Commodity drives, plus raw NAND under our FTL |
| Endurance lever | Drive firmware decides | Drive firmware decides | Lifetime-sorted placement and short-retention programming |
| Installed GB200/GB300/HGX base | Yes | KVBM yes; CMX no | Yes (node beside the rack) |
| GPU vendor neutral | Yes | No | Yes |
| Weakness | Team cut (Astera hired about half, Feb 2026); appliance-centric | Rubin-first; sells its own hardware; no NAND control | Unproven; no NAND partner yet |

**Do not fight NVIDIA on orchestration.** Dynamo already decides where blocks go and accepts agent hints. Be the best back end it can call.

## 3. The moat, ranked by how hard it is to copy

1. **Endurance economics through NAND control (strongest, structural).** S19 shows flash wear, not bandwidth, limits a KV tier: about 1 PB/day of new KV per GPU rack against 768 TB at 1 DWPD. KV blocks live minutes to days, not the 5 years of retention an SSD is built for. Trading retention for endurance, with lifetime-sorted blocks and write amplification near 1, could raise usable endurance to a 3–5 DWPD target on TLC. That would cut the cards needed per GPU rack (S19: about 38 at full writes) by roughly the same factor. Pliops and CMX ride drives whose firmware they do not control. Requires: one NAND partner sharing retention-mode data under NDA.
2. **First in the installed NVIDIA base.** GB200/GB300/HGX racks will run for years and CMX does not cover them. An OEM-qualified node in 2027–28 locks in accounts before any backport.
3. **Deployment data that compounds.** Telemetry from every pilot (session lifetimes, reuse, idle gaps) trains admission and placement. Each deployment makes the next one cheaper to run. Starts only with the first pilot.
4. **Open software as distribution.** An open NIXL back end can become the default flash KV layer, as LMCache did for caching. Open software, paid endurance media and nodes. Pliops' stack is closed.
5. **Neutrality.** Works with AMD and other GPUs; helpful in sales, not a barrier.

Not a moat (M4): bandwidth, capacity, in-node placement alone, layer-aware KV (published as Gandalf), FP8 on the card, NIXL integration by itself.

## 4. Execution plan and gates

| Phase | When | Build | Gate to continue |
| --- | --- | --- | --- |
| 0 | Q1–Q2 2027 | Open back end on commodity drives in a standard server: write admission, lifetime tags, telemetry. Publish a benchmark on a GB300 or B300 slice. Open the NAND-partner talk | At least 30 % better tokens per dollar than a plain NVMe node (M3 kill line); a partner willing to share retention data |
| 1 | H2 2027 | Rev B board in hybrid mode: KV engine on the FPGAs, drives on MCIO, raw NAND slices with short-retention settings on real agent traces | Measured endurance at least 3x a commodity drive per flash dollar |
| 2 | 2028 | Context node SKU with one OEM; Gen6; GPU-issued reads; AES-XTS | Paid pilots and repeat orders |
| 3 | 2029 | Chip with both back ends (NAND channels and drive ports), 100 W or less | Funded by Series B or the NAND partner |

## 5. What to stop or hold

- Marketing "in-node" as unique (Pliops can run in-node).
- FP8 conversion on the card (GPUs do FP8 and now NVFP4).
- Card-to-card fabric (S18) until a workload needs it.
- CXL for GB300 (Grace has none).

## 6. Risks to this moat

- **No NAND partner shares retention data:** the endurance moat does not exist. Fall back to option C (license the engine and software).
- **Kioxia GP2 already offers up to 50 DWPD on XL-Flash.** The moat holds only if our cost per written petabyte beats GP2's. GP2 pricing is unknown (M2 open check). Get it before Phase 1.
- **NVIDIA adds wear-aware tiering to Dynamo.** Software alone cannot change how the NAND is programmed, but it narrows the gap on commodity drives.
- **A larger company buys Pliops and funds it again.**

## 7. Decisions for Mike

1. Approve the hybrid (A + B) in place of A or B alone.
2. Approve opening a NAND-partner talk on a short-retention, high-endurance TLC mode.
3. Approve open-sourcing the NIXL back end (software open, media and nodes paid).

## Sources

- [Pliops on Blocks & Files](https://blocksandfiles.com/2025/05/14/pliops-bypasses-hbm-limits-for-gpu-servers/), [StorageReview](https://www.storagereview.com/review/pliops-xdp-lightningai-supercharges-kv-cache-to-optimize-llm-inference-with-nvidia-dynamo)
- [NVIDIA CMX](https://www.nvidia.com/en-us/data-center/ai-storage/cmx/), [Dynamo 1.0](https://developer.nvidia.com/blog/nvidia-dynamo-1-production-ready/), [NVIDIA co-design blog](https://developer.nvidia.com/blog/five-ways-nvidia-co-design-maximizes-the-value-of-every-byte-in-the-ai-factory/)
- M2, M3, M4, S19 in this project
