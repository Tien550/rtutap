"""pytest wrapper: tx_path on the modelled RS-485 pair (tx_top: baud_gen, uart_rx, timestamp, frame_detector, tx_path). A cell is one
(CLK_HZ, BAUD): fast = 5 cells on Verilator, smoke = 2 cells on Icarus with a reduced workload, full = more cells.
Mutation check: marker `mutation`, see MUTANTS; the pin-gate mutants are also checked by scripts/prove_de.sh."""

import os
import subprocess
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import REPO, run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/baud_gen.v", "rtl/uart_rx.v", "rtl/uart_tx.v", "rtl/crc16_modbus.v", "rtl/timestamp.v", "rtl/frame_detector.v",
             "rtl/auto_de.v", "rtl/tx_path.v"]
SOURCES = RTL_FILES + ["tb/tx_path/tx_top.v"]

FAST_CELLS = [(12_000_000, 9600), (12_000_000, 115200), (48_000_000, 38400), (100_000_000, 19200), (100_000_000, 115200)]
SMOKE_CELLS = [(12_000_000, 19200), (48_000_000, 115200)]
FULL_CELLS = [(12_000_000, 1200), (12_000_000, 19200), (12_000_000, 38400), (48_000_000, 115200), (48_000_000, 9600)]


def cell_id(cell):
    return f"{cell[0] // 1_000_000}MHz-{cell[1]}"


def _args(clk_hz, baud, mode, sources=SOURCES, extra_env=None, only=None):
    return dict(
        toplevel="tx_top",
        sources=sources,
        cocotb_module="tb_tx_path",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz), "CLK_HZ": clk_hz},
        env={"CLK_HZ": clk_hz, "BAUD": baud, "MODE": mode, **({"COCOTB_TEST_FILTER": only} if only else {}), **(extra_env or {})},
    )


def _run(sim, clk_hz, baud, mode, seed, **kw):
    run_cocotb(module="tx_path", sim=sim, tag=f"{cell_id((clk_hz, baud))}_{mode}", seed=seed, **_args(clk_hz, baud, mode, **kw))


@pytest.mark.parametrize("cell", FAST_CELLS, ids=cell_id)
def test_tx_path(cell, seed):
    _run("verilator", *cell, "fast", seed)


@pytest.mark.parametrize("cell", SMOKE_CELLS, ids=cell_id)
def test_tx_path_icarus_smoke(cell, seed):
    """Icarus is ~15x slower: cross-simulator check on a reduced workload."""
    _run("icarus", *cell, "smoke", seed)


@pytest.mark.full
@pytest.mark.parametrize("cell", FULL_CELLS, ids=cell_id)
def test_tx_path_matrix(cell, seed):
    _run("verilator", *cell, "full", seed)


