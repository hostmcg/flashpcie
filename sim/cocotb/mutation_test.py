#!/usr/bin/env python3
"""Mutation spot-check: inject one bug at a time into a scratch copy of the RTL and run the owning testbench.
A mutant is 'killed' if at least one test fails. A surviving mutant points at a test gap.

    python3 mutation_test.py [--only ID,...] [--work /tmp/mut]   -> mutation_results.json + table on stdout
The repo's own rtl/ is never modified: each mutant runs in <work>/<id>/ (a copy of rtl/ and sim/cocotb/).
"""
import argparse
import json
import pathlib
import re
import shutil
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]

# id, file, exact text, replacement, top, testcases ('' = all tests of that top), what the bug models
MUTANTS = [
    ("M01", "rtl/nand_ctrl/nand_seq.sv", "3: u = '{U_CMD, 8'h30};  4: u = '{U_WAIT_RB, 8'h00};",
     "3: u = '{U_CMD, 8'h31};  4: u = '{U_WAIT_RB, 8'h00};", "nand_seq", "", "wrong READ confirm opcode (30h -> 31h)"),
    ("M02", "rtl/nand_ctrl/nand_seq.sv", "2: u = '{U_CMD, 8'hE0};", "2: u = '{U_CMD, 8'hE1};",
     "nand_seq", "", "wrong change-read-column confirm (E0h -> E1h)"),
    ("M03", "rtl/nand_ctrl/lun_sched.sv", "s_row <= plane1[sl] ? (row[sl] | (24'd1 << plane_shift)) : row[sl];",
     "s_row <= row[sl];", "lun_sched_ampi", "ampi_128", "plane-1 transfer addresses plane 0"),
    ("M04", "rtl/nand_ctrl/lun_sched.sv", "pwait[sl] <= t_poll >> 3;", "pwait[sl] <= 16'd0;",
     "lun_sched_ampi", "ampi_128", "status poll re-issued with no back-off (bus hog; perf bug)"),
    ("M05", "rtl/host_nvme/nvme_ctrl.sv", "if (cq_tail[q] == cq_size[q]) phase[q] <= ~phase[q];",
     "if (cq_tail[q] == cq_size[q]) phase[q] <= phase[q];", "nvme_ctrl", "", "CQ phase tag not inverted on wrap"),
    ("M06", "rtl/host_nvme/nvme_ctrl.sv", "else if (npages == 2) return prp2;", "else if (npages == 3) return prp2;",
     "nvme_ctrl", "", "PRP2 used as a data pointer for 3-page transfers"),
    ("M07", "rtl/vec/vec_filter.sv", "3'd3: return k <  lo;", "3'd3: return k <= lo;", "vec_filter", "",
     "LT predicate includes equality"),
    ("M08", "rtl/vec/vec_filter.sv", "3'd6: return k >= lo;", "3'd6: return k >  lo;", "vec_filter", "",
     "GE predicate drops equality"),
    ("M09", "rtl/vec/vec_fp8.sv", "if (e > 8 || (e == 8 && q == 64'd15)) return {s, 7'h7E};",
     "if (e > 9 || (e == 8 && q == 64'd15)) return {s, 7'h7E};", "vec_fp8", "", "E4M3 saturation threshold off by one exponent"),
    ("M10", "rtl/vec/vec_fp8.sv", "if (e > emax) return bf ? {s, 15'h7F7F} : {s, 15'h7BFF};",
     "if (e >= emax) return bf ? {s, 15'h7F7F} : {s, 15'h7BFF};", "vec_fp8", "", "dequantize saturates one binade early"),
    ("M11", "rtl/vec/vec_kvgather.sv", "tag_page[ftag] <= issued[$clog2(TBL)-1:0];",
     "tag_page[ftag] <= issued[$clog2(TBL)-1:0] ^ 1'b1;", "vec_kvgather", "", "tag carries the wrong page index"),
    ("M12", "rtl/vec/vec_kvgather.sv", "for (int t = MAXOUT - 1; t >= 0; t--) if (!tag_busy[t])",
     "for (int t = MAXOUT - 1; t >= 1; t--) if (!tag_busy[t])", "vec_kvgather", "", "tag 0 never used (perf only)"),
    ("M13", "rtl/top/slice_top.sv", "automatic logic still = l2v[a] && l2d[a] == d && l2r[a] == gsrc[d];",
     "automatic logic still = l2v[a] && l2d[a] == d;", "slice_top", "gc_copy_erase_reuse",
     "GC race check ignores the row: a host overwrite during GC copy is lost"),
    ("M14", "rtl/top/slice_top.sv", "map_old_valid <= l2v[a]; map_old_die <= l2d[a]; map_old_row <= l2r[a];",
     "map_old_valid <= 1'b0; map_old_die <= l2d[a]; map_old_row <= l2r[a];", "slice_top",
     "overwrite_and_mixed", "overwrite does not invalidate the old copy for GC"),
    # added with the V1 coverage-closure tests: each new test must fail on the bug it targets
    ("M15", "rtl/host_nvme/nvme_ctrl.sv", "else if (!sqe[11][0])            status <= ST_BAD_FIELD;   // physically contiguous only",
     "else if (1'b0)                   status <= ST_BAD_FIELD;   // physically contiguous only", "nvme_ctrl",
     "admin_argument_errors_and_registers", "Create I/O CQ accepts a non-contiguous queue"),
    ("M16", "rtl/host_nvme/nvme_ctrl.sv", "else if (slba[1:0] != 2'd0)                    status <= ST_BAD_FIELD;  // table dword-aligned",
     "else if (1'b0)                                status <= ST_BAD_FIELD;  // table dword-aligned", "slice_top",
     "vendor_command_argument_errors", "KV gather/scatter accept a misaligned block table"),
    ("M17", "rtl/host_nvme/nvme_ctrl.sv", "else if (sqe[13][2:0] == 3'd0)                 status <= ST_BAD_FIELD;  // no predicate\n                else if (slba + {48'd0, nlb} >= 64'(STORE_BLOCKS)) status <= ST_LBA_RANGE;",
     "else if (sqe[13][2:0] == 3'd0)                 status <= ST_BAD_FIELD;  // no predicate\n                else if (1'b0) status <= ST_LBA_RANGE;", "slice_top",
     "vendor_command_argument_errors", "FILTER reads past the end of the namespace"),
    ("M18", "rtl/host_nvme/nvme_ctrl.sv", "E_FETCH_REQ: if (dma_rd_ready) begin dma_rd_valid <= 1'b0; est <= E_FETCH; end",
     "E_FETCH_REQ: begin dma_rd_valid <= 1'b0; est <= E_FETCH; end", "nvme_ctrl", "dma_backpressure_io",
     "SQ fetch ignores DMA ready: the request is dropped under backpressure"),
]


