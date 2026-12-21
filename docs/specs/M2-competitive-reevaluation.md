# M2 Competitive re-evaluation, December 2026

Status: v0.1, Dec 20, 2026. Supersedes the competition parts of M1 section 7. All competitor numbers are vendor claims as reported in the linked sources; Moonlight numbers are model outputs (P2, M1 s9, S16).

**Verdict.** Moonlight as specified (48 TB TLC, 56–114 GB/s, one x16 slot) is no longer differentiated on hardware alone:

1. **Capacity per slot is beaten.** Single 245–256 TB QLC SSDs ship in 2026.
2. **Bandwidth per lane is matched.** Four Gen6 x4 SSDs on the same 16 lanes deliver 112 GB/s.
3. **Small-block reads are led by Kioxia,** which owns the low-latency NAND.
4. **The KV-cache tier is already being sold** by WEKA, Pliops, DDN, NVIDIA CMX and Phison, all integrated with Dynamo.

Moonlight can still win, but only as an **in-node KV-cache engine**: KV-aware on-card software and hardware in front of flash, with NVIDIA integration. Raw NAND integration should be treated as a later cost play, not the entry product. Recommendation and decisions are in sections 4–5.

## 1. What changed in 2026

| Development | Fact | Effect on Moonlight |
| --- | --- | --- |
| 245–256 TB SSDs | Micron 6600 ION 245.76 TB shipping since May 2026, PCIe 5.0, under 30 W ([Micron via TechPowerUp](https://www.techpowerup.com/348783/industry-leading-245tb-micron-6600-ion-data-center-ssd-now-shipping)); Kioxia LC9 245.76 TB; SanDisk UltraQLC 256 TB in H1 2026; 512 TB models planned for 2027 | One drive holds 5x a Moonlight. "48 TB per slot" is no longer a selling point |
| Gen6 SSDs in volume | Micron 9650: Gen6 x4, 28 GB/s read, 5.5 M random-read IOPS, 1 DWPD, mass production Feb 2026 ([StorageReview](https://www.storagereview.com/news/micron-9650-nvme-ssd-enters-mass-production-as-first-pcie-gen6-enterprise-ssd)). Samsung shipped Gen6 in July; Phison X3 merchant controller: 16 channels, 28 GB/s, 6.8 M IOPS ([Tom's Hardware](https://www.tomshardware.com/tech-industry/the-current-state-of-pcie-6-0-ssds-and-controllers-marvell-phison-and-smi-prepare-controllers-as-drives-finally-come-to-market-following-years-of-delays)) | 4 drives = 112 GB/s and ~22 M IOPS on 16 lanes, the same as Moonlight stage 3, shipping now |
| Switch add-in cards | HighPoint Rocket 7608A: Gen5 x16, 8 M.2 SSDs behind a PEX89048, 56 GB/s, $1,999; HighPoint markets GPU and NVMe on the same switch for GPUDirect Storage ([StorageNewsletter](https://www.storagenewsletter.com/2026/07/29/highpoint-unveils-industrys-most-comprehensive-pcie-gen5-p2p-and-gpu-direct-storage-solution-portfolio-for-white-box-ai-and-edge-infrastructure/)) | The "card with a switch and flash" form factor is a commodity at Gen5 |
| Small-block SSDs for GPUs | Kioxia GP1 (Gen6, 10 M 512 B IOPS, XL-Flash) and GP2 (18 M 512 B IOPS, 28 GB/s, up to 50 DWPD, announced Nov 2026); GP1 samples by end of 2026; GP gen 2 targets 100 M IOPS at Gen7 in 2027 ([Kioxia](https://www.kioxia.com/en-jp/business/news/2026/20261126-2.html)) | 4 GP2 in 16 lanes ≈ 72 M 512 B IOPS, equal to Moonlight's modelled SLC mode (S16), on media Kioxia controls |
| KV-cache storage software | WEKA Augmented Memory Grid: GA Nov 2025, integrated with NVIDIA STX, claims 6.5x token throughput ([WEKA](https://www.aap.com.au/aapreleases/cision20260316ae10377)); DDN Infinia NIXL plug-in | Network KV tiers are sold today, with NVIDIA's blessing |
| KV-cache hardware | Pliops XDP LightningAI: custom ASIC card plus SSDs in an appliance, NVMe-oF to GPU nodes, Dynamo and vLLM integration ([StorageReview](https://www.storagereview.com/review/pliops-xdp-lightningai-supercharges-kv-cache-to-optimize-llm-inference-with-nvidia-dynamo)) | Closest to Moonlight's KV features, but out of node |
| NVIDIA's own tier | CMX on BlueField-4 STX; Enfabrica team acquired by NVIDIA for over $900 M ([TechRadar via Yahoo](https://tech.yahoo.com/ai/articles/enfabrica-elastic-memory-fabric-high-213600180.html)) | NVIDIA is building the pod-level memory tier itself |
| SSD vendor middleware | Phison aiDAPTIV+: SSD, firmware and middleware for KV offload, from PCs to workstations ([Blocks & Files](https://www.blocksandfiles.com/ai-ml/2026/01/07/phison-extends-aidaptiv-to-boost-ai-inference-on-pcs/4090377)) | Covers the low end with commodity hardware |

## 2. Head-to-head, per x16 lanes in one GPU server

| Option | Read GB/s | 4 KiB IOPS | 512 B IOPS | Capacity | KV features | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Moonlight stage 1 (Gen5) | 56 | 13.3 M | — | 48 TB | Gather, FP8, filter on card | Prototype design |
| Moonlight stage 3 (Gen6) | 114 | 25.3 M | 27 M (TLC), 73–89 M (SLC mode) | 48 TB | Same | Production chip, ~2028 |
| 4x Micron 9650 (Gen6 x4) | 112 | 22 M | — | up to ~100 TB (25.6 TB MAX model) | None | Shipping |
| 4x Kioxia GP2 (Gen6 x4) | 112 | — | ~72 M | not stated | None | Announced Nov 2026 (GP1 samples end 2026) |
| 8x Gen5 M.2 on HighPoint 7608A | 56 | ~ drive sum | — | up to 64 TB in M.2 | None | Shipping, $1,999 card |
| 1x 245 TB QLC (Gen5 x4) | 14 | ~1–2 M | — | 245 TB | None | Shipping |
| WEKA AMG / Pliops / CMX | Network-bound per node | — | — | Petabytes, shared | KV store, sharing across nodes | Shipping (CMX with Rubin) |

**Where Moonlight is still ahead:**
1. **One device under the GPUs' PCIe switch.** In many GPU servers the drive bays hang off CPU lanes; a full-length slot under the GPU switch gives the shortest GPUDirect Storage path. HighPoint is chasing the same placement.
2. **Compute in the data path.** No SSD or switch card does KV gather, format conversion or filtering on the card.
3. **Cost at volume, if raw NAND integration pays.** One controller and DRAM for 384 dies, instead of one per drive (the Pure Storage DirectFlash model). This is unproven and needs volume.

**Where it is behind:**
- capacity (5x less than a single QLC drive);
- time to market (2027–28 against shipping products);
- NAND access (no NDA yet, while competitors own fabs or have wafer supply);
- ecosystem (WEKA, DDN and Pliops are already in Dynamo and NVIDIA STX).

**Value of on-card features, honestly:**
- **FP8 on the card is worth little,** because serving engines such as vLLM can already keep the KV-cache in FP8 on the GPU.
- **Prefix hashing and dedup** are done in software by LMCache and KVBM.
- **What remains valuable on the card:**
  - a hardware key-value lookup the GPU can call directly, with no CPU and no file system (Pliops' value, but in-node);
  - KV-lifetime-aware data placement, which can hold write amplification near 1 and make QLC viable at 1 DWPD;
  - gathering many small KV pages into one transfer.

## 3. Strategic options

| | A. Stay the course | B. In-node KV engine on commodity flash (recommended) | C. Partner or license |
| --- | --- | --- | --- |
| Product | 48 TB raw-NAND card, own FTL and LDPC | Card with Gen6 switch, KV engine (FPGA, later chip) and 4–8 commodity Gen6 or QLC drives (cabled or on-card E1.S) | Sell the KV engine IP, plug-in and FTL to an SSD maker or HighPoint-class card maker |
| What sells | Bandwidth, capacity | Hardware key-value lookup by GPUs (SCADA-style), KV-aware placement and endurance, one device in Dynamo, choice of media (QLC for capacity, XL-Flash for IOPS) | Engineering |
| Time to first sale | 2027–28 | 2027 (prototype board already has the switch and MCIO ports) | 2027 |
| Main risk | Commodity drives match it first | Pliops moves in-node; NVIDIA builds it into CMX | Low value captured |
| NAND dependency | High (NDA, die supply) | None at first | None |
| Keeps raw-NAND option | — | Yes, as a later cost-down SKU | No |

**Why B.** It keeps the parts competitors cannot easily copy: the in-node engine, the NIXL plug-in (S15) and KV-aware FTL policy. It drops the parts where Micron, Kioxia and SanDisk win by owning NAND. The rev B board can prototype it now: the PEX89072 has x16 of MCIO for drives, and the FPGAs sit on the same switch.

## 4. Changes to the plan if B is chosen

1. **Product definition (S0):** Moonlight = in-node KV-cache engine card. Raw-NAND slices become SKU 2 (cost-down at volume).
2. **Prototype use:** put 4 Gen5 SSDs on the MCIO x16 ports; FPGAs implement the KV engine (key lookup, gather, placement) on data from those drives; NAND slices stay for the raw-NAND path and FTL work.
3. **Small-block mode (S16):** do not build our own SLC mode first. Support Kioxia GP-class drives behind the engine; keep the S16 analysis for SKU 2.
4. **Software first:** the S15 plug-in and a key-value interface (NVMe KV command set or a GPU-callable API) become the lead deliverables. They work on any flash.
5. **Positioning (M1 s10):** "the in-node KV-cache engine for NVIDIA GPU servers: one card, any flash, no network". Capacity and bandwidth claims move to "scales with the drives you choose".
6. **Value model (M1 s9) still holds:** the restore bandwidth a node needs grows with GPU compute, and an in-node device behind the GPU switch is the cheapest way to supply it. It now argues for B as much as for A.

## 5. Decisions for Mike

1. **Strategy A, B or C.** Recommendation: B, keeping raw NAND as SKU 2.
2. **First workload:** KV-cache for Dynamo/vLLM (recommended), or RAG/vector retrieval with the filter.
3. **Talk to Pliops, HighPoint and Kioxia** as possible partners, acquirers or competitors before more hardware spend.

## 6. Open checks

- Pliops roadmap for an in-node card.
- HighPoint or Broadcom Gen6 switch cards.
- NVIDIA CMX availability outside Rubin racks.
- Pricing of 245 TB QLC and Kioxia GP drives.
