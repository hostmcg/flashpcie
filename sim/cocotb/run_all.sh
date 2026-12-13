#!/bin/sh
# Run every testbench; exit non-zero if any test fails.
set -e
cd "$(dirname "$0")"
fail=0
for top in nand_seq lun_sched nvme_ctrl vec_filter vec_fp8 vec_kvgather slice_top; do
  make TOPLEVEL=$top COCOTB_RESULTS_FILE=results_$top.xml >/dev/null 2>&1 || true
  n=$(grep -c "<testcase" results_$top.xml || true)
  f=$(grep -c "<failure" results_$top.xml || true)
  want=$(grep -c "^@cocotb.test" test_$top.py)
  echo "$top: $n tests, $f failures"
  [ "$f" = "0" ] && [ "$n" != "0" ] || fail=1
  [ "$n" = "$want" ] || { echo "  $top: expected $want tests, ran $n"; fail=1; }
done
exit $fail
