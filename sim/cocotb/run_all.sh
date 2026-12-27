#!/bin/sh
# Run every testbench; exit non-zero if any test fails or a declared test did not run.
#   ./run_all.sh            full suite, 55 tests (~35 min, mostly the slice tests)
#   QUICK=1 ./run_all.sh    quick tier (~6 min): all unit tops, plus the short end-to-end slice tests
set -e
cd "$(dirname "$0")"
fail=0
SLICE_QUICK="write_read_32k_across_8_dies,overwrite_and_mixed,nvme_filter_end_to_end,nvme_kv_gather_end_to_end,nvme_kv_scatter_then_gather,feature_control_matrix,vendor_command_argument_errors"
[ -n "$COVERAGE" ] && export COVERAGE && rm -f coverage_*.dat
for top in nand_seq lun_sched lun_sched_ampi nvme_ctrl vec_filter vec_fp8 vec_kvgather cxl_mem_ctrl slice_top; do
  rm -f "$PWD/results_$top.xml"
  if [ -n "$QUICK" ] && [ "$top" = "slice_top" ]; then
    make TOPLEVEL=$top TESTCASE=$SLICE_QUICK COCOTB_RESULTS_FILE=results_$top.xml >/dev/null 2>&1 || true
    want=$(echo "$SLICE_QUICK" | tr ',' '\n' | grep -c .)
  else
    make TOPLEVEL=$top COCOTB_RESULTS_FILE=results_$top.xml >/dev/null 2>&1 || true
    want=$(grep -c "^@cocotb.test" test_$top.py)
  fi
  [ -n "$COVERAGE" ] && [ -f coverage.dat ] && mv coverage.dat coverage_$top.dat
  n=$(grep -c "<testcase" results_$top.xml 2>/dev/null || true)
  f=$(grep -c "<failure" results_$top.xml 2>/dev/null || true)
  echo "$top: $n tests, $f failures"
  [ "$f" = "0" ] && [ "$n" != "0" ] || fail=1
  [ "$n" = "$want" ] || { echo "  $top: expected $want tests, ran $n"; fail=1; }
done
for fw in ftl gc kvlog; do                                    # firmware host tests
  if make -s -C ../../fw/$fw test >/dev/null 2>&1; then echo "fw/$fw: pass"; else echo "fw/$fw: FAIL"; fail=1; fi
done
exit $fail
