# RTUtap — simulation / lint / synthesis entry points. Run inside WSL Ubuntu
# (from Windows: scripts/wsl-make.ps1 <target>). Build output goes to $(CACHE), never /mnt/d.
#
#   make check            toolchain versions
#   make lint             verilator --lint-only -Wall on every rtl/*.v (+ the self-test DUT) and the DE-pin proof (prove-de)
#   make prove-de         Yosys SAT proof: the DE pin is 0 and the TXD pin 1 for every internal state unless the effective mode is ADAPTER (tx_path, rtutap_core), and the mode_ctrl update rule
#   make test             fast everyday set: test-rtl + test-host (RTL tests marked `full` or `mutation` are skipped)
#   make mutate           mutation checks (RTL damaged on purpose, the tests must fail on every mutant), all modules
#   make test-ci          the reduced RTL subset of the CI gate (docs/ci.md); JOBS=2 for a 2-core runner
#   make test-full        everything: fast set + volume runs + full matrix + make mutate (run at every phase gate)
#   make test-<module>    fast set of one module, e.g. make test-uart_rx (planned modules without a testbench are skipped)
#   make mutate-<module>  mutation checks of one module, e.g. make mutate-crc16_modbus
#   make synth            Yosys generic LUT4 estimate per rtl module (rtutap_core: warn >1000, fail >1500)
#   make waves-<module>   open the newest waveform in GTKWave (runs the test with WAVES=1 if there is none)
#
# Repeat a failing random run with RTUTAP_SEED=<n> make test.

SHELL := /bin/bash
.DEFAULT_GOAL := help

VENV  ?= $(HOME)/.venvs/rtutap
CACHE ?= $(HOME)/.cache/rtutap
export RTUTAP_CACHE := $(CACHE)
export PYTHONDONTWRITEBYTECODE := 1

ifneq ($(wildcard $(VENV)/bin/python),)
export PATH := $(VENV)/bin:$(PATH)
PY := $(VENV)/bin/python
else
PY := python3
endif

# Modules named in docs/SPEC.md section 3. A planned module without tb/<module>/ is skipped, an unknown name is an error.
PLANNED  := baud_gen uart_rx uart_tx crc16_modbus timestamp frame_detector auto_de tx_path event_fifo regs rtutap_core
RTL_SRC  := $(wildcard rtl/*.v)
RTL_MODS := $(patsubst rtl/%.v,%,$(RTL_SRC))
# tb/platform/platform_top.v needs the AG32 wrapper and the vendor bridge (platform/ag32/rtutap_sniff/logic): linted below with the warnings of the unmodified vendor ahb2apb.v and of the idle template ports of the wrapper waived
LINT_SRC := $(RTL_SRC) $(filter-out tb/platform/platform_top.v,$(wildcard tb/*/*.v))

export WAVES

# pytest-xdist (if installed): every test cell has its own sim build dir (tag), so cells run in parallel safely.
# Parallelism is capped by memory, not only by cores: a Verilator build (g++) needs several hundred MB and WSL has ~7.5 GB
# (an unlimited `-n auto` on 12 cores was suspected when the WSL VM stopped during `make test-full`, perhaps a power loss).
# Measured: ~100 MB per test worker (peak 1.4 GB with 6), ~300 MB per Verilator build (peak 3.7 GB with 12 builds).
# JOBS = test workers, MUT_JOBS = modules whose mutation checks run at the same time (each runs RTUTAP_MUT_WORKERS mutants in
# parallel, default 4; frame_detector asks for 6).
JOBS     ?= 10
MUT_JOBS ?= 3
XDIST     := $(shell $(PY) -c 'import xdist' 2>/dev/null && echo "-n $(JOBS)")
MUT_XDIST := $(shell $(PY) -c 'import xdist' 2>/dev/null && echo "-n $(MUT_JOBS)")

.PHONY: help check lint prove-de test test-ci test-full test-rtl test-host mutate synth clean

