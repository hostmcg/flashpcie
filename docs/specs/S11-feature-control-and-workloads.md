# S11 Feature control and workload coverage

Status: v0.1, Dec 14, 2026. Built in RTL and tested: the three control levels, the 16-bit feature map, Get/Set Features, the lock, and the Identify report.

**Bottom line**
- Every feature beyond plain NVMe can be turned off at three levels: in the build, by the SKU, and by the host. The design falls back to a working baseline either way.
- Turning one feature off never affects another, or plain reads and writes. That is tested.
- The catalog below adds complementary features so the same card serves several workload types, not only KV-cache:
  - standard NVMe Flexible Data Placement;
  - Zoned Namespaces;
  - the Key-Value command set;
  - Copy;
  - end-to-end protection;
  - a predictable-latency mode;
  - compression;
  - vector search assist.
- Each feature gets a bit in the same map.

## 1. Three control levels

A feature works only if all three levels allow it: **effective = built AND allowed AND enabled**.

| Level | Who sets it | Mechanism | Can be raised later? | Use |
| --- | --- | --- | --- | --- |
| **Build** | Engineering, per bitstream / SoC netlist | `FEAT_PRESENT` parameter. A feature that is off is not synthesized: no logic, no power, no timing paths. | No, new image | Fit a smaller FPGA; drop a block that fails timing; SoC die-area variants |
| **SKU / boot** | Manufacturing, signed firmware | `feat_allow` input. On the prototype it comes from the board MCU / HPS at boot (signed config). On the SoC it comes from eFuses. | No, the host can't override it | Product SKUs; defeature a block with an erratum in the field |
| **Run time** | Host, per controller | NVMe Set Features, vendor Feature ID 0xC0. CDW11[15:0] enables, CDW11[31] locks until reset. | Yes, unless locked | Tenant or workload profiles; A/B tests; turn a feature off if a workload misbehaves |

What's built today:

| Feature | Where | Test |
| --- | --- | --- |
| Build-time removal | `nvme_ctrl` (`g_filter` generate) | Lint of `FEAT_PRESENT` variants; no filter instance in the no-filter build |
| SKU mask | `feat_allow` port on `nvme_ctrl` / `slice_top` | `feature_control_matrix`, `features_get_set_lock` |
| Run-time enable and lock | Set/Get Features 0xC0 / 0xC1 | same tests |

### Reporting

The host and management software can always see what's present, allowed and on:

| Where | Contents |
| --- | --- |
| Identify Controller, bytes 3072-3087 (vendor area) | "FEAT" magic; built mask; allowed mask; `{lock, 15'b0, enabled}` |
| Get Features 0xC0 | `{lock, 15'b0, effective}` |
| Get Features 0xC1 | `{allowed, built}` |
| NVMe-MI / telemetry (S8) | same registers, read by the board MCU |

Error codes:
- A disabled vendor command returns **Invalid Opcode**, exactly as if it didn't exist, so standard drivers stay correct.
- Enabling a feature that isn't built or allowed returns **Invalid Field**.
- Changing a locked set returns **Command Sequence Error**.

### Rules every feature follows

1. **Bypass with no added latency when off.** For example, the vector engine is skipped on plain reads.
2. **No interference.** Turning a feature off must not change the behaviour of any other feature or of plain I/O.
3. **Data-format features are fixed per namespace at format time, not toggled at run time.** FP8 KV storage, compression and protection information change what's on the flash. Turning them off later must not make existing data unreadable. Their run-time bit only controls whether new namespaces may be formatted with them.
4. **Every feature ships with an on/off test** in the defeature matrix, and CI builds at least the full and baseline `FEAT_PRESENT` variants.

## 2. Two classes of bits

- **Product features** are visible to the host. They're listed in section 3.
- **Microarchitecture fallbacks ("chicken bits")** are for firmware and debug only, and are not host-visible. They let firmware work around an erratum or a marginal board without a new image:
  - NV-DDR → SDR fallback;
  - multi-plane read off;
  - blocks in flight per slice (1-8);
  - cache read;
  - read-retry tables;
  - LDPC soft decode;
  - scheduler read priority;
  - background vs on-demand GC;
  - write-buffer size.

  v0 still carries NV-DDR and multi-plane in the shared map (bits 4-5). v1 moves all microarchitecture bits to a firmware-only register block on the HPS bus, reported in telemetry.

## 3. Feature map (16 bits in v0; widens to 64 in v1, upper bits in CDW12-13)

| Bit | Feature | Class | Status | Off means |
| --- | --- | --- | --- | --- |
| 0 | FILTER (0xC1), predicate scan near flash | Product | **Built**, tested end to end | Opcode invalid; plain reads unaffected |
| 1 | KV GATHER (0xC2) | Product | **Built**, tested | Opcode invalid; the host gathers with plain reads |
| 2 | KV SCATTER (0xC3) | Product | **Built**, tested | Opcode invalid |
| 3 | FP8 KV storage (MXFP8, inline on gather/scatter) | Product, per namespace | Block built (`vec_fp8`); inline path waits on the layout decision | KV stored at full precision |
| 4 | NAND NV-DDR | Microarchitecture | **Built**, tested (SDR fallback, same data) | SDR interface, ~2.5x slower page transfer |
| 5 | Multi-plane and independent plane reads | Microarchitecture | **Built**: two-plane reads, and independent plane reads (`lun_sched` NPL slots, 78h per-plane status). 2.6x random reads where tR is the limit | One read per die (tested as the baseline) |
| 6 | Flexible Data Placement (FDP) | Product, standard | Planned, next | Single placement stream |
| 7 | Zoned Namespaces (ZNS) | Product, standard, per namespace | Planned | Conventional namespaces only |
| 8 | Key-Value command set | Product, standard | Planned | Block command set only |
| 9 | Copy command (offloaded copy) | Product, standard | Planned | Host reads and writes back |
| 10 | End-to-end protection (PI) | Product, standard, per namespace | Planned | No PI formats offered |
| 11 | Predictable Latency Mode + program/erase suspend | Product, standard | Planned | Best-effort latency |
| 12 | LZ4 compression (S6 F2) | Product, per namespace | Planned | Uncompressed |
| 13 | Vector top-k / similarity assist (S6 v1) | Product | Research | Host computes |
| 14 | Controller Memory Buffer (CMB) for queues and GPU P2P | Product, standard | Planned | Queues in host memory |
| 15 | pSLC write cache | Product | Planned (endurance trade) | TLC-direct writes |

