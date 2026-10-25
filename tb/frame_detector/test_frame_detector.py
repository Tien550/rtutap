"""pytest wrapper: frame_detector. A cell is one (CLK_HZ, BAUD): fast = 5 cells (Verilator), smoke = 2 cells on Icarus with a
reduced workload, full = the SPEC matrix with 1200 and 9600 baud at 12 MHz only (the slow ones) -- 11 cells, plus the rollover
collision cell (TS_W=1) and the long-frame volume cell. Mutation check: marker `mutation`, see MUTANTS."""

import os
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/baud_gen.v", "rtl/uart_rx.v", "rtl/crc16_modbus.v", "rtl/timestamp.v", "rtl/frame_detector.v"]
SOURCES = RTL_FILES + ["tb/frame_detector/fd_top.v"]

FAST_CELLS = [(12_000_000, 9600), (12_000_000, 115200), (48_000_000, 38400), (100_000_000, 19200), (100_000_000, 115200)]
SMOKE_CELLS = [(12_000_000, 19200), (48_000_000, 115200)]
FULL_CELLS = [(12_000_000, b) for b in (1200, 9600, 19200, 38400, 115200)] + \
             [(c, b) for c in (48_000_000, 100_000_000) for b in (19200, 38400, 115200)]


def cell_id(cell):
    return f"{cell[0] // 1_000_000}MHz-{cell[1]}"


def _args(clk_hz, baud, mode, scenario="normal", ts_w=40, sources=SOURCES, extra_env=None, only=None):
    return dict(
        toplevel="fd_top",
        sources=sources,
        cocotb_module="tb_frame_detector",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz), "CLK_HZ": clk_hz, "TS_W": ts_w},
        env={"CLK_HZ": clk_hz, "BAUD": baud, "MODE": mode, "SCENARIO": scenario, "TS_W": ts_w,
             **({"COCOTB_TEST_FILTER": only} if only else {}), **(extra_env or {})},
    )


def _run(sim, clk_hz, baud, mode, seed, **kw):
    run_cocotb(module="frame_detector", sim=sim, tag=f"{cell_id((clk_hz, baud))}_{mode}_{kw.get('scenario', 'normal')}",
               seed=seed, **_args(clk_hz, baud, mode, **kw))


@pytest.mark.parametrize("cell", FAST_CELLS, ids=cell_id)
def test_frame_detector(cell, seed):
    _run("verilator", *cell, "fast", seed)


@pytest.mark.parametrize("cell", SMOKE_CELLS, ids=cell_id)
def test_frame_detector_icarus_smoke(cell, seed):
    """Icarus is ~15x slower: cross-simulator check on a reduced workload."""
    _run("icarus", *cell, "smoke", seed)


def test_frame_detector_rollover_collisions(seed):
    """TS_W=1: a TS_ROLLOVER every 2 us, so some land on SOF / BYTE / EOF clocks and have to wait for the grant."""
    _run("verilator", 48_000_000, 115200, "fast", seed, scenario="rollover", ts_w=1)


RTL = "rtl/frame_detector.v"
# Targeted fast subsets for the mutation check: character-time thresholds (12 MHz, 19200 baud), fixed 750 / 1750 us timings
# (12 MHz, 38400 baud) and the long-frame volume cell. Each mutant names the profile that must catch it.
PROFILES = {
    "char":   dict(clk_hz=12_000_000, baud=19200, mode="fast"),
    "fixed":  dict(clk_hz=12_000_000, baud=38400, mode="fast"),
    "volume": dict(clk_hz=12_000_000, baud=115200, mode="full", scenario="volume"),
}


def _m(name, edits, profile="char"):
    return (name, RTL, edits, profile)


def _mc(name, old, new, profile="char"):
    return _m(name, (old, new), profile)


