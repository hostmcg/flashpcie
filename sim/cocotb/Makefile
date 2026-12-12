# cocotb + Verilator testbench for the NAND channel sequencer.
#   make            run all tests
#   make WAVES=1    also dump an FST waveform
SIM ?= verilator
TOPLEVEL_LANG = verilog
VERILOG_SOURCES = $(PWD)/../../rtl/nand_ctrl/nand_seq.sv
TOPLEVEL = nand_seq
MODULE = test_nand_seq
EXTRA_ARGS += --timing -Wno-fatal
ifeq ($(WAVES),1)
EXTRA_ARGS += --trace-fst --trace-structs
endif

include $(shell cocotb-config --makefiles)/Makefile.sim
