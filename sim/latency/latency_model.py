"""End-to-end latency budget: GPU asks for KV data -> NAND -> data in GPU HBM (Dec 22, 2026).

Paths modelled:
  L1  local Moonlight in a GPU server slot, CPU-mediated GPUDirect Storage (cuFile), one KV block
  L2  local Moonlight, GPU-initiated I/O (SCADA/BaM style), 4 KiB read
  L3  Moonlight node beside a GB300 rack, RDMA over the scale-out network (NIXL/NVMe-oF), one KV block
  L4  same as L3, session restore (GBs), bandwidth bound
Reference tiers (HBM, Grace LPDDR5X over NVLink-C2C, host DRAM, CXL DRAM, a commodity SSD) are listed for
comparison. Every component has low / typ / high values and a source tag; see COMPONENTS.
Queueing at the NAND is modelled as M/D/1 per die-plane: wait = rho / (2 (1 - rho)) x service time.

    python3 sim/latency/latency_model.py            -> markdown tables + results/latency.json
"""
import json
import os

US = 1e-6
KIB, MIB, GB = 1024, 1024 * 1024, 1e9

# component -> (low, typ, high) seconds, source tag (S17 latency appendix lists the sources)
C = {
    "cufile_submit":     ((5, 10, 20), "GDS cuFile submit; GDS adds ~13 us over the CPU path at 4K QD1 (NVIDIA forum data)"),
    "gpu_doorbell":      ((0.5, 1.0, 2.0), "GPU thread writes SQE + doorbell over PCIe (SCADA/BaM)"),
    "pcie_hop":          ((0.09, 0.115, 0.15), "one PCIe switch hop: PEX90000 90 ns (Gen6), PEX89000 <115 ns (Gen5), product briefs"),
    "pcie_link":         ((0.25, 0.27, 0.47), "half of a measured 520-947 ns PCIe read round trip (Neugebauer, SIGCOMM 2018)"),
    "nvme_fetch":        ((0.8, 1.5, 3.0), "controller fetches SQE across PCIe, parses"),
    "ftl_lookup":        ((0.1, 0.3, 1.0), "L2P lookup in on-card DDR5 (cache hit to miss)"),
    "t_r_tlc":           ((34, 45, 60), "TLC tR: SK hynix V9 34 us, BiCS8 40 us, Samsung V8 45 us (published); datasheet pending (SC5)"),
    "t_r_slc":           ((12, 20, 30), "SLC-mode page read on TLC parts (unverified)"),
    "t_r_xl":            ((3, 4, 5), "Kioxia XL-Flash read: under 5 us gen 2, 3 us gen 3"),
    "chan_cmd":          ((0.4, 0.54, 0.8), "channel command/status overhead per read (measured in RTL sim)"),
    "ldpc_hard":         ((1.0, 2.0, 8.0), "hard LDPC decode; 8 us per 4 KB in 2013 data, faster in current controllers (unverified)"),
    "ldpc_soft_extra":   ((45, 135, 200), "read-retry: one tR per step, 4.5 steps average at 3-month retention (arXiv 2012.12178)"),
    "completion_irq":    ((3, 6, 12), "MSI-X + interrupt + cuFile completion to the caller"),
    "completion_poll":   ((0.5, 1.0, 2.0), "completion polled by the GPU thread"),
    "rdma_one_way":      ((2, 3, 6), "NIC + switch + NIC one way; NVMe-oF adds 11.7 us over local in total (SYSTOR 2017)"),
    "target_sw":         ((3, 6, 15), "storage target software: NIXL/NVMe-oF target, per request"),
}


def v(name, case):
    return C[name][0][{"low": 0, "typ": 1, "high": 2}[case]] * US


NAND_IF = {"stage1": 1400e6, "stage3": 2400e6}               # MT/s (P2)
LINK_BPS = {"stage1": 56e9, "stage3": 113.5e9}                # card host link, practical
DIES = {"stage1": 384, "stage3": 512}
PLANES = 4
PAGE = 16 * KIB


