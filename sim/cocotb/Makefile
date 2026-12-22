# cocotb + Verilator testbenches for the NAND channel.
#   make                         nand_seq tests
#   make TOPLEVEL=lun_sched      scheduler tests
#   make TOPLEVEL=lun_sched_ampi independent plane reads (lun_sched, 4 planes)
#   make TOPLEVEL=nvme_ctrl      NVMe front-end tests
#   make TOPLEVEL=slice_top      end-to-end NVMe -> NAND slice
#   make TOPLEVEL=vec_filter     near-flash filter (S6 F1)
#   make TOPLEVEL=vec_fp8        FP8 KV quantize/dequantize (S6 F4)
#   make TOPLEVEL=vec_kvgather   KV-cache gather/scatter (S6 F3)
#   make TOPLEVEL=cxl_mem_ctrl   CXL.mem Type 3 back end, flash behind a DRAM page cache (S17)
#   ./run_all.sh                 everything
#   make WAVES=1                 also dump an FST waveform
#   COVERAGE=1 ./run_all.sh      full suite with line/toggle coverage (coverage_<top>.dat)
SIM ?= verilator
TOPLEVEL_LANG = verilog
VERILOG_SOURCES = $(PWD)/../../rtl/nand_ctrl/nand_seq.sv $(PWD)/../../rtl/nand_ctrl/lun_sched.sv \
                  $(PWD)/../../rtl/host_nvme/nvme_ctrl.sv $(PWD)/../../rtl/top/slice_top.sv \
                  $(PWD)/../../rtl/vec/vec_filter.sv $(PWD)/../../rtl/vec/vec_fp8.sv \
                  $(PWD)/../../rtl/vec/vec_kvgather.sv $(PWD)/../../rtl/cxl/cxl_mem_ctrl.sv
TOPLEVEL ?= nand_seq
# Testbench variants of one RTL top with different parameters:
#   make TOPLEVEL=lun_sched_ampi   lun_sched with 4 plane slots per die (independent plane reads)
TB := $(TOPLEVEL)
ifeq ($(TB),lun_sched_ampi)
override TOPLEVEL := lun_sched
EXTRA_ARGS += -GNPL=4
endif
MODULE ?= test_$(TB)
SIM_BUILD := sim_build_$(TB)
EXTRA_ARGS += --timing -Wno-fatal
# COVERAGE=1: Verilator line + toggle coverage; the sim writes coverage.dat; run_all.sh renames it coverage_<top>.dat
ifeq ($(COVERAGE),1)
SIM_BUILD := sim_build_cov_$(TB)
EXTRA_ARGS += --coverage-line --coverage-toggle
endif
ifeq ($(WAVES),1)
EXTRA_ARGS += --trace-fst --trace-structs
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
