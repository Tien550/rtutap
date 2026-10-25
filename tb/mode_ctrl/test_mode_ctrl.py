"""pytest wrapper: mode_ctrl (stand-alone, mode_ctrl_top.v). fast = Verilator (prescaler of 15 clocks, 13 ticks = 195 clocks), smoke = Icarus (6 ticks, shorter random run), full = the real 100 MHz / 20 ms cell (14 bits, 123 ticks).
Mutation check: marker `mutation`, see MUTANTS. Also the SAT checks of the mode_ctrl update rule (scripts/prove_de.sh mode)."""

import os
import subprocess
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import REPO, run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/mode_ctrl.v"]
SOURCES = RTL_FILES + ["tb/mode_ctrl/mode_ctrl_top.v"]
CLK_HZ = 100_000_000


def _args(preb, debt, mode, sources=SOURCES, extra_env=None, only=None):
    return dict(
        toplevel="mode_ctrl_top",
        sources=sources,
        cocotb_module="tb_mode_ctrl",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(CLK_HZ), "CLK_HZ": CLK_HZ, "PRE_BITS": preb, "DEB_TICKS": debt},
        env={"PREB": preb, "DEBT": debt, "MODE": mode, **({"COCOTB_TEST_FILTER": only} if only else {}), **(extra_env or {})},
    )


def test_mode_ctrl(seed):
    run_cocotb(module="mode_ctrl", sim="verilator", tag="fast", seed=seed, **_args(4, 13, "fast"))


def test_mode_ctrl_icarus_smoke(seed):
    """Icarus is ~15x slower: cross-simulator check with a shorter debounce time and random run."""
    run_cocotb(module="mode_ctrl", sim="icarus", tag="smoke", seed=seed, **_args(4, 6, "smoke"))


@pytest.mark.full
def test_mode_ctrl_real_clock(seed):
    """100 MHz, 14-bit prescaler, 123 ticks: the length of the debounce (20.0 .. 20.2 ms)."""
    run_cocotb(module="mode_ctrl", sim="verilator", tag="real", seed=seed, **_args(14, 123, "real", only="real_clock_20ms"))