# name, (old text in rtl/frame_detector.v which must occur exactly once, replacement) or a list of such pairs, profile
MUTANTS = [
    # thresholds, units, boundaries
    _mc("t15_factor_23", "(l_x == 2'd0) ? 11'd240 : (l_x == 2'd1) ? 11'd264 : 11'd288;", "(l_x == 2'd0) ? 11'd230 : (l_x == 2'd1) ? 11'd253 : 11'd276;"),
    _mc("t15_factor_25", "(l_x == 2'd0) ? 11'd240 : (l_x == 2'd1) ? 11'd264 : 11'd288;", "(l_x == 2'd0) ? 11'd250 : (l_x == 2'd1) ? 11'd275 : 11'd300;"),
    _mc("t35_factor_55", "(l_x == 2'd0) ? 11'd560 : (l_x == 2'd1) ? 11'd616 : 11'd672;", "(l_x == 2'd0) ? 11'd550 : (l_x == 2'd1) ? 11'd605 : 11'd660;"),
    _mc("t35_factor_57", "(l_x == 2'd0) ? 11'd560 : (l_x == 2'd1) ? 11'd616 : 11'd672;", "(l_x == 2'd0) ? 11'd570 : (l_x == 2'd1) ? 11'd627 : 11'd684;"),
    _mc("t15_ignores_character_length", "(l_x == 2'd0) ? 11'd240 : (l_x == 2'd1) ? 11'd264 : 11'd288;", "11'd240;"),
    _mc("t35_ignores_character_length", "(l_x == 2'd0) ? 11'd560 : (l_x == 2'd1) ? 11'd616 : 11'd672;", "11'd560;"),
    _mc("ge35_char_strict", "(g16 >= t35_c)", "(g16 > t35_c)"),
    _mc("gt15_char_nonstrict", "(g16 >  t15_c)", "(g16 >= t15_c)"),
    _mc("ge35_fixed_strict", "(gus >= T35_FIXED_US)", "(gus > T35_FIXED_US)", "fixed"),
    _mc("gt15_fixed_nonstrict", "(gus >  T15_FIXED_US)", "(gus >= T15_FIXED_US)", "fixed"),
    _mc("fixed_t35_1749", "T35_FIXED_US = 16'd1750", "T35_FIXED_US = 16'd1749", "fixed"),
    _mc("fixed_t15_751", "T15_FIXED_US = 16'd750", "T15_FIXED_US = 16'd751", "fixed"),
    _mc("fixed_values_swapped", "T15_FIXED_US = 16'd750, T35_FIXED_US = 16'd1750", "T15_FIXED_US = 16'd1750, T35_FIXED_US = 16'd750", "fixed"),
    _mc("fixed_mode_never", "l_fixed <= (baud_inc > INC_FIXED);", "l_fixed <= 1'b0;", "fixed"),
    _mc("fixed_mode_always", "l_fixed <= (baud_inc > INC_FIXED);", "l_fixed <= 1'b1;"),
    _mc("fixed_mode_includes_19200", "(baud_inc > INC_FIXED)", "(baud_inc >= INC_19200)"),
    _mc("fixed_mode_threshold_far_above", "localparam [31:0] INC_FIXED = INC_19200 + (INC_19200 >> 7);", "localparam [31:0] INC_FIXED = INC_19200 << 1;", "fixed"),
    _mc("char_end_6_ticks_after_valid", "CHAR_END_TICKS = 3'd7;", "CHAR_END_TICKS = 3'd6;"),
    # register overrides
    _mc("override35_ignored", "wire ge35 = (l_o35 != 16'd0) ?", "wire ge35 = 1'b0 ?"),
    _mc("override15_ignored", "wire gt15 = (l_o15 != 16'd0) ?", "wire gt15 = 1'b0 ?"),
    _mc("override35_zero_is_not_auto", "wire ge35 = (l_o35 != 16'd0) ?", "wire ge35 = 1'b1 ?"),
    _mc("override35_strict", "(gus >= l_o35)", "(gus > l_o35)"),
    _mc("override15_nonstrict", "(gus >  l_o15)", "(gus >= l_o15)"),
    _mc("override35_counted_in_tick16", "(gus >= l_o35)", "({5'd0, g16} >= l_o35)"),
    _mc("override35_not_latched", "l_o35   <= t35_ovr;", "l_o35   <= l_o35;"),
    _mc("override15_not_latched", "l_o15   <= t15_ovr;", "l_o15   <= l_o15;"),
    # gap counting
    _mc("counters_run_while_line_low", "wire        cnt_en = (armed | cold) & rxd_s & ~busy;", "wire        cnt_en = (armed | cold) & ~busy;"),
    _mc("counters_run_while_receiving", "wire        cnt_en = (armed | cold) & rxd_s & ~busy;", "wire        cnt_en = (armed | cold) & rxd_s;"),
    _m("counters_not_restarted_at_char_end", ("if (ce_done) begin\n                g16    <= 11'd0;\n                gus    <= 16'd0;",
                                              "if (ce_done) begin\n                g16    <= g16;\n                gus    <= gus;")),
    _mc("start_edge_clears_counters", "own_l    <= own_tx;", "own_l    <= own_tx;\n                g16 <= 11'd0;\n                gus <= 16'd0;"),
    _mc("violation_ignores_armed", "viol_l   <= in_frame & armed & gt15;", "viol_l   <= in_frame & gt15;"),
    _mc("eof_ignores_armed", "wire eof_cond = in_frame & armed & ge35", "wire eof_cond = in_frame & ge35"),
    _mc("eof_decided_while_receiving", "~valid & ~busy;", "~valid;"),
    _mc("eof_decided_in_valid_clock", "~valid & ~busy;", "~busy;"),
    # flags, counts, length checks
    _mc("byte_violation_stale_on_first", "bviol   <= 1'b0;", "bviol   <= bviol;"),
    _mc("eof_gap_violation_stale_on_first", "any_gv  <= 1'b0;", "any_gv  <= any_gv;"),
    _mc("eof_parity_flag_not_accumulated", "any_par <= any_par | parity_err;", "any_par <= parity_err;"),
    _mc("eof_framing_flag_not_accumulated", "any_frm <= any_frm | framing_err;", "any_frm <= framing_err;"),
    _mc("eof_gap_violation_not_accumulated", "any_gv  <= any_gv | viol_l;", "any_gv  <= viol_l;"),
    _mc("eof_parity_flag_ignores_first_char", "any_par <= parity_err;", "any_par <= 1'b0;"),
    _mc("eof_framing_flag_ignores_first_char", "any_frm <= framing_err;", "any_frm <= 1'b0;"),
    _mc("count_not_restarted_at_sof", "count   <= 12'd1;", "count   <= count_n;"),
    _mc("count_wraps_at_4096", "wire [11:0] count_n = (count == COUNT_MAX) ? count : count + 12'd1;", "wire [11:0] count_n = count + 12'd1;", "volume"),
    _mc("count_saturates_at_4094", "COUNT_MAX = 12'hFFF", "COUNT_MAX = 12'hFFE", "volume"),
    _mc("too_short_at_4_bytes", "(count < MIN_BYTES)", "(count <= MIN_BYTES)"),
    _mc("too_short_below_3", "MIN_BYTES = 12'd4", "MIN_BYTES = 12'd3"),
    _mc("too_long_at_256_bytes", "(count > MAX_BYTES)", "(count >= MAX_BYTES)", "fixed"),
    _mc("too_long_above_257", "MAX_BYTES = 12'd256", "MAX_BYTES = 12'd257", "fixed"),
    # CRC wiring
    _mc("crc_never_cleared", ".clear(~in_frame)", ".clear(1'b0)"),
    _mc("crc_cleared_on_every_byte", ".clear(~in_frame)", ".clear(1'b1)"),
    _mc("crc_skips_bytes_with_errors", ".valid(valid), .data(data)", ".valid(valid & ~parity_err & ~framing_err), .data(data)"),
    _mc("crc_ok_inverted", "any_par, crc_ok,", "any_par, ~crc_ok,"),
    _m("crc_ok_sampled_at_last_valid", [("reg         in_frame;               // a frame is open", "reg crc_ok_r;\n    reg         in_frame;               // a frame is open"),
                                        ("any_par, crc_ok,", "any_par, crc_ok_r,"),
                                        ("assign bus_idle =", "always @(posedge clk) if (valid) crc_ok_r <= crc_ok;\n    assign bus_idle =")]),
    # event sequence, stamps, event words
    _mc("sof_not_emitted", "p_sof   <= 1'b1;", "p_sof   <= 1'b0;"),
    _mc("sof_on_every_character", "p_byte  <= 1'b1;\n                end", "p_byte  <= 1'b1;\n                    p_sof   <= 1'b1;\n                end"),
    _mc("byte_missing_after_sof", "p_byte2 <= 1'b1;", "p_byte2 <= 1'b0;"),
    _mc("eof_stamped_with_start_of_last_char", "count, ts_end}", "count, ts_start}"),
    _mc("byte_stamped_with_char_end", "data, ts_start};", "data, ts_end};"),
    _mc("sof_stamped_with_char_end", "{TYPE_SOF, 8'd0, 12'd0, ts_start}", "{TYPE_SOF, 8'd0, 12'd0, ts_end}"),
    _mc("char_end_never_stamped", "ts_end <= ts;", "ts_end <= ts_end;"),
    _mc("eof_flags_gap_and_framing_swapped", "any_gv, any_frm, any_par", "any_frm, any_gv, any_par"),
    _mc("byte_flags_parity_and_framing_swapped", "brk, framing_err, parity_err", "brk, parity_err, framing_err"),
    _mc("byte_data_inverted", "4'd0, data, ts_start", "4'd0, ~data, ts_start"),
    _mc("eof_type_wrong", "TYPE_EOF = 4'd3", "TYPE_EOF = 4'd4"),
    # own_tx, ev_dropped
    _mc("own_tx_taken_live", "own_l, bviol, brk", "own_tx, bviol, brk"),
    _m("own_tx_latched_at_valid", [("own_l    <= own_tx;", "own_l    <= own_l;"),
                                   ("in_frame <= 1'b1;\n                if (!in_frame) begin", "in_frame <= 1'b1;\n                own_l <= own_tx;\n                if (!in_frame) begin")]),
    _mc("own_tx_sticky", "own_l    <= own_tx;", "own_l    <= own_l | own_tx;"),
    _mc("overflow_flag_stale_on_first", "ovf     <= 1'b0;", "ovf     <= ovf;"),
    _mc("overflow_counted_outside_frames", "if (ev_dropped & in_frame)", "if (ev_dropped)"),
    _mc("overflow_never_set", "if (ev_dropped & in_frame)", "if (1'b0)"),
    _mc("overflow_missed_in_valid_clock", "if (ev_dropped & in_frame)", "if (ev_dropped & in_frame & ~valid)"),
    # bus_idle, line_low_long
    _mc("bus_idle_ignores_line", "assign bus_idle = quiet & ~in_frame & ~busy & ~valid & rxd_s;", "assign bus_idle = quiet & ~in_frame & ~busy & ~valid;"),
    _mc("bus_idle_ignores_receiving", "assign bus_idle = quiet & ~in_frame & ~busy & ~valid & rxd_s;", "assign bus_idle = quiet & ~in_frame & ~valid & rxd_s;"),
    _mc("bus_idle_ignores_valid_clock", "assign bus_idle = quiet & ~in_frame & ~busy & ~valid & rxd_s;", "assign bus_idle = quiet & ~in_frame & ~busy & rxd_s;"),
    _mc("bus_idle_ignores_open_frame", "assign bus_idle = quiet & ~in_frame & ~busy & ~valid & rxd_s;", "assign bus_idle = quiet & ~busy & ~valid & rxd_s;"),
    # registered counter enable (Phase 4.1): the counters pause / resume one clock after the line changes; the exact oracle models that clock
    _mc("counter_enable_not_registered", "end else if (cnt_en_q) begin", "end else if (cnt_en) begin", "fixed"),
    _m("counter_enable_registered_twice", [("reg         cnt_en_q, cold_clr_q;", "reg         cnt_en_q, cold_clr_q, cnt_en_q2;"),
                                           ("cnt_en_q   <= cnt_en;", "cnt_en_q   <= cnt_en_q2;\n            cnt_en_q2  <= cnt_en;")], "fixed"),
    # `cold_clear_not_registered` (clear on `cold & ~rxd_s` instead of the registered copy `cold_clr_q`) is an EQUIVALENT mutant: counting is gated by the
    # equally delayed `cnt_en_q`, so clearing one clock earlier gives the same counter value and the same `quiet`. Not in the list (docs/frame_detector.md).
    # cold start (bus_idle false until t3.5 of silence has been seen since reset)
    _mc("cold_quiet_set_by_reset", "            quiet    <= 1'b0;", "            quiet    <= 1'b1;"),
    _mc("cold_quiet_not_cleared_by_reset", "            quiet    <= 1'b0;", "            quiet    <= quiet;"),
    _mc("bus_idle_ignores_quiet", "assign bus_idle = quiet & ~in_frame", "assign bus_idle = ~in_frame"),
    _mc("cold_silence_never_completes", "(cold & cnt_en_q & ge35)", "1'b0"),
    _mc("cold_uses_t15", "(cold & cnt_en_q & ge35)", "(cold & cnt_en_q & gt15)"),
    _mc("cold_not_restarted_by_low", "end else if (cold_clr_q) begin", "end else if (1'b0) begin"),
    _mc("cold_quiet_not_set_by_eof", "if (eof_cond | (cold & cnt_en_q & ge35))", "if (cold & cnt_en_q & ge35)"),
    _mc("cold_quiet_set_by_start_edge", "if (eof_cond | (cold & cnt_en_q & ge35))", "if (eof_cond | start_edge | (cold & cnt_en_q & ge35))"),
    _mc("cold_ignores_open_frame", "wire        cold   = ~quiet & ~in_frame;", "wire        cold   = ~quiet;"),
    _mc("line_low_long_never","line_low_long <= ~rxd_s & lge35;", "line_low_long <= 1'b0;"),
    _mc("line_low_long_sticky", "line_low_long <= ~rxd_s & lge35;", "line_low_long <= line_low_long | (~rxd_s & lge35);"),
    _mc("line_low_long_ignores_line_level", "line_low_long <= ~rxd_s & lge35;", "line_low_long <= lge35;"),
    _mc("line_low_char_strict", "(lo16 >= t35_c)", "(lo16 > t35_c)"),
    _mc("line_low_fixed_strict", "(lous >= T35_FIXED_US)", "(lous > T35_FIXED_US)", "fixed"),
    _mc("line_low_override_strict", "(lous >= l_o35)", "(lous > l_o35)"),
    _mc("line_low_timer_kept_while_high", "lo16 <= 11'd0;\n                lous <= 16'd0;", "lo16 <= lo16;\n                lous <= lous;"),
    # configuration latching
    _mc("config_always_live", "wire        track  = start_edge | (~in_frame & ~busy & ~valid);", "wire        track  = 1'b1;"),
    _mc("config_only_at_start_edge", "wire        track  = start_edge | (~in_frame & ~busy & ~valid);", "wire        track  = start_edge;"),
    _mc("character_length_ignores_parity", "l_x     <= {1'b0, par_en} + {1'b0, line_cfg[2]};", "l_x     <= {1'b0, line_cfg[2]};"),
    _mc("character_length_ignores_second_stop", "l_x     <= {1'b0, par_en} + {1'b0, line_cfg[2]};", "l_x     <= {1'b0, par_en};"),
    _mc("parity_code_3_counts_as_parity", "wire        par_en = (line_cfg[1:0] == 2'd1) | (line_cfg[1:0] == 2'd2);", "wire        par_en = (line_cfg[1:0] != 2'd0);"),
    # reset
    _mc("reset_keeps_frame_open", "            in_frame <= 1'b0;\n            quiet    <= 1'b0;", "            in_frame <= in_frame;\n            quiet    <= 1'b0;"),
    _mc("reset_keeps_pending_byte", "p_byte2  <= 1'b0;", "p_byte2  <= p_byte2;"),
    _mc("reset_keeps_pending_sof", "p_sof    <= 1'b0;", "p_sof    <= p_sof;"),
]