Encryption is out, per the Dec 11 decision. No bit is assigned. The datapath has a slot between the write buffer and the NAND where an inline AES-XTS block could go in a later SKU without re-architecture.

## 4. Complementary features, by workload

Columns: **K** = LLM KV-cache offload, **R** = RAG / vector search, **A** = analytics scans, **C** = checkpoint / model load, **G** = general block (databases, VMs), **I** = log / stream ingest, **M** = multi-tenant inference. ● = main benefit, ○ = helps.

| Feature | K | R | A | C | G | I | M | Why it matters here | Hardware cost | Priority |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KV GATHER / SCATTER (built) | ● | ○ | | ○ | | | ● | Scattered pages to one GPU buffer in one command | Done | — |
| FILTER (built) | | ● | ● | | | ○ | | Only matches cross PCIe | Done | — |
| FP8 KV storage (bit 3) | ● | | | | | | ● | Halves flash space and writes for KV; endurance | Block done; layout open | 1 (after the decision) |
| **FDP** (bit 6) | ● | ○ | ○ | ● | ● | ● | ● | Host tags data streams. Separating KV, model and log data cuts the measured random-write amplification (~3.9 at 10% spare) toward 1. Matches the per-die GC already built (`fw/gc`). Supported in Linux. | Placement handles in the allocator; firmware | **2** |
| ZNS (bit 7) | ○ | | ○ | ● | | ● | | Append-only apps get write amplification ~1 and need less spare space | Zone state machine; the allocator is already log-structured | 4 |
| KV command set (bit 8) | ● | ○ | | | | | ○ | Store and fetch a KV-cache block by key, with no block map on the host | Hash index in DRAM; uses the gather engine | 5 |
| Copy (bit 9) | ○ | | ○ | ● | ● | | | Checkpoint or snapshot copies without crossing PCIe | Reuses the GC copy path | 3 |
| Predictable Latency Mode + suspend (bit 11) | ● | ● | | | ● | | ● | Read latency stays bounded while writes and GC run, so the inference tail is protected | Scheduler priority, suspend op in `nand_seq` | 3 |
| End-to-end PI (bit 10) | | | | | ● | | ○ | Enterprise databases require it | 8 bytes per block in the datapath | 6 |
| LZ4 (bit 12) | | | ● | ○ | ○ | ● | | 2-3x on logs and columnar data | 6 engines per FPGA (S6) | 6 |
| Vector top-k (bit 13) | ○ | ● | | | | | | Score keys near flash; return the top-k blocks only | DSP-heavy; research | 7 |
| CMB (bit 14) | ● | ○ | | ○ | | | | GPU P2P / GPUDirect queues; lower command latency | BAR memory in the FPGA | 5 |
| pSLC cache (bit 15) | | | | ● | | ● | | Absorbs write bursts (checkpoints) | Firmware; costs endurance | 7 |
| Multiple namespaces with per-namespace profiles | ● | ● | ● | ● | ● | ● | ● | One card, different formats per tenant (FP8 KV namespace beside a plain one) | Namespace table (NN=1 today) | 2 |

## 5. Example profiles (allow masks)

| Profile | Allowed bits | Notes |
| --- | --- | --- |
| Baseline NVMe | 4, 5 | Plain block device; every vendor opcode invalid |
| KV-cache | 1, 2, 3, 4, 5, 6, 11, 14 | Gather/scatter, FP8, FDP, predictable latency, CMB |
| Analytics | 0, 4, 5, 6, 9, 12 | Filter, Copy, compression |
| General enterprise | 4, 5, 6, 9, 10, 11 | FDP, Copy, PI, PLM |
| Lab / development | all | Engineering boards only |

A profile is a signed `feat_allow` value loaded at boot. The host can then enable a subset and lock it.

## 6. Verification

- `test_nvme_ctrl.py::features_get_set_lock` covers:
  - Identify vendor bytes;
  - Get Features 0xC0 / 0xC1;
  - Number of Queues (FID 7);
  - absent feature refused;
  - strap overrides the host;
  - lock.
- `test_slice_top.py::feature_control_matrix` covers:
  - FILTER off while KV GATHER and plain I/O still work;
  - back on;
  - a SKU strap that removes vendor commands and NV-DDR, after which the host can't re-enable them and SDR fallback writes and reads the same data;
  - lock of a profile.
- Build variants: lint clean at `FEAT_PRESENT` = 0x0037, 0x0036 and 0x0020. The no-filter build has no filter instance.
- Rule for new features: on test + off test + one interaction test with every built feature that shares its datapath.

## 7. Decisions for Mike

1. **Next standard feature.** I propose FDP (bit 6), then multiple namespaces. Together they serve every workload column and attack the random-write amplification directly.
2. **Profiles.** Are the four SKUs in section 5 the right set, or do you want different splits?
3. **Encryption.** Confirm it stays out; the slot is reserved but nothing is built.
