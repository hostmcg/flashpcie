# hw/kicad: flash-card PCBA (K1)

- `make_board.py` regenerates `flash-card.kicad_pcb`: board outline 312 x 111.15 mm, bracket keepout, switch zone, and four identical 64 mm slices (FPGA, core VRM, DDR5 on top; NAND on bottom). Floorplan only, no parts placed yet.
- `floorplan.png` is a render of the floorplan layers.
- KiCad 7.0.11.

## Caveats
- The edge outline and gold-finger geometry are placeholders. The exact PCIe CEM add-in-card drawing comes from the PCI-SIG CEM spec (member document), so we need your copy.

## Footprints needed (from the BOM tab)
| Part | Footprint source |
| --- | --- |
| Agilex 5 E-Series B32A | Custom, from the Altera package drawing / pin-out file |
| Broadcom PEX89048 (29 x 29 mm) | Custom, from the Broadcom datasheet (NDA) |
| DDR5 x16 FBGA | Custom, from the vendor datasheet |
| TLC NAND BGA-132/152 | Custom, from the NAND vendor datasheet (NDA, SC5) |
| 12V-2x6 connector | Vendor CAD model (Amphenol/Molex) |
| Regulators, sequencer, MCU, clocks, sensors, EEPROM, QSPI | KiCad library or vendor footprints |
| PLP caps 35 V polymer, ~10 x 10 mm | KiCad library |