@pytest.mark.mutation
def test_frame_detector_mutants(seed):
    """Every mutant must make a cocotb test fail in the profile named for it (tb/common/mutate.py): targeted cells, Verilator,
    run in parallel."""
    def run(overrides, tag, profile="char"):
        p = PROFILES[profile]
        sources = [overrides.get(f, f) for f in SOURCES]
        args = _args(p["clk_hz"], p["baud"], p["mode"], scenario=p.get("scenario", "normal"), sources=sources, extra_env=mutation_env())
        return run_bench("frame_detector_mut", "verilator", tag, seed=seed, **args)

    mutants, profiles = MUTANTS, tuple(PROFILES)
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")      # development aid: comma-separated names, e.g. after fixing a survivor
    if only:
        mutants = [m for m in MUTANTS if m[0] in only.split(",")]
        profiles = tuple(sorted({m[3] for m in mutants}))
        assert mutants, f"no mutant named {only}"
    check_mutants(module="frame_detector", files=RTL_FILES, mutants=mutants, run=run, profiles=profiles, workers=6)


@pytest.mark.full
@pytest.mark.parametrize("cell", FULL_CELLS, ids=cell_id)
def test_frame_detector_matrix(cell, seed):
    _run("verilator", *cell, "full", seed)


@pytest.mark.full
def test_frame_detector_volume(seed):
    """Frames of 256 / 257 / 300 / 4095 / 4096 / 4100 bytes: count saturation, too_long, every BYTE event delivered."""
    _run("verilator", 12_000_000, 115200, "full", seed, scenario="volume")
