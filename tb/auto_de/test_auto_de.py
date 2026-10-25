"""pytest wrapper: auto_de (stand-alone with uart_tx and baud_gen). fast = Verilator cells, smoke = Icarus (reduced), full = more cells.
Mutation check: marker `mutation`, see MUTANTS (one targeted cell, 12 MHz / 115200)."""

import os
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/baud_gen.v", "rtl/uart_tx.v", "rtl/auto_de.v"]
SOURCES = RTL_FILES + ["tb/auto_de/auto_de_top.v"]

FAST_CELLS = [(12_000_000, 115200), (12_000_000, 9600), (48_000_000, 38400), (100_000_000, 115200)]
SMOKE_CELLS = [(12_000_000, 115200)]
FULL_CELLS = [(12_000_000, 1200), (48_000_000, 115200), (100_000_000, 19200)]


def cell_id(cell):
    return f"{cell[0] // 1_000_000}MHz-{cell[1]}"


def _args(clk_hz, baud, mode, sources=SOURCES, extra_env=None):
    return dict(
        toplevel="auto_de_top",
        sources=sources,
        cocotb_module="tb_auto_de",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "BAUD": baud, "MODE": mode, **(extra_env or {})},
    )


def _run(sim, clk_hz, baud, mode, seed):
    run_cocotb(module="auto_de", sim=sim, tag=f"{cell_id((clk_hz, baud))}_{mode}", seed=seed, **_args(clk_hz, baud, mode))


@pytest.mark.parametrize("cell", FAST_CELLS, ids=cell_id)
def test_auto_de(cell, seed):
    _run("verilator", *cell, "fast", seed)


@pytest.mark.parametrize("cell", SMOKE_CELLS, ids=cell_id)
def test_auto_de_icarus_smoke(cell, seed):
    """Icarus is ~15x slower: cross-simulator check on a reduced workload."""
    _run("icarus", *cell, "smoke", seed)


@pytest.mark.full
@pytest.mark.parametrize("cell", FULL_CELLS, ids=cell_id)
def test_auto_de_matrix(cell, seed):
    _run("verilator", *cell, "full", seed)


RTL = "rtl/auto_de.v"


def _m(name, edits):
    return (name, RTL, edits)


# name, (old text in rtl/auto_de.v which must occur exactly once, replacement) or a list of such pairs
MUTANTS = [
    # lead
    _m("lead_plus_1", ("cnt      <= lead;", "cnt      <= lead + 8'd1;")),
    _m("lead_minus_1", ("cnt      <= lead;", "cnt      <= lead - 8'd1;")),
    _m("lead_ends_one_tick_early", ("if (cnt == 8'd1) lead_ok <= 1'b1;", "if (cnt == 8'd2) lead_ok <= 1'b1;")),
    _m("lead_ignored", ("lead_ok  <= (lead == 8'd0);", "lead_ok  <= 1'b1;")),
    _m("lead_counts_clocks", ("end else if (!lead_ok) begin                        // lead\n                if (tick16) begin",
                              "end else if (!lead_ok) begin                        // lead\n                if (1'b1) begin")),
    _m("lead_done_ignores_lead", ("assign lead_done = de_r & lead_ok & ~tail_run;", "assign lead_done = de_r & ~tail_run;")),
    _m("lead_counter_not_loaded", ("cnt      <= lead;", "cnt      <= cnt;")),
    _m("lead_counter_7_bit", ("cnt      <= lead;", "cnt      <= {1'b0, lead[6:0]};")),
    # tail
    _m("tail_plus_1", ("cnt      <= lat_tail;", "cnt      <= lat_tail + 8'd1;")),
    _m("tail_minus_1", ("cnt      <= lat_tail;", "cnt      <= lat_tail - 8'd1;")),
    _m("tail_ignored", ("if (lat_tail == 8'd0) begin", "if (1'b1) begin")),
    _m("tail_zero_runs_256_ticks", ("if (lat_tail == 8'd0) begin", "if (1'b0) begin")),
    _m("tail_counts_clocks", ("end else if (tick16) begin                          // tail", "end else if (1'b1) begin                          // tail")),
    _m("tail_not_latched", [("cnt      <= lat_tail;", "cnt      <= tail;"), ("if (lat_tail == 8'd0) begin", "if (tail == 8'd0) begin")]),
    _m("tail_counter_not_loaded", ("cnt      <= lat_tail;", "cnt      <= cnt;")),
    _m("tail_counter_7_bit", ("cnt      <= lat_tail;", "cnt      <= {1'b0, lat_tail[6:0]};")),
    # DE hold / release
    _m("de_drops_in_gaps_between_characters", ("if (!req && !busy) begin                        // the last character has ended",
                                                "if (!busy) begin                                   // the last character has ended")),
    _m("de_released_while_character_on_line", ("if (!req && !busy) begin                        // the last character has ended",
                                               "if (!req) begin                                    // the last character has ended")),
    _m("withdrawn_request_keeps_de", ("end else if (!req && !busy && !used) begin          // withdrawn before any character: off, no tail",
                                      "end else if (1'b0) begin          // withdrawn before any character: off, no tail")),
    _m("used_never_set", ("if (busy) used <= 1'b1;", "if (1'b0) used <= 1'b1;")),
    _m("rerequest_in_tail_ignored", ("if (req && tail_run) begin", "if (1'b0 && tail_run) begin")),
    _m("rerequest_in_tail_restarts_lead", ("tail_run <= 1'b0;\n                lat_tail <= tail;",
                                           "tail_run <= 1'b0;\n                lat_tail <= tail;\n                lead_ok  <= 1'b0;\n                cnt      <= lead;")),
    _m("de_rises_with_req_combinational", ("assign de_core   = de_r;", "assign de_core   = de_r | req;")),
    # reset
    _m("de_not_reset", ("de_r     <= 1'b0;\n            lead_ok  <= 1'b0;\n            used", "de_r     <= de_r;\n            lead_ok  <= 1'b0;\n            used")),
    _m("de_high_after_reset", ("de_r     <= 1'b0;\n            lead_ok  <= 1'b0;\n            used", "de_r     <= 1'b1;\n            lead_ok  <= 1'b0;\n            used")),
    # tail_run_not_reset is an EQUIVALENT mutant (tail_run is cleared when a request starts and lead_done is gated by de_r): no test can see it; documented in docs/auto_de.md.
]


@pytest.mark.mutation
def test_auto_de_mutants(seed):
    """Every mutant must make a cocotb test fail (tb/common/mutate.py): 12 MHz / 115200, Verilator."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("auto_de_mut", "verilator", tag, seed=seed, **_args(12_000_000, 115200, "fast", sources=sources,
                                                                           extra_env=mutation_env()))

    mutants = MUTANTS
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")      # development aid: comma-separated names
    if only:
        mutants = [m for m in MUTANTS if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    check_mutants(module="auto_de", files=RTL_FILES, mutants=mutants, run=run)
