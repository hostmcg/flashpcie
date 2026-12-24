# M3 — Moonlight beside GB300: slot audit, latency, side-by-side node, pitch (Dec 22, 2026)

Full review: "Moonlight in GB300-era servers" (https://claude.ai/artifact/EyQ33tpVCthXST185cHXfm).
Investor deck: "Moonlight investor pitch" (https://claude.ai/artifact/1HV3W835YQPe7f2UjUgAzP).

## Findings

1. **No slot.** No shipping HGX B200/B300, GB200/GB300 NVL72 or (published) Vera Rubin NVL72 system has a free FHFL slot. HGX offers only FHHL/HHHL/LP slots (filled by N-S NIC and BlueField); NVL72 trays use all 3 Gen5 x16 slots for ConnectX-8 boards and BlueField-3. FHFL homes exist only in MGX / RTX PRO PCIe-GPU servers (SYS-522GA-NRT Gen5 behind PLX; SYS-422GL-FNR2, Gigabyte XL44, MSI CG481 Gen6 on ConnectX-8 switch boards), in place of a GPU.
2. **No CXL on GB300.** Grace has no CXL (Vera has CXL 3.1). CXL memory ships today only as separate network appliances (Penguin 11 TB, Samsung CMM-D node).
3. **Tiers (GB300):** G1 HBM 288 GB/GPU, 8 TB/s; G2 Grace LPDDR5X 17 TB/rack, ~190 GB/s per GPU (384 GB/s per Grace shared by 2 GPUs); G3 4–8 E1.S per tray; G4 Moonlight node.
4. **Latency (calibrated model, `sim/latency/latency_model.py`):** 4 KiB GPU-initiated TLC 54 µs (NAND 91 %); 70 % busy 107 µs; soft-decode 189 µs; SLC 29 µs; XL-Flash-class 13 µs. 2 MiB: local Gen5 101 µs, Gen6 82 µs, remote node over RDMA 78 µs (62–108). Network adds ~10 µs. Bottleneck = NAND tR; tail = die queue + read-retry.
5. **New contention point C6:** KV fetches share the GPU's 800G port with NCCL traffic. Not modelled; measure on pilot.
6. **CMX/STX** is Vera Rubin only, no published latency/bandwidth; leaves installed GB200/GB300/HGX open.

## Side-by-side node

2U x86, 4 Moonlight cards, 2–4 ConnectX-8 each sharing a PCIe switch with a card (P2P), NVMe-oF target offload, NIXL back end as Dynamo KVBM G4, ~1.5 kW. 4 nodes per NVL72: 768 TB, ~900 GB/s, ~12 GB/s per GPU, ~6 kW. Compute fabric first (own RDMA traffic class), storage fabric fallback (~12.5 GB/s per GPU). Pilot: cards in SYS-522GA-NRT.

## Pitch decisions proposed (Mike to confirm)

- Strategy: software-first KV tier (Stage 0) + context node; FPGA card (Stage 1–2); SoC (Stage 3) only after measured gain.
- Seed ~$7M (range $6–8M, estimate), Series A ~$30M (2028), Series B or partner $60–90M (2029, chip at 7–12 nm).
- Kill line (proposed): ≥30 % better tokens per dollar than a commodity flash node on a GB300/B300 slice by Q3 2027, else license IP (strategy C).

## Dec 23 addendum: many cards per node for agent workloads

- Wiring: one card per NIC port on the same PCIe switch (Gen5 card ≈ 400G, Gen6 card ≈ 800G); one ~144-lane switch per 4 cards + 4 NICs; NUMA-pinned. 2U × 4 cards is the sweet spot; >8 cards per node gains nothing (NIC ports, failure domain).
- Pool: hash-based chunk placement computed by the GPU-side NIXL agent (no metadata server in the data path); ~256-token chunks scattered over all cards; hot prefixes replicated; no RAID (cache semantics); read-first scheduling with program/erase suspend.
- Tiering by idle time: HBM (active) → Grace (seconds, ~3,200 paused 32K Llama-70B sessions per rack) → node DRAM write buffer (minutes) → flash (minutes to days, ~146,000 sessions in 768 TB).
- Per-GPU bandwidth: 12 GB/s is the all-GPUs-at-once share; a single staggered restore gets the full 100 GB/s port (32K Llama-70B, 5.2 GB, in ~52 ms).
- **Binding limit is write endurance:** Llama-70B FP8 at 1,000 new tokens/GPU/s writes ~1.0 PB/day per rack, more than 768 TB at 1 DWPD. Required: node-DRAM lifetime filter, write-admission ("session ended") hints, lifetime-aware placement (WA≈1). MLA models (DeepSeek) are 4–5× lighter.
- Pilot must measure daily write volume alongside TTFT.