def test_prove_de():
    """The DE pin is 0 for every internal state whenever mode != ADAPTER (scripts/prove_de.sh, Yosys SAT)."""
    r = subprocess.run(["bash", "scripts/prove_de.sh"], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


RTL = "rtl/tx_path.v"
DEC = "(!exp_pend || rx_data != exp_byte || rx_parity_err || rx_framing_err)"


def _m(name, old, new=None):
    return (name, RTL, old if new is None else (old, new))


# name, (old text in rtl/tx_path.v which must occur exactly once, replacement) or a list of such pairs. GATE_MUTANTS are damaged versions of
# the pin gate: they are also run through the SAT proof (test_prove_de_mutants), which must reject every one of them.
GATE_MUTANTS = [
    _m("gate_removed", "assign de         = de_core & mode_adapter;", "assign de         = de_core;"),
    _m("gate_loopback_drives", "assign de         = de_core & mode_adapter;", "assign de         = de_core & tx_ok;"),
    _m("gate_reserved_mode_drives", "assign de         = de_core & mode_adapter;", "assign de         = de_core & (mode != 2'b00);"),
    _m("gate_sense_inverted", "assign de         = de_core & mode_adapter;", "assign de         = de_core & ~mode_adapter;"),
    _m("gate_or_req", "assign de         = de_core & mode_adapter;", "assign de         = (de_core & mode_adapter) | req;"),
    _m("gate_registered_late", "assign de         = de_core & mode_adapter;",
       "reg de_q;\n    always @(posedge clk) de_q <= de_core & mode_adapter;\n    assign de         = de_q;"),
]

MUTANTS = GATE_MUTANTS + [
    # mode / safety (L1)
    _m("fsm_ignores_mode", "if (!tx_ok) begin\n                            st_mode_rejected <= 1'b1;", "if (1'b0) begin\n                            st_mode_rejected <= 1'b1;"),
    _m("uart_not_held_in_reset_when_not_adapter", "wire        uart_rst = rst | ~tx_ok;", "wire        uart_rst = rst;"),
    _m("mode_change_does_not_abort", "if (!tx_ok && state != S_IDLE && state != S_DONE && state != S_HOLD) begin", "if (1'b0) begin"),
    _m("mode_change_in_tail_marks_aborted", "if (state != S_TAIL) begin                         // in the tail every character has been sent already",
       "if (1'b1) begin                         // in the tail every character has been sent already"),
    # FIFO and commands
    _m("first_byte_skipped", "ri     <= 9'd0;\n                            ph     <= 2'd0;", "ri     <= 9'd1;\n                            ph     <= 2'd0;"),
    _m("last_byte_dropped", "wire        more_data = (ri_n != len);", "wire        more_data = (ri_n != len - 9'd1);"),
    _m("last_byte_repeated", "wire        more_data = (ri_n != len);", "wire        more_data = (ri_n != len + 9'd1);"),
    _m("fifo_depth_255", "localparam [8:0] FIFO_DEPTH = 9'd256;", "localparam [8:0] FIFO_DEPTH = 9'd255;"),
    _m("overflow_not_flagged", "else if (full)        st_overflow <= 1'b1;", "else if (full)        st_overflow <= 1'b0;"),
    _m("send_empty_allowed", "end else if (!nonempty || st_overflow) begin", "end else if (st_overflow) begin"),
    _m("send_after_overflow_allowed", "end else if (!nonempty || st_overflow) begin", "end else if (!nonempty) begin"),
    _m("write_while_pending_accepted", "if (state != S_IDLE)  st_wr_rejected <= 1'b1;", "if (1'b0)  st_wr_rejected <= 1'b1;"),
    _m("flush_ignored", "if (cmd_flush && state == S_IDLE) begin", "if (1'b0) begin"),
    _m("flush_while_pending", "if (cmd_flush && state == S_IDLE) begin", "if (cmd_flush) begin"),
    _m("fifo_kept_after_frame", "wp <= 8'd0;  cnt <= 9'd0;  nonempty <= 1'b0;\n                        st_overflow", "wp <= wp;  cnt <= cnt;  nonempty <= nonempty;\n                        st_overflow"),
    _m("nonempty_flag_not_set", "cnt <= cnt + 9'd1;\n                    nonempty <= 1'b1;", "cnt <= cnt + 9'd1;"),
    _m("nonempty_flag_not_cleared_by_flush", "wp <= 8'd0;  cnt <= 9'd0;  nonempty <= 1'b0;\n                st_overflow", "wp <= 8'd0;  cnt <= 9'd0;\n                st_overflow"),
    _m("sticky_flags_kept_after_frame",
       "                        st_overflow <= 1'b0;  st_wr_rejected <= 1'b0;  st_mode_rejected <= 1'b0;\n                        abort_p <= 1'b0;  trunc <= 1'b0;  last <= 1'b0;",
       "                        abort_p <= 1'b0;  trunc <= 1'b0;  last <= 1'b0;"),
    # CRC
    _m("crc_high_byte_first", "(ph == 2'd1) ? crc_value[7:0] : crc_value[15:8];", "(ph == 2'd1) ? crc_value[15:8] : crc_value[7:0];"),
    _m("crc_never_cleared", ".clear(fold_clr)", ".clear(1'b0)"),
    _m("crc_cleared_at_second_byte", "(ri == 9'd0) & data_ph;", "(ri == 9'd1) & data_ph;"),
    _m("crc_folds_its_own_bytes", "fold_v   <= accept & data_ph;", "fold_v   <= accept;"),
    _m("crc_misses_last_data_byte", "fold_v   <= accept & data_ph;", "fold_v   <= accept & data_ph & more_data;"),
    _m("crc_always_appended", "append <= cmd_append_crc;", "append <= 1'b1;"),
    _m("crc_never_appended", "append <= cmd_append_crc;", "append <= 1'b0;"),
    # waiting for the bus, lead, back-off
    _m("wait_ignores_bus_idle", "end else if (bus_idle && !de_core) begin", "end else if (!de_core) begin"),
    _m("first_character_ignores_lead", "lead_done && bus_idle && !cmd_abort;", "bus_idle && !cmd_abort;"),
    _m("first_character_ignores_bus_idle", "lead_done && bus_idle && !cmd_abort;", "lead_done && !cmd_abort;"),
    _m("no_back_off_in_lead", "end else if (!bus_idle) begin                  // a remote start edge: nothing has been sent, back off",
       "end else if (1'b0) begin                  // a remote start edge: nothing has been sent, back off"),
    _m("back_off_not_flagged", "f_back <= 1'b1;", "f_back <= f_back;"),
    _m("back_off_keeps_request", "req    <= 1'b0;\n                        f_back <= 1'b1;", "f_back <= 1'b1;"),
    _m("characters_back_to_back", "wire        next_go    = (state == S_CHAR) && char_done && !last && !halt;",
       "wire        next_go    = (state == S_CHAR) && tx_in_ready && !last && !halt;"),
    _m("request_not_dropped_at_last_character", "if (last_now) req <= 1'b0;", "if (1'b0) req <= 1'b0;"),
    # echo check
    _m("echo_data_not_compared", DEC, "(!exp_pend || rx_parity_err || rx_framing_err)"),
    _m("echo_errors_not_checked", DEC, "(!exp_pend || rx_data != exp_byte)"),
    _m("echo_framing_error_not_checked", DEC, "(!exp_pend || rx_data != exp_byte || rx_parity_err)"),
    _m("echo_parity_error_not_checked", DEC, "(!exp_pend || rx_data != exp_byte || rx_framing_err)"),
    _m("extra_echo_not_detected", DEC, "(rx_data != exp_byte || rx_parity_err || rx_framing_err)"),
    _m("echo_missing_not_detected", "wire        echo_miss  = echo_check && char_done && exp_pend && !rx_valid;", "wire        echo_miss  = 1'b0;"),
    _m("echo_missing_ignores_echo_check", "echo_check && char_done && exp_pend", "char_done && exp_pend"),
    _m("collision_ignores_echo_check", "wire        echo_bad   = echo_check && rx_valid", "wire        echo_bad   = rx_valid"),
    _m("collision_does_not_stop_the_frame", "if (echo_bad || echo_miss) abort_p <= 1'b1;", "if (echo_bad || echo_miss) abort_p <= abort_p;"),
    _m("missing_echo_does_not_stop_in_time", "wire        halt       = abort_p || cmd_abort || echo_miss;", "wire        halt       = abort_p || cmd_abort;"),
    _m("expected_byte_wrong_for_crc", "exp_byte <= tx_byte;", "exp_byte <= rd_data;"),
    _m("echo_never_expected", "exp_pend <= echo_check;", "exp_pend <= 1'b0;"),
    _m("flag_bits_collision_echo_swapped", "done_flags <= {f_back, trunc, f_echo, f_coll};", "done_flags <= {f_back, trunc, f_coll, f_echo};"),
    # own_tx
    _m("own_tx_never", "own_r    <= 1'b1;", "own_r    <= 1'b0;"),
    _m("own_tx_sticky", "if (own_tail && tick16) begin\n                own_r    <= 1'b0;", "if (own_tail && tick16) begin\n                own_r    <= own_r;"),
    _m("own_tx_drops_after_last_accept", "if (last_now) req <= 1'b0;", "if (last_now) begin req <= 1'b0; own_tail <= 1'b1; end"),
    _m("own_tx_from_request", "req   <= 1'b1;\n                        state <= S_LEAD;", "req   <= 1'b1;\n                        own_r <= 1'b1;\n                        state <= S_LEAD;"),
    _m("own_tx_until_de_off", "if (own_tail && tick16) begin", "if (own_tail && !de_core) begin"),
    # TX_DONE
    _m("done_type_wrong", "TYPE_TX_DONE = 4'd6;", "TYPE_TX_DONE = 4'd7;"),
    _m("done_flags_in_wrong_field", "{TYPE_TX_DONE, 4'd0, done_flags, 3'd0, done_aux, done_ts}", "{TYPE_TX_DONE, done_flags, 4'd0, 3'd0, done_aux, done_ts}"),
    _m("done_timestamp_not_latched", "done_ts  <= ts;\n                        own_tail <= 1'b1;", "own_tail <= 1'b1;"),
    _m("done_timestamp_at_de_release", "if (!de_core) state <= S_DONE;", "if (!de_core) begin\n                        state <= S_DONE;\n                        done_ts <= ts;\n                    end"),
    _m("done_ignores_grant", "assign ev_valid   = done_pend & ev_grant;", "assign ev_valid   = done_pend;"),
    _m("done_never_consumed", "if (done_pend && ev_grant) done_pend <= 1'b0;", "if (1'b0) done_pend <= 1'b0;"),
    _m("done_aux_excludes_crc", "done_aux   <= sent;", "done_aux   <= len;"),
    _m("done_aux_off_by_one", "done_aux   <= sent;", "done_aux   <= sent + 9'd1;"),
    _m("sent_counts_two", "sent     <= sent + 9'd1;", "sent     <= sent + 9'd2;"),
    _m("no_done_for_refused_send", "trunc   <= 1'b1;\n                            done_ts <= ts;\n                            state   <= S_DONE;",
       "trunc   <= 1'b1;\n                            done_ts <= ts;\n                            state   <= S_IDLE;"),
    _m("aborted_never_flagged", "trunc    <= !last;", "trunc    <= 1'b0;"),
    _m("aborted_always_flagged", "trunc    <= !last;", "trunc    <= 1'b1;"),
    _m("done_before_de_is_off", "if (!de_core) state <= S_DONE;", "state <= S_DONE;"),
    _m("idle_before_done_is_out", "S_HOLD: begin                                       // the event is out: the frame is consumed\n                    if (!done_pend) begin",
       "S_HOLD: begin                                       // the event is out: the frame is consumed\n                    if (1'b1) begin"),
    _m("done_pending_survives_reset", "done_pend <= 1'b0;  done_ts <= 40'd0;", "done_ts <= 40'd0;"),
    # abort
    _m("abort_ignored_while_waiting", "if (cmd_abort) begin\n                        trunc   <= 1'b1;\n                        done_ts <= ts;\n                        state   <= S_DONE;\n                    end else if (bus_idle",
       "if (1'b0) begin\n                        trunc   <= 1'b1;\n                        done_ts <= ts;\n                        state   <= S_DONE;\n                    end else if (bus_idle"),
    _m("abort_ignored_in_lead", "if (cmd_abort) begin\n                        req     <= 1'b0;", "if (1'b0) begin\n                        req     <= 1'b0;"),
    _m("abort_in_lead_keeps_request", "req     <= 1'b0;\n                        trunc   <= 1'b1;", "trunc   <= 1'b1;"),
    _m("abort_ignored_in_frame", "if (cmd_abort) abort_p <= 1'b1;", "if (1'b0) abort_p <= 1'b1;"),
    _m("abort_not_in_halt", "abort_p || cmd_abort || echo_miss", "abort_p || echo_miss"),
    _m("first_character_ignores_abort", "lead_done && bus_idle && !cmd_abort;", "lead_done && bus_idle;"),
    _m("abort_in_tail_marks_aborted", "S_TAIL: begin\n                    if (!de_core) state <= S_DONE;", "S_TAIL: begin\n                    if (cmd_abort) trunc <= 1'b1;\n                    if (!de_core) state <= S_DONE;"),
    # reset
    _m("state_not_reset", "state <= S_IDLE;\n            append <= 1'b0;", "state <= state;\n            append <= 1'b0;"),
    _m("request_not_reset", "own_r <= 1'b0;  own_tail <= 1'b0;  req <= 1'b0;\n            st_overflow", "own_r <= 1'b0;  own_tail <= 1'b0;\n            st_overflow"),
    _m("own_tx_not_reset", "own_r <= 1'b0;  own_tail <= 1'b0;  req <= 1'b0;\n            st_overflow", "own_tail <= 1'b0;  req <= 1'b0;\n            st_overflow"),
    _m("fifo_not_reset", "wp <= 8'd0;  cnt <= 9'd0;  ri <= 9'd0;  len <= 9'd0;", "ri <= 9'd0;  len <= 9'd0;"),
]


def _only(mutants):
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")      # development aid: comma-separated names
    if only:
        mutants = [m for m in mutants if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    return mutants


@pytest.mark.mutation
def test_tx_path_mutants(seed):
    """Every mutant must make a cocotb test fail (tb/common/mutate.py): 12 MHz / 115200, Verilator, the whole bench."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("tx_path_mut", "verilator", tag, seed=seed, **_args(12_000_000, 115200, "fast", sources=sources, extra_env=mutation_env()))

    check_mutants(module="tx_path", files=RTL_FILES, mutants=_only(MUTANTS), run=run, workers=5)


@pytest.mark.mutation
def test_prove_de_mutants():
    """The SAT proof must reject every damaged pin gate (and accept others: it proves a property of the gate only)."""
    from common.mutate import _apply
    from common.simrun import CACHE
    work = CACHE / "mutants" / "prove_de"
    work.mkdir(parents=True, exist_ok=True)
    gate_names = {m[0] for m in GATE_MUTANTS}
    sample_other = ["fsm_ignores_mode", "done_aux_off_by_one", "aborted_never_flagged"]
    bad = []
    for name, f, edits in MUTANTS:
        if name not in gate_names and name not in sample_other:
            continue
        p = work / f"{name}.v"
        p.write_text(_apply((REPO / f).read_text(), edits, name))
        r = subprocess.run(["bash", "scripts/prove_de.sh", str(p)], cwd=REPO, capture_output=True, text=True,
                           env=dict(os.environ, PROVE_OUT=str(work / name)))
        proven = r.returncode == 0
        if proven != (name not in gate_names):
            bad.append(f"{name}: proof {'passed' if proven else 'failed'}")
    assert not bad, "; ".join(bad)
