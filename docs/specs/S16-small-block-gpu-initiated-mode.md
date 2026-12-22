# S16 Small-block, GPU-initiated read mode (NVIDIA Storage-Next / SCADA)

Status: v0.1, Dec 20, 2026. **Note (M2):** Kioxia GP2 (XL-Flash, 18 M 512 B IOPS per Gen6 x4 drive) already matches this mode's modelled rate on 16 lanes; under strategy B, support GP-class drives first and keep this analysis for the raw-NAND SKU. Owner of: Moonlight's 512-byte random-read mode and the controller requirements it sets. Model: `sim/perf/small_block.py` (results in `sim/value/results/small_block.json`). NAND timings are placeholders until the datasheet (SC5). **Dec 22: Mike chose the 64-channel production chip, the configuration this spec needs for ~100 M 512 B reads/s.**

**Bottom line.** With TLC media, Moonlight's small-block rate is capped by NAND read time at about 27 M reads/s (10–55 M across cases), whatever the codeword size. An SLC-mode hot partition with 512 B–1 KiB ECC codewords lifts the 48-channel design to about 72–89 M on the target interface. Reaching NVIDIA's 100 M-per-drive goal needs a 64-channel, 512-die controller with 6-plane NAND: modelled at about 118 M.

## 1. Why this matters

- NVIDIA SCADA lets GPUs drive storage without the CPU brokering each request; cuFile stays for bulk transfers and SCADA handles high volumes of small random reads ([StorageReview](https://www.storagereview.com/news/nvidia-scada-puts-storage-control-on-the-gpu-as-cufile-goes-open-source?type=Enterprise)).
- Storage-Next aims to maximise 512-byte reads per GPU under power and tail-latency limits. More than 40 vendors are members; NVIDIA's roadmap calls for Gen7 SSDs at 100 M reads/s each.
- Reference result: 230 M 512-byte reads/s from one server with 44 Micron 9650 Gen6 SSDs behind three Broadcom PEX90000 switches.
- NVIDIA's own arithmetic: a Gen6 node link of 100 GB/s at 512 B is 200 M reads/s ([SNIA SDC25](https://www.snia.org/sites/default/files/2025-10/SNIA-SDC25-Newburn-Storage-Implications-New-Gen-AI-Apps.pdf)).

## 2. Model results (stage 3 geometry: 48 channels, 384 dies)

| Media | NAND interface | Codeword | M reads/s, low / typ / high | Limit |
| --- | --- | --- | --- | --- |
| TLC | 3,200 MT/s, 0.54 µs per read | 4 KiB | 10 / **23** / 23 | channels |
| TLC | 4,800 MT/s, 0.40 µs | 1 KiB | 10 / **27** / 55 | NAND array |
| SLC partition | 3,200 MT/s, 0.54 µs | 1 KiB | 49 / **51** / 51 | channels |
| SLC partition | 3,200 MT/s, 0.54 µs | 512 B | 49 / **64** / 64 | channels |
| SLC partition | 4,800 MT/s, 0.40 µs | 1 KiB | 49 / **72** / 72 | channels |
| SLC partition | 4,800 MT/s, 0.40 µs | 512 B | 49 / **73** / 89 | NAND array |

- Host link is not the limit: Gen6 x16 carries about 189 M reads/s at about 600 B upstream per read.
- At 100 M reads/s on 48 channels, each read may take only 461 ns of channel time. That leaves 0 ns for data at today's 0.54 µs overhead and 61 ns at the 0.40 µs target.

**Controller options for 100 M:**

| Channels | Dies | Planes | SLC tR | Codeword | Array limit | Channel limit | Result |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 48 | 384 | 4 | 20 µs | 512 B | 73 M | 89 M | 73 M |
| 64 | 512 | 4 | 20 µs | 512 B | 97 M | 118 M | 97 M |
| **64** | **512** | **6** | **20 µs** | **512 B** | **146 M** | **118 M** | **118 M** |
| 64 | 512 | 6 | 20 µs | 1 KiB | 146 M | 96 M | 96 M |

## 3. Requirements for the production controller

1. **SLC hot partition:** a namespace in SLC mode, size set by the user (a third of the TLC capacity it uses). Small codewords are safe there because SLC raw bit error rates are low.
2. **Codeword modes:** 512 B and 1 KiB LDPC codewords for the SLC namespace; 4 KiB stays for TLC.
3. **Channel overhead per read ≤ 0.40 µs:** NV-DDR-speed command cycles and Toggle DDR 6.0 with SCA (S14), which overlaps command and data.
4. **64 channels, 512 dies, 6 independent planes:** 64 TB at 1 Tb dies. Board study: 32 packages of 16 dies against today's 24 (S13, S9).
5. **Hardware read fast path:** at least 120 M commands/s without firmware per I/O; L2P lookup in hardware (the 16 KiB unit covers 512 B reads with an offset).
6. **GPU-resident queues:** NVMe submission and completion queues and doorbells placed in GPU memory, reached peer-to-peer; at least 1,024 queue pairs.
7. **512 B LBA format** on the SLC namespace.

## 4. What to do now

- Join Storage-Next; ask for the SCADA device requirements and test suite.
- Stage 0 demo: GPU-resident queues on one slice (the FPGA front end accepts any queue address), measured with a GPU-initiated I/O library such as BaM.
- Add requirements 1–7 to the production-controller spec; feed 4 into the S14 NAND roadmap.
