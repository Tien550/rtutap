"""pytest wrapper: regs (stand-alone, regs_top.v). fast = Verilator, smoke = Icarus (fewer transactions). Mutation check: marker `mutation`, see MUTANTS."""

import os
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/regs.v"]
SOURCES = RTL_FILES + ["tb/regs/regs_top.v"]
CLK_HZ = 100_000_000


def _args(mode, sources=SOURCES, extra_env=None):
    return dict(
        toplevel="regs_top",
        sources=sources,
        cocotb_module="tb_regs",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(CLK_HZ), "CLK_HZ": CLK_HZ},
        env={"MODE": mode, "CLK_HZ": CLK_HZ, **(extra_env or {})},
    )


def test_regs(seed):
    run_cocotb(module="regs", sim="verilator", tag="fast", seed=seed, **_args("fast"))


def test_regs_icarus_smoke(seed):
    """Icarus is ~15x slower: cross-simulator check with fewer transactions."""
    run_cocotb(module="regs", sim="icarus", tag="smoke", seed=seed, **_args("smoke"))


RTL = "rtl/regs.v"


def _m(name, old, new):
    return (name, RTL, (old, new))


OVF2 = "            if (ev_dropped)                   ev_overflow <= 1'b1;\n            else if (we_q[7] && wd_q[1])      ev_overflow <= 1'b0;"

