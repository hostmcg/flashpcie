# S8 Clocking, reset and board management (prototype)

Status: DRAFT v0.1, Dec 11, 2026.

## 1. Clocks

| Clock | Source | Destination | Note |
| --- | --- | --- | --- |
| PCIe 100 MHz refclk | Slot (CEM) | Switch upstream | Common clock, no SRIS |
| PCIe refclk to FPGAs | Switch refclk outputs or a Gen5-grade fanout buffer | 4 FPGA PCIe hard IPs | Low-jitter HCSL, length-matched per slice |
| FPGA fabric / EMIF / HPS refs | One programmable clock generator on card | Each slice | One part, fanned out per slice |
| NAND bus clocks | FPGA PLLs | NAND | Derived, 800-1600 MT/s on proto (S3) |
| MCU clock | Crystal | Board MCU | |

## 2. Reset and configuration

- PERST# from the slot goes to the switch and to the board MCU.
- The MCU controls each FPGA's configuration pins (nCONFIG / status / done) and per-slice resets, and releases each slice's downstream link only after its FPGA is configured.
- Each FPGA configures from its own QSPI flash (Active Serial x4). The MCU can mux QSPI for field updates.
- **Risk carried from S2:** total configuration time vs host enumeration. Mitigations:
  1. Keep the bitstream compressed and use the fastest AS mode.
  2. Configure on 3.3 V standby (aux) power, before the host boots, if aux power is present.
  3. Switch downstream hot-plug with a host rescan.

  Measure on the dev kit in R1.

## 3. Board management

| Function | Implementation |
| --- | --- |
| MCU | Arm Cortex-M class on 3.3 V standby |
| Host management | SMBus from slot to MCU: NVMe-MI basic management (v0), full NVMe-MI (v1) |
| Power telemetry/control | PMBus to all VRs, hot-swap/eFuse, PLP controller (S7) |
| Temperature | Sensors per slice (FPGA, NAND zone), plus inlet, outlet and switch; FPGA on-die sensors via HPS |
| Power-fail | Comparator on 12 V input to MCU interrupt, then broadcast flush to all 4 FPGAs (S5/S7) |
| Identity | FRU/VPD EEPROM |
| Indicators | Activity/fault LEDs per slice |
| Firmware update | NVMe FW download/commit (v1) covering FPGA bitstreams + MCU image |

## 4. Debug access

- Debug header: USB-JTAG chain across the 4 FPGAs (switchable per slice), MCU SWD, and the switch's management port.
- UARTs: each FPGA HPS console plus MCU console, multiplexed to a USB-UART bridge on the debug header.
- Test points on every rail and on each slice's PCIe refclk.

## 5. Open items

1. Configuration time on Agilex 5 (measure in R1).
2. Is the 3.3 V aux rail always present in your target servers? It determines whether early configuration is possible.
3. NVMe-MI scope for MVP.