def test_prove_mode_update_rule():
    """P2 (scripts/prove_de.sh mode, Yosys SAT, every state): the applied mode can become ADAPTER only if it already is, or the debounced desired mode is ADAPTER;
    desired mode ADAPTER only from the switch position 01 or (00 and CTRL.mode ADAPTER)."""
    r = subprocess.run(["bash", "scripts/prove_de.sh", "mode"], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


RTL = "rtl/mode_ctrl.v"
MUT_PREB, MUT_DEBT = 4, 7


def _m(name, old, new):
    return (name, RTL, (old, new))


MUTANTS = [
    # decode table
    _m("decode_adapter_row_loopback", "2'b01:   decode = M_ADAPTER;", "2'b01:   decode = M_LOOPBACK;"),
    _m("decode_loopback_row_adapter", "2'b10:   decode = M_LOOPBACK;", "2'b10:   decode = M_ADAPTER;"),
    _m("decode_sniff_row_loopback", "2'b11:   decode = M_SNIFF;", "2'b11:   decode = M_LOOPBACK;"),
    _m("decode_sniff_row_follows_ctrl", "2'b11:   decode = M_SNIFF;", "2'b11:   decode = cm;"),
    _m("decode_adapter_row_follows_ctrl", "2'b01:   decode = M_ADAPTER;", "2'b01:   decode = cm;"),
    _m("decode_software_row_sniff", "default: decode = cm;", "default: decode = M_SNIFF;"),
    _m("reserved_ctrl_mode_not_sniff", "wire [1:0] ctrl_n = (ctrl_mode == 2'b11) ? M_SNIFF : ctrl_mode;", "wire [1:0] ctrl_n = ctrl_mode;"),
    # synchronizer / debounce
    _m("pins_swapped", "s1 <= sw_pins;", "s1 <= {sw_pins[0], sw_pins[1]};"),
    _m("sync_stage_missing", "s2 <= s1;", "s2 <= sw_pins;"),
    _m("prev_stage_wrong", "s3 <= s2;", "s3 <= s1;"),
    _m("debounce_one_tick_short", "if (cnt == DEB_LAST) begin", "if (cnt == DEB_LAST - 1'b1) begin"),
    _m("debounce_one_tick_long", "if (cnt == DEB_LAST) begin", "if (cnt == DEB_LAST + 1'b1) begin"),
    _m("debounce_not_restarted_by_glitch", "if (s2 != s3)             cnt <= {SW{1'b0}};", "if (1'b0)                 cnt <= {SW{1'b0}};"),
    _m("debounce_never_accepts", "else if (s2 != sw_db && tick) begin", "else if (s2 == sw_db && tick) begin"),
    _m("debounce_counts_without_tick", "else if (s2 != sw_db && tick) begin", "else if (s2 != sw_db) begin"),
    _m("tick_never", "wire                tick = (lfsr == {PRE_BITS{1'b0}});", "wire                tick = 1'b0;"),
    _m("tick_always", "wire                tick = (lfsr == {PRE_BITS{1'b0}});", "wire                tick = 1'b1;"),
    _m("prescaler_stuck", "lfsr <= {lfsr[PRE_BITS-2:0], fb};", "lfsr <= lfsr;"),
    _m("prescaler_xor_instead_of_xnor", "wire                fb   = ~(^(lfsr & TAPS[PRE_BITS-1:0]));", "wire                fb   = (^(lfsr & TAPS[PRE_BITS-1:0]));"),
    _m("prescaler_wrong_tap", "4:       taps = 16'b0000_0000_0000_1100;", "4:       taps = 16'b0000_0000_0000_1010;"),
    _m("sw_db_takes_s1", "begin sw_db <= s2;", "begin sw_db <= s1;"),
    _m("prescaler_not_reset", "lfsr <= {PRE_BITS{1'b0}};  cnt <= {SW{1'b0}};", "cnt <= {SW{1'b0}};"),
    # reset values
    _m("sw_db_reset_software", "sw_db <= 2'b11;  mode_applied <= M_SNIFF;", "sw_db <= 2'b00;  mode_applied <= M_SNIFF;"),
    _m("applied_not_reset", "sw_db <= 2'b11;  mode_applied <= M_SNIFF;", "sw_db <= 2'b11;  mode_applied <= mode_applied;"),
    _m("sync_regs_reset_low", "s1 <= 2'b11;  s2 <= 2'b11;  s3 <= 2'b11;", "s1 <= 2'b00;  s2 <= 2'b00;  s3 <= 2'b00;"),
    _m("button_reset_pressed", "b1 <= 1'b1;  b2 <= 1'b1;", "b1 <= 1'b0;  b2 <= 1'b0;"),
    # slow in
    _m("enter_without_fast_agree", "if (fast_stable && desired_fast == M_ADAPTER) applied_n = M_ADAPTER;", "applied_n = M_ADAPTER;"),
    _m("enter_by_fast_value", "end else if (desired_db == M_ADAPTER) begin", "end else if (desired_fast == M_ADAPTER) begin"),
    # fast out / quiesce
    _m("quiesce_skipped", "wire       leave_now     = want_out_fast && (tx_idle || want_out_db);", "wire       leave_now     = want_out_fast;"),
    _m("quiesce_never_times_out", "(tx_idle || want_out_db)", "(tx_idle)"),
    _m("quiesce_tx_idle_inverted", "(tx_idle || want_out_db)", "(!tx_idle || want_out_db)"),
    _m("abort_missing", "assign abort_req   = abort_q;", "assign abort_req   = 1'b0;"),
    _m("abort_always_in_adapter", "assign abort_req   = abort_q;", "assign abort_req   = (mode_applied == M_ADAPTER);"),
    _m("abort_not_registered", "assign abort_req   = abort_q;", "assign abort_req   = want_out_fast;"),
    _m("abort_register_from_wrong_term", "abort_q <= want_out_fast;", "abort_q <= leave_now;"),
    _m("abort_register_not_reset", "mode_applied <= M_SNIFF;  abort_q <= 1'b0;", "mode_applied <= M_SNIFF;"),
    _m("fast_out_debounced", "(mode_applied == M_ADAPTER) && fast_stable && (desired_fast != M_ADAPTER);", "(mode_applied == M_ADAPTER) && fast_stable && (desired_db != M_ADAPTER);"),
    _m("fast_stable_missing", "&& fast_stable && (desired_fast != M_ADAPTER);", "&& (desired_fast != M_ADAPTER);"),
    _m("leave_target_loopback", "applied_n = want_out_db ? desired_db : M_SNIFF;", "applied_n = want_out_db ? desired_db : M_LOOPBACK;"),
    _m("software_leave_branch_missing", "else if (!want_out_fast && want_out_db) applied_n = desired_db;", ";"),
    _m("applied_never_updates", "mode_applied <= applied_n;", "mode_applied <= mode_applied;"),
    # status helpers
    _m("pending_debounce_term_missing", "assign pending     = (mode_applied != desired_db) | (s2 != sw_db);", "assign pending     = (mode_applied != desired_db);"),
    _m("pending_applied_term_missing", "assign pending     = (mode_applied != desired_db) | (s2 != sw_db);", "assign pending     = (s2 != sw_db);"),
    _m("button_inverted", "assign btn_pressed = ~b2;", "assign btn_pressed = b2;"),
    _m("button_not_synchronized", "b2 <= b1;", "b2 <= btn_pin;"),
]


@pytest.mark.mutation
def test_mode_ctrl_mutants(seed):
    """Every mutant must make a cocotb test fail (tb/common/mutate.py): Verilator, 4-bit prescaler, 7 ticks."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("mode_ctrl_mut", "verilator", tag, seed=seed, **_args(MUT_PREB, MUT_DEBT, "fast", sources=sources, extra_env=mutation_env()))

    mutants = MUTANTS
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")
    if only:
        mutants = [m for m in MUTANTS if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    check_mutants(module="mode_ctrl", files=RTL_FILES, mutants=mutants, run=run, workers=6)