def run(mid, work):
    m = next(x for x in MUTANTS if x[0] == mid)
    _, rel, old, new, top, cases, what = m
    d = work / mid
    if d.exists():
        shutil.rmtree(d)
    (d / "sim").mkdir(parents=True)
    shutil.copytree(ROOT / "rtl", d / "rtl")
    shutil.copytree(ROOT / "sim/cocotb", d / "sim/cocotb",
                    ignore=shutil.ignore_patterns("sim_build*", "*.dat", "results*.xml", "__pycache__", "*.fst"))
    for sub in ("fw",):
        shutil.copytree(ROOT / sub, d / sub, ignore=shutil.ignore_patterns("*.o"))
    f = d / rel
    s = f.read_text()
    if s.count(old) != 1:
        return dict(id=mid, top=top, what=what, status="NOT APPLIED", detail=f"pattern found {s.count(old)} times")
    f.write_text(s.replace(old, new))
    cmd = ["make", f"TOPLEVEL={top}", f"COCOTB_RESULTS_FILE=results_mut.xml"]
    if cases:
        cmd.append(f"TESTCASE={cases}")
    t0 = time.time()
    p = subprocess.run(cmd, cwd=d / "sim/cocotb", capture_output=True, text=True)
    xml = d / "sim/cocotb/results_mut.xml"
    x = xml.read_text() if xml.exists() else ""
    n, nf = x.count("<testcase"), x.count("<failure")
    if n == 0:
        status = "BUILD/RUN ERROR"
    else:
        status = "killed" if nf else "SURVIVED"
    failed = re.findall(r'<testcase name="([^"]+)"[^>]*>\s*<failure', x)
    return dict(id=mid, top=top, what=what, status=status, tests=n, failures=nf, failed=failed,
                seconds=round(time.time() - t0), detail=p.stdout[-400:] if status == "BUILD/RUN ERROR" else "")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--work", default="/tmp/mut")
    a = ap.parse_args()
    ids = a.only.split(",") if a.only else [m[0] for m in MUTANTS]
    work = pathlib.Path(a.work)
    out = pathlib.Path(__file__).with_name("mutation_results.json")
    res = json.loads(out.read_text()) if out.exists() else {}
    for mid in ids:
        r = run(mid, work)
        res[mid] = r
        out.write_text(json.dumps(res, indent=1))
        print(f"{r['id']} {r['top']:15s} {r['status']:15s} {r.get('failures', '-')}/{r.get('tests', '-')} "
              f"{r.get('seconds', '-')}s  {r['what']}", flush=True)