# name, (old text in rtl/regs.v which must occur exactly once, replacement)
MUTANTS = [
    # constants
    _m("version_wrong", "VERSION = 32'h0001_0001;", "VERSION = 32'h0001_0000;"),
    _m("clk_hz_not_read", "({32{sel_q[1]}}  & CLK_HZ)", "({32{sel_q[1]}}  & 32'd0)"),
    # CTRL
    _m("ctrl_run_wrong_bit", "run <= wd_q[0];", "run <= wd_q[1];"),
    _m("ctrl_mode_bits_swapped", "mode <= wd_q[2:1];", "mode <= {wd_q[1], wd_q[2]};"),
    _m("ctrl_echo_off_wrong_bit", "echo_off <= wd_q[3];", "echo_off <= wd_q[4];"),
    _m("ctrl_irq_ev_en_wrong_bit", "irq_ev_en <= wd_q[4];", "irq_ev_en <= wd_q[5];"),
    _m("ctrl_irq_flt_en_wrong_bit", "irq_flt_en <= wd_q[5];", "irq_flt_en <= wd_q[4];"),
    _m("ctrl_readback_swapped", "{26'd0, irq_flt_en, irq_ev_en, echo_off, mode, run}", "{26'd0, irq_ev_en, irq_flt_en, echo_off, mode, run}"),
    _m("ctrl_write_decoded_at_line_cfg", "if (we_q[2]) begin", "if (we_q[4]) begin"),
    # configuration registers
    _m("baud_cfg_upper_half_lost", "baud_inc <= wd_q;", "baud_inc <= {16'd0, wd_q[15:0]};"),
    _m("baud_cfg_written_by_timing", "if (we_q[3]) baud_inc <= wd_q;", "if (we_q[3] | we_q[5]) baud_inc <= wd_q;"),
    _m("line_cfg_stop_bit_lost", "line_cfg <= wd_q[2:0];", "line_cfg <= {1'b0, wd_q[1:0]};"),
    _m("line_cfg_not_readable", "({32{sel_q[4]}}  & {29'd0, line_cfg})", "({32{sel_q[4]}}  & 32'd0)"),
    _m("timing_halves_swapped", "t15_ovr <= wd_q[15:0];  t35_ovr <= wd_q[31:16];", "t15_ovr <= wd_q[31:16];  t35_ovr <= wd_q[15:0];"),
    _m("de_timing_swapped", "de_lead <= wd_q[7:0];  de_tail <= wd_q[15:8];", "de_lead <= wd_q[15:8];  de_tail <= wd_q[7:0];"),
    _m("de_lead_reset_zero", "de_lead <= 8'd1;  de_tail <= 8'd0;", "de_lead <= 8'd0;  de_tail <= 8'd0;"),
    _m("de_tail_reset_one", "de_lead <= 8'd1;  de_tail <= 8'd0;", "de_lead <= 8'd1;  de_tail <= 8'd1;"),
    _m("write_decode_aliases", "we_q  <= we ? (16'd1 << addr) : 16'd0;", "we_q  <= we ? (16'd1 << addr[2:0]) : 16'd0;"),
    # STATUS
    _m("status_nonempty_bit", "line_low_long, ev_overflow, nonempty};", "line_low_long, nonempty, ev_overflow};"),
    _m("status_line_low_and_idle_swapped", "tx_state, bus_idle,\n                            line_low_long, ev_overflow", "tx_state, line_low_long,\n                            bus_idle, ev_overflow"),
    _m("status_tx_state_bits_rotated", "tx_overflow, tx_state, bus_idle,", "tx_overflow, {tx_state[0], tx_state[2:1]}, bus_idle,"),
    _m("status_tx_flags_swapped", "tx_mode_rejected, tx_wr_rejected, tx_overflow,", "tx_wr_rejected, tx_mode_rejected, tx_overflow,"),
    _m("status_run_mirror_missing", "{5'd0, btn_pressed, mode_pending, mode_applied, sw_db, run, tx_fifo_count", "{5'd0, btn_pressed, mode_pending, mode_applied, sw_db, 1'b0, tx_fifo_count"),
    _m("status_sw_db_missing", "mode_applied, sw_db, run, tx_fifo_count", "mode_applied, 2'd0, run, tx_fifo_count"),
    _m("status_sw_db_swapped", "mode_applied, sw_db, run, tx_fifo_count", "mode_applied, {sw_db[0], sw_db[1]}, run, tx_fifo_count"),
    _m("status_applied_missing", "mode_pending, mode_applied, sw_db,", "mode_pending, 2'd0, sw_db,"),
    _m("status_applied_swapped", "mode_pending, mode_applied, sw_db,", "mode_pending, {mode_applied[0], mode_applied[1]}, sw_db,"),
    _m("status_pending_missing", "btn_pressed, mode_pending, mode_applied", "btn_pressed, 1'b0, mode_applied"),
    _m("status_btn_missing", "{5'd0, btn_pressed, mode_pending", "{5'd0, 1'b0, mode_pending"),
    _m("status_btn_inverted", "{5'd0, btn_pressed, mode_pending", "{5'd0, ~btn_pressed, mode_pending"),
    _m("status_btn_wrong_bit", "{5'd0, btn_pressed, mode_pending, mode_applied, sw_db, run,", "{4'd0, btn_pressed, 1'b0, mode_pending, mode_applied, sw_db, run,"),
    _m("status_fifo_count_shifted", "run, tx_fifo_count, 1'b0, tx_mode_rejected", "run, tx_fifo_count[7:0], 1'b0, 1'b0, tx_mode_rejected"),
    _m("ev_overflow_not_sticky", OVF2, "            ev_overflow <= ev_dropped;"),
    _m("ev_overflow_cleared_by_any_write", "else if (we_q[7] && wd_q[1])      ev_overflow", "else if (we_q[7])      ev_overflow"),
    _m("ev_overflow_clear_wrong_bit", "else if (we_q[7] && wd_q[1])      ev_overflow", "else if (we_q[7] && wd_q[0])      ev_overflow"),
    _m("ev_overflow_never_cleared", "else if (we_q[7] && wd_q[1])      ev_overflow <= 1'b0;", "else if (1'b0)      ev_overflow <= 1'b0;"),
    _m("ev_overflow_clear_wins", OVF2, "            if (we_q[7] && wd_q[1])      ev_overflow <= 1'b0;\n            else if (ev_dropped)         ev_overflow <= 1'b1;"),
    # events
    _m("event_halves_swapped", "ev_hold <= addr[0] ? ev_head[63:32] : ev_head[31:0];", "ev_hold <= addr[0] ? ev_head[31:0] : ev_head[63:32];"),
    _m("event_always_low_half", "ev_hold <= addr[0] ? ev_head[63:32] : ev_head[31:0];", "ev_hold <= ev_head[31:0];"),
    _m("event_captured_a_clock_late", "if (re) ev_hold <=", "if (rwait) ev_hold <="),
    _m("event_high_not_selected", "wire [3:0]  raddr    = (addr == 4'd9) ? 4'd8 : addr;", "wire [3:0]  raddr    = addr;"),
    _m("event_empty_not_gated", "{6'h3F, 1'b0, nonempty, 8'hFF}", "{6'h3F, 1'b0, 1'b1, 8'hFF}"),
    _m("pop_on_low_read", "ev_pop <= re && addr == 4'd9 && nonempty;", "ev_pop <= re && (addr == 4'd9 || addr == 4'd8) && nonempty;"),
    _m("pop_when_empty", "ev_pop <= re && addr == 4'd9 && nonempty;", "ev_pop <= re && addr == 4'd9;"),
    _m("pop_on_wrong_register", "ev_pop <= re && addr == 4'd9 && nonempty;", "ev_pop <= re && addr == 4'd10 && nonempty;"),
    _m("pop_never", "ev_pop <= re && addr == 4'd9 && nonempty;", "ev_pop <= 1'b0;"),
    # timestamp
    _m("ts_hi_latched_by_every_read", "if (rwait && sel_q[14]) ts_hi_l", "if (rwait) ts_hi_l"),
    _m("ts_hi_live", "{24'd0, ts_hi_l}", "{24'd0, ts[39:32]}"),
    _m("ts_hi_never_latched", "if (rwait && sel_q[14]) ts_hi_l <= ts[39:32];", "if (1'b0) ts_hi_l <= ts[39:32];"),
    _m("ts_lo_shifted", "({32{sel_q[14]}} & ts[31:0])", "({32{sel_q[14]}} & ts[39:8])"),
    # DROP_COUNT, TX commands
    _m("drop_count_bytes_swapped", "{16'd0, drop_count}", "{16'd0, drop_count[7:0], drop_count[15:8]}"),
    _m("drop_clr_on_read", "assign drop_clr   = we_q[11];", "assign drop_clr   = we_q[11] | sel_q[11];"),
    _m("drop_clr_wrong_register", "assign drop_clr   = we_q[11];", "assign drop_clr   = we_q[10];"),
    _m("tx_fifo_write_wrong_register", "assign tx_wr_en   = we_q[12];", "assign tx_wr_en   = we_q[13];"),
    _m("tx_fifo_data_msb_lost", "assign tx_wr_data = wd_q[7:0];", "assign tx_wr_data = {1'b0, wd_q[6:0]};"),
    _m("tx_send_ignores_bit0", "assign tx_send    = we_q[13] & wd_q[0];", "assign tx_send    = we_q[13];"),
    _m("tx_append_wrong_bit", "assign tx_append  = wd_q[1];", "assign tx_append  = wd_q[2];"),
    _m("tx_abort_wrong_bit", "assign tx_abort   = we_q[13] & wd_q[2];", "assign tx_abort   = we_q[13] & wd_q[3];"),
    _m("tx_flush_wrong_bit", "assign tx_flush   = we_q[13] & wd_q[3];", "assign tx_flush   = we_q[13] & wd_q[2];"),
    _m("tx_abort_ignores_bit", "assign tx_abort   = we_q[13] & wd_q[2];", "assign tx_abort   = we_q[13];"),
    # bus timing
    _m("ready_always_high", "assign ready      = ~rwait;", "assign ready      = 1'b1;"),
    _m("rdata_not_held", "if (rwait) rdata <= rd_n;", "rdata <= rd_n;"),
    _m("read_decode_aliases", "(16'd1 << raddr)", "(16'd1 << raddr[2:0])"),
    # interrupts
    _m("irq_outputs_swapped", "assign irq        = {irq_flt_en & flt, irq_ev_en & nonempty};", "assign irq        = {irq_ev_en & nonempty, irq_flt_en & flt};"),
    _m("irq_ignores_enable", "irq_ev_en & nonempty}", "nonempty}"),
    _m("fault_misses_line_low", "wire        flt      = ev_overflow | line_low_long |", "wire        flt      = ev_overflow |"),
    _m("fault_misses_tx_overflow", "line_low_long | tx_overflow | tx_wr_rejected", "line_low_long | tx_wr_rejected"),
    _m("fault_misses_mode_rejected", "tx_wr_rejected | tx_mode_rejected;", "tx_wr_rejected;"),
    _m("fault_misses_ev_overflow", "wire        flt      = ev_overflow | line_low_long", "wire        flt      = line_low_long"),
    # reset
    _m("run_not_reset", "run <= 1'b0;  mode <= 2'd0;", "run <= run;  mode <= 2'd0;"),
    _m("mode_not_reset", "run <= 1'b0;  mode <= 2'd0;", "run <= 1'b0;  mode <= mode;"),
    _m("ev_overflow_not_reset", "ev_overflow <= 1'b0;  ts_hi_l <= 8'd0;", "ev_overflow <= ev_overflow;  ts_hi_l <= 8'd0;"),
    _m("ts_hi_not_reset", "ev_overflow <= 1'b0;  ts_hi_l <= 8'd0;", "ev_overflow <= 1'b0;  ts_hi_l <= ts_hi_l;"),
    _m("baud_not_reset", "baud_inc <= 32'd0;  line_cfg <= 3'd0;", "baud_inc <= baud_inc;  line_cfg <= 3'd0;"),
]


@pytest.mark.mutation
def test_regs_mutants(seed):
    """Every mutant must make a cocotb test fail (tb/common/mutate.py): Verilator, 100 MHz."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("regs_mut", "verilator", tag, seed=seed, **_args("fast", sources=sources, extra_env=mutation_env()))

    mutants = MUTANTS
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")      # development aid: comma-separated names
    if only:
        mutants = [m for m in MUTANTS if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    check_mutants(module="regs", files=RTL_FILES, mutants=mutants, run=run, workers=6)
