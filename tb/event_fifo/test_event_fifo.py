"""pytest wrapper: event_fifo (stand-alone, evf_top.v). fast = Verilator, smoke = Icarus (fewer cycles). Mutation check: marker `mutation`, see MUTANTS."""

import os
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/event_fifo.v"]
SOURCES = RTL_FILES + ["tb/event_fifo/evf_top.v"]


def _args(mode, sources=SOURCES, extra_env=None):
    return dict(
        toplevel="evf_top",
        sources=sources,
        cocotb_module="tb_event_fifo",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(100_000_000)},
        env={"MODE": mode, **(extra_env or {})},
    )


def test_event_fifo(seed):
    run_cocotb(module="event_fifo", sim="verilator", tag="fast", seed=seed, **_args("fast"))


def test_event_fifo_icarus_smoke(seed):
    """Icarus is ~15x slower: cross-simulator check with fewer cycles."""
    run_cocotb(module="event_fifo", sim="icarus", tag="smoke", seed=seed, **_args("smoke"))


RTL = "rtl/event_fifo.v"


def _m(name, old, new):
    return (name, RTL, (old, new))


# name, (old text in rtl/event_fifo.v which must occur exactly once, replacement)
MUTANTS = [
    # full / capacity
    _m("full_at_255", "wire        full     = cnt[8];", "wire        full     = (cnt >= 9'd255);"),
    _m("never_full", "wire        full     = cnt[8];", "wire        full     = 1'b0;"),
    # OVERFLOW marker
    _m("marker_written_while_full", "wire        mark     = ovf_pend & ~full;", "wire        mark     = ovf_pend;"),
    _m("marker_only_when_empty", "wire        mark     = ovf_pend & ~full;", "wire        mark     = ovf_pend & ~ne;"),
    _m("marker_type_wrong", "TYPE_OVERFLOW = 4'd4;", "TYPE_OVERFLOW = 4'd5;"),
    _m("marker_saturated_flag_missing", "{TYPE_OVERFLOW, 7'd0, sat, drop_run, ts}", "{TYPE_OVERFLOW, 7'd0, 1'b0, drop_run, ts}"),
    _m("marker_saturated_flag_in_bit1", "{TYPE_OVERFLOW, 7'd0, sat, drop_run, ts}", "{TYPE_OVERFLOW, 6'd0, sat, 1'b0, drop_run, ts}"),
    _m("marker_count_off_by_one", "{TYPE_OVERFLOW, 7'd0, sat, drop_run, ts}", "{TYPE_OVERFLOW, 7'd0, sat, drop_run - 12'd1, ts}"),
    _m("marker_timestamp_zero", "{TYPE_OVERFLOW, 7'd0, sat, drop_run, ts}", "{TYPE_OVERFLOW, 7'd0, sat, drop_run, 40'd0}"),
    _m("marker_not_stored", "wire [63:0] din      = mark ? marker : pw;", "wire [63:0] din      = pw;"),
    _m("event_overtakes_marker", "wire        wr_ev    = pv & ~ovf_pend & ~full;", "wire        wr_ev    = pv & ~full;"),
    _m("collision_event_not_counted", "drop_run <= drop_ev ? 12'd1 : 12'd0;", "drop_run <= 12'd0;"),
    _m("marker_keeps_saturated_flag", "                sat      <= 1'b0;\n            end else if (drop_ev) begin", "            end else if (drop_ev) begin"),
    # counting
    _m("hole_drops_not_counted", "wire        drop_ev  = pv & ~wr_ev;", "wire        drop_ev  = pv & ~wr_ev & ~ovf_pend;"),
    _m("drop_run_wraps",
       "                if (drop_run != 12'hFFF) drop_run <= drop_run + 12'd1;\n                else                     sat      <= 1'b1;",
       "                drop_run <= drop_run + 12'd1;"),
    _m("saturated_flag_never_set", "else                     sat      <= 1'b1;", "else                     sat      <= 1'b0;"),
    _m("drop_run_saturates_at_4094", "if (drop_run != 12'hFFF) drop_run", "if (drop_run != 12'hFFE) drop_run"),
    _m("drop_count_wraps", "else if (drop_ev && drop_count != 16'hFFFF)  drop_count", "else if (drop_ev)  drop_count"),
    _m("drop_count_saturates_at_65534", "drop_count != 16'hFFFF", "drop_count != 16'hFFFE"),
    _m("drop_clr_ignored", "if (drop_clr)                                drop_count <= 16'd0;", "if (1'b0)                                drop_count <= 16'd0;"),
    _m("drop_clr_loses_to_drop",
       "            if (drop_clr)                                drop_count <= 16'd0;\n            else if (drop_ev && drop_count != 16'hFFFF)  drop_count <= drop_count + 16'd1;",
       "            if (drop_ev && drop_count != 16'hFFFF)  drop_count <= drop_count + 16'd1;\n            else if (drop_clr)                      drop_count <= 16'd0;"),
    _m("dropped_pulse_missing", "dropped <= drop_ev;", "dropped <= 1'b0;"),
    _m("dropped_pulse_for_marker", "dropped <= drop_ev;", "dropped <= drop_ev | mark;"),
    # pointers, counts, flags
    _m("pop_on_empty_moves_pointers", "wire        pop_ok   = pop & ne;", "wire        pop_ok   = pop;"),
    _m("pop_on_empty_moves_read_pointer", "if (pop_ok) rp <= rp + 8'd1;", "if (pop) rp <= rp + 8'd1;"),
    _m("read_pointer_not_advanced", "if (pop_ok) rp <= rp + 8'd1;", "if (1'b0) rp <= rp + 8'd1;"),
    _m("marker_does_not_advance_write_pointer", "if (wr)     wp <= wp + 8'd1;", "if (wr_ev)  wp <= wp + 8'd1;"),
    _m("count_ignores_pop", "cnt <= cnt + {8'd0, wr} - {8'd0, pop_ok};", "cnt <= cnt + {8'd0, wr};"),
    _m("count_ignores_marker", "cnt <= cnt + {8'd0, wr} - {8'd0, pop_ok};", "cnt <= cnt + {8'd0, wr_ev} - {8'd0, pop_ok};"),
    _m("nonempty_stays_after_last_pop", "(cnt[0] & ~pop_ok);", "cnt[0];"),
    _m("nonempty_misses_first_write", "ne       <= wr | (cnt[8:1] != 8'd0)", "ne       <= (cnt[8:1] != 8'd0)"),
    _m("nonempty_not_delayed", "nonempty <= ne;", "nonempty <= wr | (cnt[8:1] != 8'd0) | (cnt[0] & ~pop_ok);"),
    _m("head_reads_write_address", "head_r <= mem[rp];", "head_r <= mem[wp];"),
    _m("push_register_stuck", "pw <= in_word;", "pw <= pw;"),
    _m("push_valid_stuck", "pv <= in_v;", "pv <= 1'b0;"),
    # reset
    _m("write_pointer_not_reset", "wp <= 8'd0;  rp <= 8'd0;", "wp <= wp;  rp <= 8'd0;"),
    _m("read_pointer_not_reset", "wp <= 8'd0;  rp <= 8'd0;", "wp <= 8'd0;  rp <= rp;"),
    _m("count_not_reset", "cnt <= 9'd0;  ne <= 1'b0;", "cnt <= cnt;  ne <= 1'b0;"),
    _m("nonempty_flag_not_reset", "ne <= 1'b0;  nonempty <= 1'b0;", "ne <= ne;  nonempty <= nonempty;"),
    _m("hole_not_reset", "drop_run <= 12'd0;  sat <= 1'b0;\n            dropped", "drop_run <= drop_run;  sat <= 1'b0;\n            dropped"),
    _m("saturated_not_reset", "drop_run <= 12'd0;  sat <= 1'b0;\n            dropped", "drop_run <= 12'd0;  sat <= sat;\n            dropped"),
    _m("drop_count_not_reset", "dropped <= 1'b0;  drop_count <= 16'd0;\n        end else begin", "dropped <= 1'b0;\n        end else begin"),
]


@pytest.mark.mutation
def test_event_fifo_mutants(seed):
    """Every mutant must make a cocotb test fail (tb/common/mutate.py): Verilator, 100 MHz."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("event_fifo_mut", "verilator", tag, seed=seed, **_args("fast", sources=sources, extra_env=mutation_env()))

    mutants = MUTANTS
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")      # development aid: comma-separated names
    if only:
        mutants = [m for m in MUTANTS if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    check_mutants(module="event_fifo", files=RTL_FILES, mutants=mutants, run=run, workers=6)
