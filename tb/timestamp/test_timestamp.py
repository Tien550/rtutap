"""pytest wrapper: timestamp. Cells: PROFILE=main at several CLK_HZ incl. non-multiples of 1 MHz (Verilator), PROFILE=small
(1 MHz, TS_W=2: epoch and pending-event behaviour), plus an Icarus cross-check of both. No UART, no baud matrix."""

from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL = "rtl/timestamp.v"
SOURCES = [RTL, "tb/timestamp/timestamp_top.v"]

MAIN_INIT = (1 << 40) - 5       # five ticks to the first wrap, all 40 bits carry
# CLK_HZ cells of the main profile: the SPEC clocks, two non-multiples of 1 MHz with a small period (12.288 MHz = 125/1536,
# 25.175 MHz = 40/1007) and one with gcd 1 (period 33,333,333 clocks, checked by cumulative drift)
MAIN_CLOCKS = (12_000_000, 48_000_000, 100_000_000, 12_288_000, 25_175_000, 33_333_333)
PROFILES = {
    "main":  dict(CLK_HZ=12_288_000, TS_W=40, TS_INIT=MAIN_INIT),
    "small": dict(CLK_HZ=1_000_000, TS_W=2, TS_INIT=0),
}

# name, text in rtl/timestamp.v (must occur exactly once), replacement, profile that must catch it
MUTANTS = [
    ("period_floor_divider",   [("localparam INC = TICK_HZ / G;", "localparam INC = 1;"),
                                ("localparam MOD = CLK_HZ / G;", "localparam MOD = CLK_HZ / TICK_HZ;")], "main"),
    ("wrap_strictly_greater",  "wire          wrap = (sum >= MOD_V);", "wire          wrap = (sum >  MOD_V);", "main"),
    ("remainder_off_by_one",   "acc      <= wrap ? sum - MOD_V : sum;", "acc      <= wrap ? sum - MOD_V + 1'b1 : sum;", "main"),
    ("accumulator_not_reset",  "acc      <= {AW{1'b0}};", "acc      <= acc;", "main"),
    ("ts_top_bit_stuck",       "ts_r <= ts_r + 1'b1;", "ts_r <= {1'b0, ts_r[TS_W-2:0] + 1'b1};", "main"),
    ("ts_carry_lost_bit_21",   "ts_r <= ts_r + 1'b1;", "ts_r <= {ts_r[TS_W-1:21], ts_r[20:0] + 21'd1};", "main"),
    ("ts_init_ignored",        "ts_r     <= TS_INIT;", "ts_r     <= {TS_W{1'b0}};", "main"),
    ("rollover_pulse_missing", "rollover <= roll;", "rollover <= 1'b0;", "main"),
    ("rollover_one_tick_early", "wire          roll = tick_us & (&ts_r);", "wire          roll = tick_us & (&ts_r[TS_W-1:1]);", "main"),
    ("rollover_twice",         "wire          roll = tick_us & (&ts_r);", "wire          roll = tick_us & ((&ts_r) | (ts_r == {TS_W{1'b0}}));", "main"),
    ("epoch_not_incremented",  "epoch_r <= epoch_r + 12'd1;", "epoch_r <= epoch_r;", "main"),
    ("epoch_not_reset",        "epoch_r  <= 12'd0;", "epoch_r  <= epoch_r;", "main"),
    ("pending_not_reset",      "pend     <= 1'b0;", "pend     <= pend;", "main"),
    ("event_type_wrong",       "TYPE_TS_ROLLOVER = 4'd5;", "TYPE_TS_ROLLOVER = 4'd6;", "main"),
    ("event_epoch_in_wrong_field", "{TYPE_TS_ROLLOVER, 8'd0, epoch_r, 40'd0}", "{TYPE_TS_ROLLOVER, 8'd0, 12'd0, epoch_r, 28'd0}", "main"),
    ("event_flags_set",        "{TYPE_TS_ROLLOVER, 8'd0, epoch_r, 40'd0}", "{TYPE_TS_ROLLOVER, 8'd1, epoch_r, 40'd0}", "main"),
    ("epoch_11_bits",          "epoch_r <= epoch_r + 12'd1;", "epoch_r <= {1'b0, epoch_r[10:0] + 11'd1};", "small"),
    ("valid_ignores_grant",    "assign ev_valid = pend & ev_grant;", "assign ev_valid = pend;", "small"),
    ("pending_not_held",       "pend <= (pend & ~ev_grant) | roll;", "pend <= roll;", "small"),
    ("pending_never_cleared",  "pend <= (pend & ~ev_grant) | roll;", "pend <= pend | roll;", "small"),
    ("pending_not_set",        "pend <= (pend & ~ev_grant) | roll;", "pend <= (pend & ~ev_grant);", "small"),
]


def _args(profile, clk_hz=None, rtl=RTL):
    p = dict(PROFILES[profile])
    if clk_hz is not None:
        p["CLK_HZ"] = clk_hz
    return dict(
        toplevel="timestamp_top",
        sources=[rtl, SOURCES[1]],
        cocotb_module="tb_timestamp",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(p["CLK_HZ"]), "CLK_HZ": p["CLK_HZ"], "TS_W": p["TS_W"],
                    "TS_INIT_HI": p["TS_INIT"] >> 32, "TS_INIT_LO": p["TS_INIT"] & 0xFFFFFFFF},
        env={"PROFILE": profile, **p},
    )


@pytest.mark.parametrize("clk_hz", MAIN_CLOCKS, ids=lambda c: f"{c / 1e6:g}MHz")
def test_timestamp_main(clk_hz, seed):
    run_cocotb(module="timestamp", sim="verilator", tag=f"main_{clk_hz}", seed=seed, **_args("main", clk_hz))


def test_timestamp_small(seed):
    run_cocotb(module="timestamp", sim="verilator", tag="small", seed=seed, **_args("small"))


@pytest.mark.parametrize("profile", ("main", "small"))
def test_timestamp_icarus(profile, seed):
    run_cocotb(module="timestamp", sim="icarus", tag=f"icarus_{profile}", seed=seed, **_args(profile))


@pytest.mark.mutation
def test_timestamp_mutants(seed):
    """Every mutant must make a cocotb test fail in the profile named for it (tb/common/mutate.py). Verilator."""
    def run(overrides, tag, profile="main"):
        args = _args(profile, rtl=overrides.get(RTL, RTL))
        args["env"] = {**args["env"], **mutation_env()}
        return run_bench("timestamp_mut", "verilator", tag, seed=seed, **args)

    check_mutants(module="timestamp", files=[RTL], mutants=[(m[0], RTL, _edits(m), m[-1]) for m in MUTANTS],
                  run=run, profiles=("main", "small"))


def _edits(m):
    """MUTANTS rows are (name, edits, profile) or (name, old, new, profile)."""
    return m[1] if len(m) == 3 else (m[1], m[2])
