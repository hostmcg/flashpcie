#!/bin/bash
# Run every ngspice deck in decks/; logs in results/. Manish Gajjar and Claude, 2026-12-18.
cd "$(dirname "$0")/decks" || exit 1
mkdir -p ../results; : > ../results/timing.txt
run() { s=$(date +%s.%N); ngspice -b "$1.cir" > "../results/$1.log" 2>&1; e=$?; \
        printf "%-24s exit=%d %6.1fs\n" "$1" $e "$(echo "$(date +%s.%N) - $s" | bc)" >> ../results/timing.txt; }
export -f run
ls *.cir | sed 's/\.cir$//' | xargs -P 2 -I{} bash -c 'run {}'
cat ../results/timing.txt