def queue_wait(service_s, rho):
    return rho / (2 * (1 - rho)) * service_s if rho > 0 else 0.0


def nand_read(case, stage, nbytes=4 * KIB, slc=False, rho=0.0, soft=False, xl=False):
    tr = v("t_r_xl" if xl else ("t_r_slc" if slc else "t_r_tlc"), case)
    xfer = nbytes / NAND_IF[stage] + v("chan_cmd", case)
    t = queue_wait(tr, rho) + tr + xfer + v("ldpc_hard", case)
    if soft:
        t += v("ldpc_soft_extra", case)
    return t


def path_l2_4k(case="typ", stage="stage3", slc=False, rho=0.0, soft=False, xl=False):
    """GPU-initiated 4 KiB read from a local card behind the GPU's PCIe switch."""
    parts = {
        "GPU writes SQE + doorbell": v("gpu_doorbell", case),
        "PCIe to card (2 hops)": 2 * v("pcie_hop", case) + v("pcie_link", case),
        "NVMe fetch + parse": v("nvme_fetch", case),
        "FTL lookup": v("ftl_lookup", case),
        "NAND queue + tR + transfer + ECC": nand_read(case, stage, 4 * KIB, slc, rho, soft, xl),
        "DMA 4 KiB to HBM (2 hops)": 2 * v("pcie_hop", case) + v("pcie_link", case) + 4 * KIB / LINK_BPS[stage],
        "completion (polled)": v("completion_poll", case),
    }
    return parts


def path_l1_block(case="typ", stage="stage1", block=2 * MIB, rho=0.0):
    """cuFile read of one KV block, striped over all slices and dies: one tR wave, then link-bound."""
    pages = block / PAGE
    waves = max(1.0, pages / (DIES[stage] * PLANES))
    parts = {
        "cuFile + driver submit": v("cufile_submit", case),
        "PCIe to card + NVMe fetch": 2 * v("pcie_hop", case) + v("pcie_link", case) + v("nvme_fetch", case),
        "FTL lookups (pipelined)": v("ftl_lookup", case),
        "NAND: queue + tR wave(s)": waves * (queue_wait(v("t_r_tlc", case), rho) + v("t_r_tlc", case)),
        "data over card link (link-bound)": block / LINK_BPS[stage],
        "completion interrupt": v("completion_irq", case),
    }
    return parts


def path_l3_remote_block(case="typ", stage="stage3", block=2 * MIB, rho=0.0, nic_bps=100e9):
    """GPU in a GB300 tray reads a KV block from a Moonlight node over RDMA (one 800G port per GPU)."""
    local = path_l1_block(case, stage, block, rho)
    parts = {
        "request: GPU/NIXL -> NIC -> switch -> node NIC": v("rdma_one_way", case),
        "target software (node)": v("target_sw", case),
        "NAND: queue + tR wave(s)": local["NAND: queue + tR wave(s)"],
        # card link and network are pipelined (cut-through): the slower one sets the time
        "data: card link / GPU network port (slower of the two, pipelined)": max(block / LINK_BPS[stage], block / nic_bps),
        "response one-way + GPUDirect RDMA write": v("rdma_one_way", case),
    }
    return parts


def session_restore(kv_gb, tier_gbps):
    return kv_gb * GB / (tier_gbps * GB)


