"""KV-cache restore vs recompute: how much bandwidth a GPU node needs, and what Moonlight supplies (M1 s9).

When a returning session's KV-cache is not in GPU memory, the server either recomputes it
(prefill) or restores it from a tier. Restoring wins only if the tier delivers the bytes faster
than the GPUs can recompute them. This model computes, per model x GPU generation x context
length, the restore bandwidth per 8-GPU node at which restore and recompute take the same time
("break-even"), and compares it with what each tier supplies.

All inputs are public spec values or stated assumptions (see INPUTS in the output). Nothing is
measured. Run:  python3 sim/value/kv_value.py  -> markdown to stdout, JSON to sim/value/results/
"""
import json
import os

GB = 1e9
KIB = 1024

# ---- models: KV bytes per token at BF16, active params, attention shape ----
# Llama: 2 (K,V) x layers x kv_heads x head_dim x 2 bytes. Attention FLOPs for a causal prefill
# of n tokens ~ 2 x layers x d_attn x n^2 (QK^T and AV, halved by the causal mask), d_attn = heads x head_dim.
# DeepSeek-V3 (MLA): cache = layers x (kv_lora_rank 512 + rope 64) x 2 bytes; d_attn per pair uses
# q/k head dim 192 and v head dim 128 over 128 heads -> (192+128)/2 x 128 = 20480 effective.
MODELS = {
    "Llama-3.1-8B": dict(params=8.0e9, layers=32, kv_bytes_bf16=2 * 32 * 8 * 128 * 2, d_attn=4096),
    "Llama-3.1-70B": dict(params=70.6e9, layers=80, kv_bytes_bf16=2 * 80 * 8 * 128 * 2, d_attn=8192),
    "DeepSeek-V3 (MLA, 37B active)": dict(params=37e9, layers=61, kv_bytes_bf16=61 * (512 + 64) * 2, d_attn=20480),
}

# ---- GPUs: dense FP8 tensor peak per GPU (vendor specs) ----
GPUS = {
    "H100 SXM": 1.979e15,       # NVIDIA H100 datasheet, FP8 dense
    "B200": 4.5e15,             # NVIDIA DGX B200 (72 PF FP8 per 8 GPUs); SemiAnalysis 4,500 dense
    "Rubin (prelim.)": 17.5e15, # NVIDIA HGX page, FP8/FP6 dense per GPU, preliminary
}
GPUS_PER_NODE = 8
MFU = {"low": 0.35, "typ": 0.50, "high": 0.60}   # prefill model-FLOPs utilisation (assumption)
KV_FP8 = True                                     # serving with FP8 KV-cache halves bytes per token

# ---- tiers: restore bandwidth into one node's GPUs (GB/s) and capacity (TB) ----
TIERS = [
    ("1 Gen5 NVMe SSD", 14, 30.72),
    ("CPU DRAM over 8 GPU links (2 TB)", 400, 2),
    ("2 CXL DRAM cards", 72, 4),
    ("Moonlight stage 0", 30, 48),
    ("Moonlight stage 1 (Gen5)", 56, 48),
    ("Moonlight stage 3 (Gen6)", 114, 48),
    ("2 x Moonlight stage 3", 228, 96),
]

CONTEXTS = [4096, 32768, 131072]


def kv_bytes(model, n):
    b = MODELS[model]["kv_bytes_bf16"] * n
    return b / 2 if KV_FP8 else b


def prefill_flops(model, n):
    m = MODELS[model]
    return 2 * m["params"] * n + 2 * m["layers"] * m["d_attn"] * n * n


def recompute_s(model, gpu, n, case="typ"):
    return prefill_flops(model, n) / (GPUS[gpu] * GPUS_PER_NODE * MFU[case])


def breakeven_gbps(model, gpu, n, case="typ"):
    return kv_bytes(model, n) / recompute_s(model, gpu, n, case) / GB


def prefill_nodes_replaced(model, gpu, n, tier_gbps, case="typ"):
    """Node-equivalents of prefill compute one tier stands in for at 100 % cache-hit load:
    restores per second it can serve x recompute seconds each restore avoids."""
    restores_per_s = tier_gbps * GB / kv_bytes(model, n)
    return restores_per_s * recompute_s(model, gpu, n, case)


def run():
    res = {"inputs": dict(models=MODELS, gpus=GPUS, gpus_per_node=GPUS_PER_NODE, mfu=MFU,
                          kv_fp8=KV_FP8, tiers=TIERS, contexts=CONTEXTS), "breakeven": [], "sessions": [],
           "replaced": []}
    for model in MODELS:
        for gpu in GPUS:
            for n in CONTEXTS:
                row = dict(model=model, gpu=gpu, ctx=n, kv_gb=kv_bytes(model, n) / GB,
                           recompute_ms=recompute_s(model, gpu, n) * 1e3,
                           breakeven=[breakeven_gbps(model, gpu, n, c) for c in ("high", "typ", "low")])
                res["breakeven"].append(row)
    for model in MODELS:
        for n in CONTEXTS:
            res["sessions"].append(dict(model=model, ctx=n, per_moonlight=48e12 / kv_bytes(model, n),
                                        per_2tb_dram=2e12 / kv_bytes(model, n)))
    for gpu in GPUS:
        for name, bw, _ in TIERS:
            res["replaced"].append(dict(gpu=gpu, tier=name,
                                        nodes=prefill_nodes_replaced("Llama-3.1-70B", gpu, 32768, bw)))
    return res


def report(res):
    o = ["## Break-even restore bandwidth per 8-GPU node (GB/s), FP8 KV-cache",
         "Restore beats recompute when the tier delivers more than this. Range: MFU 0.60 / **0.50** / 0.35.", "",
         "| Model | GPU | Context | KV per session (GB) | Recompute (ms) | Break-even GB/s |", "| --- | --- | --- | --- | --- | --- |"]
    for r in res["breakeven"]:
        b = r["breakeven"]
        o.append(f"| {r['model']} | {r['gpu']} | {r['ctx'] // 1024}K | {r['kv_gb']:.2f} | {r['recompute_ms']:.0f} | "
                 f"{b[0]:.0f} / **{b[1]:.0f}** / {b[2]:.0f} |")
    o += ["", "## Sessions held per tier (FP8 KV)", "", "| Model | Context | Per 48 TB Moonlight | Per 2 TB host DRAM |",
          "| --- | --- | --- | --- |"]
    for r in res["sessions"]:
        o.append(f"| {r['model']} | {r['ctx'] // 1024}K | {r['per_moonlight']:,.0f} | {r['per_2tb_dram']:,.0f} |")
    o += ["", "## Prefill node-equivalents one tier stands in for at full cache-hit load (Llama-3.1-70B, 32K context)",
          "Above 1.0 the tier restores faster than the node could recompute; below 1.0 recompute is faster.", "",
          "| Tier | GB/s | " + " | ".join(GPUS) + " |", "| --- | --- |" + " --- |" * len(GPUS)]
    for name, bw, _ in TIERS:
        vals = [next(x["nodes"] for x in res["replaced"] if x["gpu"] == g and x["tier"] == name) for g in GPUS]
        o.append(f"| {name} | {bw} | " + " | ".join(f"{v:.2f}" for v in vals) + " |")
    return "\n".join(o)


if __name__ == "__main__":
    r = run()
    os.makedirs(os.path.join(os.path.dirname(__file__), "results"), exist_ok=True)
    with open(os.path.join(os.path.dirname(__file__), "results", "kv_value.json"), "w") as f:
        json.dump(r, f, indent=1)
    print(report(r))
