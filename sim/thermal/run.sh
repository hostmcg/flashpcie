#!/bin/bash
# Thermal study: rev A vs rev B floorplans, cooling packages, inlet, airflow split and mixing sensitivity.
# Manish Gajjar and Claude, 2026-12-18.  Run from the repo root.
set -e
T="python3 sim/thermal/thermal.py"; A=hw/kicad/placement_revA.json; B=hw/kicad/placement.json
$T $A --tag revA_base_35C
$T $B --tag revB_base_35C
$T $A --tag revA_full_35C --package full --h-plate 60
$T $B --tag revB_full_35C --package full --h-plate 60
$T $A --tag revA_full_45C --package full --h-plate 60 --inlet 45
$T $B --tag revB_full_45C --package full --h-plate 60 --inlet 45
$T $B --tag revB_full_35C_bot25 --package full --h-plate 60 --top-frac 0.75
$T $B --tag revB_full_45C_bot25 --package full --h-plate 60 --top-frac 0.75 --inlet 45
$T $B --tag revB_full_35C_mixlow --package full --h-plate 60 --mix 3e-4
$T $B --tag revB_full_35C_mixhigh --package full --h-plate 60 --mix 3e-3
$T $A --tag revA_full_35C_mixhigh --package full --h-plate 60 --mix 3e-3
