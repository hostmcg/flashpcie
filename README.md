# flash-card

x16 PCIe NVMe flash card with near-flash compute.

- Targets: 64 GB/s read, 16 GB/s write; stretch >112 GB/s on PCIe 6.0 x16
- Prototype: FPGA, bring-up at PCIe Gen5 first, Gen6 when the kit is available
- NAND: TLC, 48 TB base, PCBA laid out for ~80 TB; routed to 4800 MT/s rules, populated with 3600 MT/s parts
- Card: full-length, 150-250 W with auxiliary power
- Build/sim: AWS (F2 instances for Vivado)

Program plan and status: https://claude.ai/artifact/BcLhX4NUQMC9qn7yvrhvdu

## Layout
| Path | Contents |
| --- | --- |
| docs/specs | Block specs (S1-S10) |
| rtl/ | FPGA RTL: host_nvme, nand_ctrl, vector_engine, top |
| fw/ftl | FTL firmware |
| sim/cocotb | Testbenches |
| hw/kicad | Schematic, footprints, placement |
| supply-chain | BOM, availability, lead times |