REFERENCE = [  # tier, latency to first byte (typ), bandwidth per GPU (GB/s), capacity, note
    ("HBM3e (B300)", "~0.5 us", "~8,000", "288 GB per GPU", "on package"),
    ("Grace LPDDR5X via NVLink-C2C (GB300)", "<~1 us (not published)", "~190 (480 GB Grace DRAM peaks at 384 GB/s, shared by 2 GPUs)", "480 GB per Grace", "the G2 tier on GB300"),
    ("Host DDR5 via PCIe (HGX)", "~1-2 us", "~50 (Gen5 x16) / ~100 (Gen6 x16)", "1-4 TB per server", "the G2 tier on HGX"),
    ("CXL DRAM (HGX host)", "~0.25 us load + PCIe hop", "36-64 per card", "0.25-2 TB per card", "host-attached"),
    ("Local Gen6 SSD (GDS)", "~60-90 us", "~28 per drive", "up to ~30 TB", "commodity"),
]


def fmt(parts):
    tot = sum(parts.values())
    rows = [f"| {k} | {x / US:,.1f} | {100 * x / tot:.0f} % |" for k, x in parts.items()]
    return rows, tot


def main():
    out, res = [], {}
    cases = [
        ("L2: GPU-initiated 4 KiB, TLC, idle", path_l2_4k("typ", "stage3", False, 0.0)),
        ("L2: GPU-initiated 4 KiB, TLC, NAND 70 % busy", path_l2_4k("typ", "stage3", False, 0.7)),
        ("L2: GPU-initiated 4 KiB, SLC partition, idle", path_l2_4k("typ", "stage3", True, 0.0)),
        ("L2: GPU-initiated 4 KiB, XL-Flash class media, idle", path_l2_4k("typ", "stage3", False, 0.0, False, True)),
        ("L2: 4 KiB, TLC, soft-decode retry (worn NAND)", path_l2_4k("typ", "stage3", False, 0.0, True)),
        ("L1: cuFile 2 MiB KV block, stage 1 (Gen5 card), idle", path_l1_block("typ", "stage1", 2 * MIB)),
        ("L1: cuFile 2 MiB KV block, stage 3 (Gen6 card), idle", path_l1_block("typ", "stage3", 2 * MIB)),
        ("L3: GB300 GPU <- Moonlight node over RDMA, 2 MiB block", path_l3_remote_block("typ", "stage3", 2 * MIB)),
    ]
    for name, parts in cases:
        rows, tot = fmt(parts)
        res[name] = {"total_us": tot / US, "parts_us": {k: x / US for k, x in parts.items()}}
        out += [f"### {name}: {tot / US:,.1f} us", "", "| Step | us | Share |", "| --- | --- | --- |"] + rows + [""]
    # ranges for the headline paths
    for name, fn in (("L2 4 KiB TLC", lambda c: path_l2_4k(c)), ("L1 2 MiB stage 1", lambda c: path_l1_block(c, "stage1")),
                     ("L3 remote 2 MiB", lambda c: path_l3_remote_block(c))):
        rng = [sum(fn(c).values()) / US for c in ("low", "typ", "high")]
        res[name + " range_us"] = rng
        out.append(f"- {name}: {rng[0]:,.0f} / **{rng[1]:,.0f}** / {rng[2]:,.0f} us (low / typ / high)")
    out.append("")
    out += ["### Session restore time (bandwidth bound)", "", "| KV per session | Moonlight Gen5 card 56 GB/s | Gen6 card 114 GB/s | 1 GPU's 800G port 100 GB/s | Grace memory ~190 GB/s per GPU |", "| --- | --- | --- | --- | --- |"]
    for kv in (1.3, 5.4, 21.5):
        out.append(f"| {kv} GB | {session_restore(kv, 56) * 1e3:.0f} ms | {session_restore(kv, 114) * 1e3:.0f} ms | "
                   f"{session_restore(kv, 100) * 1e3:.0f} ms | {session_restore(kv, 190) * 1e3:.0f} ms |")
    res["reference"] = REFERENCE
    os.makedirs(os.path.join(os.path.dirname(__file__), "results"), exist_ok=True)
    json.dump(res, open(os.path.join(os.path.dirname(__file__), "results", "latency.json"), "w"), indent=1)
    print("\n".join(out))


if __name__ == "__main__":
    main()