help:
	@sed -n '2,15p' Makefile | sed 's/^# \{0,1\}//'

check:
	@bash scripts/check_toolchain.sh

lint:
	@fail=0; \
	for f in $(LINT_SRC); do \
	  m=$$(basename $$f .v); echo "lint $$m"; \
	  verilator --lint-only -Wall --timing -y rtl --top-module $$m $$f || fail=1; \
	done; \
	echo "lint platform_top"; verilator --lint-only -Wall --timing -Wno-WIDTHEXPAND -Wno-CASEINCOMPLETE -Wno-TIMESCALEMOD -Wno-UNUSEDSIGNAL -Wno-UNDRIVEN -y rtl -y platform/ag32/rtutap_sniff/logic --top-module platform_top tb/platform/platform_top.v || fail=1; 	if [ $$fail = 0 ]; then echo "lint: OK ($(words $(LINT_SRC)) files + platform_top)"; else echo "lint: FAILED"; exit 1; fi
	@$(MAKE) --no-print-directory prove-de

# The pin gate of tx_path (scripts/prove_de.sh). `make test` also runs it (tb/tx_path/test_tx_path.py::test_prove_de); the mutants of the
# gate are checked by `make mutate-tx_path`.
prove-de:
	@bash scripts/prove_de.sh
	@bash scripts/prove_de.sh core
	@bash scripts/prove_de.sh mode

test: test-rtl test-host

test-rtl:
	cd tb && $(PY) -m pytest -q -p no:cacheprovider $(XDIST) -m "not full and not mutation"

# Reduced RTL subset of the CI gate (docs/ci.md, subset defined in tb/conftest.py): no full matrix, no volume tests, no mutation checks. `JOBS=2 make test-ci` on a 2-core runner.
test-ci:
	cd tb && RTUTAP_CI=1 $(PY) -m pytest -q -p no:cacheprovider $(XDIST) -m "not full and not mutation"

test-full: test-host prove-de
	cd tb && RTUTAP_FULL=1 $(PY) -m pytest -q -p no:cacheprovider $(XDIST) -m "not mutation"
	$(MAKE) --no-print-directory mutate

# Mutation checks live in tests marked `mutation` (one per module, tb/<module>/test_<module>.py).
mutate:
	cd tb && $(PY) -m pytest -q -p no:cacheprovider $(MUT_XDIST) -m mutation

mutate-%:
	@if [ -d tb/$* ]; then cd tb && $(PY) -m pytest -q -p no:cacheprovider $(MUT_XDIST) -m mutation $*; \
	else echo "mutate-$*: no tb/$*"; exit 2; fi

test-host:
	cd host && $(PY) -m pytest -q -p no:cacheprovider

test-%:
	@if [ -d tb/$* ]; then cd tb && $(PY) -m pytest -q -p no:cacheprovider $(XDIST) -m "not full and not mutation" $*; \
	elif echo " $(PLANNED) " | grep -q " $* "; then echo "test-$*: skipped (planned, no testbench yet)"; \
	else echo "test-$*: unknown module (no tb/$*, not in PLANNED)"; exit 2; fi

synth:
	@bash scripts/synth_report.sh $(CACHE)/synth $(RTL_MODS)

waves-%:
	@pick() { ls -t $(CACHE)/sim/$*/*/*.fst $(CACHE)/sim/$*/*/*.vcd 2>/dev/null | sed -n 1p; }; \
	f=$$(pick); \
	if [ -z "$$f" ]; then echo "no waveform for $* yet: running test-$* with WAVES=1"; $(MAKE) --no-print-directory test-$* WAVES=1 && f=$$(pick); fi; \
	if [ -z "$$f" ]; then echo "waves-$*: no waveform produced"; exit 1; fi; \
	echo "gtkwave $$f"; gtkwave "$$f"

clean:
	rm -rf $(CACHE)/sim $(CACHE)/synth
