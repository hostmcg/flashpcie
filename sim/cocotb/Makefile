# cocotb + Verilator testbenches for the NAND channel.
#   make                         nand_seq tests
#   make TOPLEVEL=lun_sched      scheduler tests
#   make TOPLEVEL=nvme_ctrl      NVMe front-end tests
#   make TOPLEVEL=slice_top      end-to-end NVMe -> NAND slice
#   make TOPLEVEL=vec_filter     near-flash filter (S6 F1)
#   ./run_all.sh                 everything
#   make WAVES=1                 also dump an FST waveform
SIM ?= verilator
TOPLEVEL_LANG = verilog
VERILOG_SOURCES = $(PWD)/../../rtl/nand_ctrl/nand_seq.sv $(PWD)/../../rtl/nand_ctrl/lun_sched.sv \
                  $(PWD)/../../rtl/host_nvme/nvme_ctrl.sv $(PWD)/../../rtl/top/slice_top.sv \
                  $(PWD)/../../rtl/vec/vec_filter.sv
TOPLEVEL ?= nand_seq
MODULE ?= test_$(TOPLEVEL)
SIM_BUILD = sim_build_$(TOPLEVEL)
EXTRA_ARGS += --timing -Wno-fatal
ifeq ($(WAVES),1)
EXTRA_ARGS += --trace-fst --trace-structs
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
