# S14 NAND die vs NAND package: options and roadmap

Status: v0.1, Dec 20, 2026. Owner of: how Moonlight buys and integrates NAND (vendor packages, known-good die, wafers, stacked flash) per stage. Inputs: S3 (channel controller), S5 (mapping table), S9 (thermal), P2 (performance model). No vendor data yet; NAND datasheets wait on the NDA (SC5). **Decided Dec 22 (Mike): standard NAND packages from available partners (option A); the production chip has 64 channels.**

**Recommendation.** Stay on vendor 16-die packages through stage 2 and into the first production SoC. Buying bare die or wafers only pays at SSD-maker volume, and it moves test, burn-in and qualification onto us. What the die roadmap does change now are four requirements: the SoC's NAND interface (4.8 GT/s, Toggle DDR 6.0 with SCA as well as ONFI), the chip-enable count per channel, mapping-table headroom for denser dies, and a reserved UCIe port for stacked flash (HBF class) from about 2028.

## 1. Terms

| Term | What you buy | Who tests and burns it in | Who sells it |
| --- | --- | --- | --- |
| Package (today) | BGA with 8 or 16 dies wire-bonded inside, marked, warranted | NAND vendor | NAND vendors and distributors, under NDA for datasheets |
| Known good die (KGD) | Bare dies, tested to the same level as packaged parts | Vendor; KGD gets 100 % burn-in ([Winbond](https://winbond.com/hq/product/code-storage-flash-memory/kgd)) | Common for NOR and small SLC NAND; for 3D TLC, only to large partners |
| Wafer | Uncut wafers; the buyer dices, tests and packages them ([SMI interview, Tom's Hardware](https://www.tomshardware.com/pc-components/ssds/smi-ceo-says-no-pcie-6-0-ssds-for-pc-until-2030-as-nvidia-demands-100m-iops-wallace-c-kou-on-the-future-of-ssds)) | Buyer | NAND vendors to SSD makers. Phison buys 16 EB a year at wafer level ([Blocks & Files](https://blocksandfiles.com/?p=52108)) |
| Stacked flash (HBF class) | 8- or 16-high NAND stack with TSVs on a logic base die, UCIe host interface | Vendor | SanDisk and SK hynix samples from H2 2026; Samsung zNAND-O in development |

Packaging work on purchased die goes to memory OSATs such as Powertech (PTI), which has packaged NAND for Micron and SanDisk ([Digitimes](https://apps.digitimes.com/news/a20111102PB200.html)).

## 2. Today's design

- 4 FPGAs x 12 channels x 8 dies = 384 dies of 1 Tb TLC, 48 TB (P2).
- 24 packages of 16 dies on the bottom side, 6 per FPGA; each package carries 2 channels of 8 dies (4 CE x 2 LUN, S3).
- The PCB channel is point-to-point (one package per channel). The 8-die load sits inside the package on the wire-bond bus.
- P2 needs **3,200 MT/s or faster** on every channel for 25 M IOPS at stage 3. The board is routed to 4,800 MT/s rules; bring-up starts at 800–1,200 MT/s.

## 3. The die roadmap that matters to Moonlight

| Item | Status Dec 2026 | Effect on Moonlight |
| --- | --- | --- |
| Interface speed | Kioxia/SanDisk BiCS10 (332 layers, 1 Tb TLC) samples at up to 4.8 Gb/s per pin with Toggle DDR 6.0 + SCA; volume production in 2027 ([Blocks & Files](https://www.blocksandfiles.com/flash/2026/07/03/kioxia-and-sandisk-sample-shipping-332-layer-3d-nand/5266362?type=News)). Micron G9 and BiCS8 run up to 3,600 MT/s ([Tom's Hardware](https://www.tomshardware.com/tech-industry/kioxias-new-10th-gen-332-layer-4-8-gb-s-3d-nand-flash-is-33-percent-faster-than-its-8th-gen-ics)) | 4.8 GT/s gives 4.8 GB/s raw per 8-bit channel; covers the P2 need with margin. SCA (separate command and address) is a protocol change: the SoC PHY must support it |
| Speed with many dies | Multi-die loading cuts I/O speed. Kioxia's bridge chip doubles the NAND interface speed even with several packages per channel ([Kioxia](https://www.kioxia.com/en-jp/rd/technology/topics/topics-60.html)); Samsung demonstrated a frequency-boosting interface chip in a 16-die package ([ISSCC 2015](https://remotecenter.postech.ac.kr/handle/2014.oak/118864)) | Ask vendors for the **rated speed of a 16-die package with 8 dies per channel**, which can be below the die's headline speed. Packages with a bridge chip are the way to more dies per channel |
| Die density | 1 Tb TLC is mainstream; 2 Tb QLC exists (BiCS8); BiCS10 lifts bit density 59 % | 384 dies of 2 Tb = 96 TB. QLC endurance must be checked against 1 DWPD (S4) |
| Layer count and bonding | Samsung V10 (400+ layers) and Kioxia CBA bond the CMOS to the array wafer ([Tom's Hardware](https://www.tomshardware.com/pc-components/dram/samsung-debuts-three-next-generation-memory-technologies-for-ai-data-centers-zhbm-znand-o-and-bv-nand-all-rely-on-advanced-wafer-bonding-technologies)) | Faster, lower-power I/O; no direct design change |
| Stacked flash next to compute | HBF spec v0.7 on OCP: up to 512 GB per stack, 8- or 16-high, three grades from ~0.4 to 3.0 TB/s, UCIe host interface ([OCP](https://www.opencompute.org/documents/ocp-hbf-architecture-specification-v0-7-0-final-pdf/), [SK hynix](https://www.hpcwire.com/off-the-wire/sk-hynix-unveils-1st-hbf-standard-specifications-with-sandisk-at-fms-2026/)); SanDisk taped out its first HBF die, with inference products sampling in 2027 ([StorageReview](https://www.storagereview.com/news/sandisk-tapes-out-its-first-hbf-memory-die-targets-2027-for-inference-product-samples)). Samsung zNAND-O: 4- or 8-high V10 stacks over UCIe, claimed 7x the read bandwidth of conventional NAND ([HWBusters](https://hwbusters.com/news/samsung-znand-o-puts-flash-right-next-to-the-processor-and-a-256tb-ssd-squeezes-into-e3-s/)) | A possible in-package hot tier for the production SoC (section 5) |

## 4. Integration options

| Option | Capacity path | NAND I/O speed | Board and thermal | Test and quality | Volume and supply | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| **A. Vendor 16-die packages** (today) | 48 TB; 96 TB with 2 Tb dies | Vendor-rated for 8 dies per channel | Known footprint; S9 package model holds; reworkable | Vendor screens, burns in and warrants | Any volume; allocation is the risk in a shortage | **Stages 0–3** |
| B. Vendor 32-die or bridge-chip packages | 96 TB TLC with 768 dies | Bridge chip keeps speed with 16 dies per channel | Taller package against the bottom-side height limit and the 0.5 mm pad (S9); more heat per package | Vendor | Only where the vendor offers it | Evaluate for a 96 TB TLC SKU |
| C. Custom package from KGD or wafers via an OSAT | Die count, ballout and bridge chip chosen to fit the SoC | Best: short bonds, our own bridge chip | Footprint and thermal designed by us | **We** screen, burn in and qualify (JEDEC stress tests); field returns are ours to analyse | Wafers and KGD are sold to SSD makers at large volume; wafer prices surged in the 2026 shortage | Reconsider at production volume |
| D. SiP: controller and NAND dies in one package | Limited by package size | Best | Concentrates controller and NAND heat; one bad die scraps the module | We own everything | Volume only | No: wrong for a 48 TB card |
| E. Bare die on board | 384 dies on the PCB | Good | No rework; no screening after assembly | Poor | — | No |
| F. Stacked flash (HBF/zNAND-O) on the SoC package | 0.5 TB per stack; hot tier only | 0.4–3.0 TB/s per stack | 2.5D package, SoC-class cooling | Vendor stack, our package qualification | Samples 2026–27; price unknown | **Stage 4 option** for the hot tier |

## 5. Roadmap

| Stage | NAND form | What to do |
| --- | --- | --- |
| 0–2 (Agilex board, Versal rev B) | Vendor 16-die packages, 2 channels per package | Pick a footprint that two vendors offer. Under NDA, ask for: rated speed per channel with 8 dies; bridge-chip and 32-die package options; 2 Tb die timing; KGD/wafer terms and minimums; Toggle 6.0/SCA vs ONFI 5.x details |
| 3 (production SoC, Gen6) | Vendor packages by default | SoC requirements: NAND PHY at 4.8 GT/s or faster; Toggle DDR 6.0 with SCA and ONFI NV-LPDDR4; at least 8 CE per channel, 16 if option B is taken; die geometry loaded from the parameter page and vendor tables (S3 already does this). Mapping-table headroom: DDR5 sized for 96 TB in 16 KiB mode, or HMB in CXL memory (M1 J4) |
| 3+ (volume) | Option C if the volume earns wafer or KGD supply | Business case: packaging margin saved against test, burn-in and qualification cost and risk. Re-run S9 with the custom package |
| 4 (about 2028) | Packages for capacity, plus HBF-class stacks in the SoC package as a hot read tier | Reserve a UCIe port in the SoC architecture. Decide in 2027 after HBF samples, pricing and endurance data. Uses: vector index, model weights, filter source at 0.4–3 TB/s |

## 6. Effect of denser dies on the mapping table

| Card capacity | Dies | 16 KiB table per FPGA | 4 KiB table per FPGA | Fits 8 GiB DDR5? |
| --- | --- | --- | --- | --- |
| 48 TB | 384 x 1 Tb | ~2.8 GiB | ~11.2 GiB | 16 KiB only |
| 80 TB | denser dies (S5 growth case) | ~4.7 GiB | ~18.7 GiB | 16 KiB only |
| 96 TB | 384 x 2 Tb or 768 x 1 Tb | ~5.6 GiB (+ ~1 GiB metadata) | ~22.4 GiB (needs 33-bit entries) | 16 KiB, tight |

Scaled from S5. Beyond 96 TB, either the DDR5 grows (32 Gb x16 parts are already the largest in S5) or the table moves partly into host CXL memory (M1 section 5).

## 7. Open questions

1. Rated I/O speed for the candidate 16-die package with 8 dies per channel (NDA).
2. Is QLC acceptable for a capacity SKU at reduced DWPD? Needs an S4 endurance run.
3. Does the vendor sell KGD or wafers of 3D TLC to a company of our size, and at what minimum?
4. HBF: endurance, write path and price per GB; access to samples through the OCP workstream.

## 8. Affected specs

S3 (PHY, SCA, CE count), S5 (table size), S9 (package thermal model, height), S13 (footprint), P2 (I/O speed), S7 (program power with more dies), S0 section 12.
