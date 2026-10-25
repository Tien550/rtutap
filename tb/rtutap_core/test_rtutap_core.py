"""pytest wrapper: rtutap_core on the modelled RS-485 pair (core_top.v). A cell is (CLK_HZ, BAUD, PAR, STOP2): fast = Verilator, smoke = Icarus (reduced), full = more cells.
Mutation check: marker `mutation`, see MUTANTS."""

import os
import subprocess
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import REPO, run_cocotb

TB_DIR = Path(__file__).resolve().parent
RTL_FILES = ["rtl/baud_gen.v", "rtl/uart_rx.v", "rtl/uart_tx.v", "rtl/crc16_modbus.v", "rtl/timestamp.v", "rtl/frame_detector.v",
             "rtl/auto_de.v", "rtl/tx_path.v", "rtl/event_fifo.v", "rtl/regs.v", "rtl/mode_ctrl.v", "rtl/rtutap_core.v"]
SOURCES = RTL_FILES + ["tb/rtutap_core/core_top.v"]

# (CLK_HZ, BAUD, PAR, STOP2): parity 0 none, 1 even, 2 odd
FAST_CELLS = [(12_000_000, 9600, 1, 0), (12_000_000, 115200, 0, 0), (12_000_000, 38400, 2, 1)]
SMOKE_CELLS = [(12_000_000, 19200, 1, 0)]
# 1200 baud is not in the core matrix (cost: the 12 MHz / 1200 cell alone took 1094 s of wall time, 18 of the 30 minutes of the test phase); it stays covered at
# frame_detector level (thresholds, overrides, EOF timing at 1200 baud) and in uart_rx / uart_tx / tx_path. Decision 2026-10-25, docs/rtutap_core.md.
FULL_CELLS = [(48_000_000, 38400, 2, 1), (100_000_000, 9600, 1, 0), (100_000_000, 115200, 0, 0), (12_000_000, 19200, 0, 1)]


def cell_id(cell):
    return f"{cell[0] // 1_000_000}MHz-{cell[1]}-p{cell[2]}s{cell[3]}"


def _args(cell, mode, sources=SOURCES, extra_env=None, only=None):
    clk_hz, baud, par, stop2 = cell
    return dict(
        toplevel="core_top",
        sources=sources,
        cocotb_module="tb_rtutap_core",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz), "CLK_HZ": clk_hz},
        env={"CLK_HZ": clk_hz, "BAUD": baud, "PAR": par, "STOP2": stop2, "MODE": mode,
             **({"COCOTB_TEST_FILTER": only} if only else {}), **(extra_env or {})},
    )


def _run(sim, cell, mode, seed):
    run_cocotb(module="rtutap_core", sim=sim, tag=f"{cell_id(cell)}_{mode}", seed=seed, **_args(cell, mode))


@pytest.mark.parametrize("cell", FAST_CELLS, ids=cell_id)
def test_rtutap_core(cell, seed):
    _run("verilator", cell, "fast", seed)


@pytest.mark.parametrize("cell", SMOKE_CELLS, ids=cell_id)
def test_rtutap_core_icarus_smoke(cell, seed):
    """Icarus is ~15x slower: cross-simulator check on a reduced workload."""
    _run("icarus", cell, "smoke", seed)


@pytest.mark.full
@pytest.mark.parametrize("cell", FULL_CELLS, ids=cell_id)
def test_rtutap_core_matrix(cell, seed):
    _run("verilator", cell, "full", seed)


def test_prove_de_core():
    """rs485_de is 0 and rs485_txd is 1 for every internal state unless the applied mode is ADAPTER and run == 1 (scripts/prove_de.sh core, Yosys SAT)."""
    r = subprocess.run(["bash", "scripts/prove_de.sh", "core"], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


RTL = "rtl/rtutap_core.v"
MUT_CELL = (12_000_000, 38400, 2, 1)         # odd parity + 2 stop bits, fixed 750 / 1750 us timings, cheap to simulate


def _m(name, old, new):
    return (name, RTL, (old, new))


# the DE-gate mutants are also run through the SAT proof (test_prove_de_core_mutants), which must reject every one of them
GATE_MUTANTS = [
    _m("mode_eff_ignores_run", "wire [1:0]  mode_eff = run ? mode_applied : 2'b00;", "wire [1:0]  mode_eff = mode_applied;"),
    _m("mode_eff_run_inverted", "wire [1:0]  mode_eff = run ? mode_applied : 2'b00;", "wire [1:0]  mode_eff = run ? 2'b00 : mode_applied;"),
    _m("mode_eff_always_adapter", "wire [1:0]  mode_eff = run ? mode_applied : 2'b00;", "wire [1:0]  mode_eff = 2'b01;"),
    _m("mode_eff_loopback_is_adapter", "wire [1:0]  mode_eff = run ? mode_applied : 2'b00;", "wire [1:0]  mode_eff = run ? (mode_applied == 2'b10 ? 2'b01 : mode_applied) : 2'b00;"),
    _m("txd_hold_removed", "assign rs485_txd = tx_txd | (mode_eff != 2'b01);", "assign rs485_txd = tx_txd;"),
    _m("txd_hold_loopback_leaks", "assign rs485_txd = tx_txd | (mode_eff != 2'b01);", "assign rs485_txd = tx_txd | (mode_eff == 2'b00);"),
    _m("txd_hold_inverted", "assign rs485_txd = tx_txd | (mode_eff != 2'b01);", "assign rs485_txd = tx_txd | (mode_eff == 2'b01);"),
]
# gate mutants that no simulation can reach (the applied mode is never 11, tx_path is in reset with run = 0) but the SAT proof must reject: proof only
PROOF_ONLY_MUTANTS = [
    _m("mode_eff_reserved_is_adapter", "wire [1:0]  mode_eff = run ? mode_applied : 2'b00;", "wire [1:0]  mode_eff = run ? (mode_applied == 2'b11 ? 2'b01 : mode_applied) : 2'b00;"),
    _m("txd_hold_ignores_run", "assign rs485_txd = tx_txd | (mode_eff != 2'b01);", "assign rs485_txd = tx_txd | (mode_applied != 2'b01);"),
]

MUTANTS = GATE_MUTANTS + [
    _m("run_does_not_reset_core", "always @(posedge clk) core_rst <= rst | ~run;", "always @(posedge clk) core_rst <= rst;"),
    _m("loopback_uses_reserved_code", "wire        rx_in = (mode_eff == 2'b10) ? tx_txd : rs485_rxd;", "wire        rx_in = (mode_eff == 2'b11) ? tx_txd : rs485_rxd;"),
    _m("loopback_never", "wire        rx_in = (mode_eff == 2'b10) ? tx_txd : rs485_rxd;", "wire        rx_in = rs485_rxd;"),
    _m("loopback_always", "wire        rx_in = (mode_eff == 2'b10) ? tx_txd : rs485_rxd;", "wire        rx_in = tx_txd;"),
    _m("echo_check_inverted", ".echo_check(~echo_off)", ".echo_check(echo_off)"),
    _m("abort_and_flush_swapped", ".cmd_abort(tx_abort | mode_abort), .cmd_flush(tx_flush)", ".cmd_abort(tx_flush), .cmd_flush(tx_abort | mode_abort)"),
    _m("mode_abort_not_connected", ".cmd_abort(tx_abort | mode_abort)", ".cmd_abort(tx_abort)"),
    _m("tx_idle_always", "assign tx_idle = (tx_state == 3'd0);", "assign tx_idle = 1'b1;"),
    _m("tx_idle_never", "assign tx_idle = (tx_state == 3'd0);", "assign tx_idle = 1'b0;"),
    _m("mode_switch_not_connected", ".sw_pins(mode_sw)", ".sw_pins(2'b00)"),
    _m("mode_switch_pins_swapped", ".sw_pins(mode_sw)", ".sw_pins({mode_sw[0], mode_sw[1]})"),
    _m("button_not_connected", ".btn_pin(sw2_pin)", ".btn_pin(1'b1)"),
    _m("ctrl_mode_not_connected", ".ctrl_mode(ctrl_mode), .tx_idle(tx_idle)", ".ctrl_mode(2'b00), .tx_idle(tx_idle)"),
    _m("status_sw_db_not_connected", ".sw_db(sw_db), .mode_applied(mode_applied), .mode_pending", ".sw_db(2'b00), .mode_applied(mode_applied), .mode_pending"),
    _m("status_applied_not_connected", ".sw_db(sw_db), .mode_applied(mode_applied), .mode_pending", ".sw_db(sw_db), .mode_applied(2'b00), .mode_pending"),
    _m("status_pending_not_connected", ".mode_pending(mode_pending), .btn_pressed", ".mode_pending(1'b0), .btn_pressed"),
    _m("status_button_not_connected", ".mode_pending(mode_pending), .btn_pressed(btn_pressed)", ".mode_pending(mode_pending), .btn_pressed(1'b0)"),
    _m("append_crc_always", ".cmd_append_crc(tx_append)", ".cmd_append_crc(1'b1)"),
    _m("append_crc_never", ".cmd_append_crc(tx_append)", ".cmd_append_crc(1'b0)"),
    _m("receiver_line_cfg_zero", ".rxd(rx_in), .line_cfg(line_cfg)", ".rxd(rx_in), .line_cfg(3'd0)"),
    _m("transmitter_line_cfg_zero", ".mode(mode_eff), .line_cfg(line_cfg)", ".mode(mode_eff), .line_cfg(3'd0)"),
    _m("t15_t35_overrides_swapped", ".baud_inc(baud_inc), .t15_ovr(t15_ovr), .t35_ovr(t35_ovr),", ".baud_inc(baud_inc), .t15_ovr(t35_ovr), .t35_ovr(t15_ovr),"),
    _m("detector_baud_zero", ".line_cfg(line_cfg), .baud_inc(baud_inc), .t15_ovr", ".line_cfg(line_cfg), .baud_inc(32'd0), .t15_ovr"),
    _m("de_lead_tail_swapped", ".line_cfg(line_cfg), .de_lead(de_lead), .de_tail(de_tail)", ".line_cfg(line_cfg), .de_lead(de_tail), .de_tail(de_lead)"),
    _m("own_tx_not_connected", ".own_tx(tx_own), .ev_dropped(ev_dropped)", ".own_tx(1'b0), .ev_dropped(ev_dropped)"),
    _m("ev_dropped_not_connected", ".own_tx(tx_own), .ev_dropped(ev_dropped)", ".own_tx(tx_own), .ev_dropped(1'b0)"),
    _m("txd_pin_stuck_high", "assign rs485_txd = tx_txd | (mode_eff != 2'b01);", "assign rs485_txd = 1'b1;"),
    _m("tx_ignores_bus_idle", ".bus_idle(bus_idle), .rx_valid(rx_valid)", ".bus_idle(1'b1), .rx_valid(rx_valid)"),
    _m("merge_detector_word_ungated", "({64{det_v}} & det_word)", "det_word"),
    _m("merge_tx_word_ungated", "({64{tx_v}} & tx_word)", "tx_word"),
    _m("merge_misses_rollover", "wire        in_v    = det_v | tx_v | roll_v;", "wire        in_v    = det_v | tx_v;"),
    _m("merge_misses_tx_done", "wire        in_v    = det_v | tx_v | roll_v;", "wire        in_v    = det_v | roll_v;"),
    _m("rollover_grant_ignores_tx_done", ".ev_grant(~det_v & ~tx_v),", ".ev_grant(~det_v),"),
    _m("rollover_grant_always", ".ev_grant(~det_v & ~tx_v),", ".ev_grant(1'b1),"),
    _m("tx_done_grant_always", ".ev_grant(~det_v), .ev_valid(tx_v)", ".ev_grant(1'b1), .ev_valid(tx_v)"),
    _m("timestamp_not_in_reset_with_run", ".clk(clk), .rst(core_rst), .ev_grant(~det_v & ~tx_v),", ".clk(clk), .rst(rst), .ev_grant(~det_v & ~tx_v),"),
    _m("event_fifo_not_in_reset_with_run", ".clk(clk), .rst(core_rst), .in_v(in_v)", ".clk(clk), .rst(rst), .in_v(in_v)"),
    _m("drop_count_not_connected", ".ev_head(ev_head), .ev_nonempty(ev_nonempty), .drop_count(drop_count)", ".ev_head(ev_head), .ev_nonempty(ev_nonempty), .drop_count(16'd0)"),
    _m("pop_not_connected", ".ts(ts), .pop(ev_pop), .drop_clr(drop_clr)", ".ts(ts), .pop(1'b0), .drop_clr(drop_clr)"),
    _m("drop_clear_not_connected", ".pop(ev_pop), .drop_clr(drop_clr)", ".pop(ev_pop), .drop_clr(1'b0)"),
    _m("timestamp_register_stuck", ".ts(ts), .line_low_long(line_low)", ".ts(40'd0), .line_low_long(line_low)"),
    _m("line_low_not_connected", ".ts(ts), .line_low_long(line_low)", ".ts(ts), .line_low_long(1'b0)"),
    _m("tx_state_not_connected", ".tx_state(tx_state)", ".tx_state(3'd0)"),
    _m("tx_fifo_count_not_connected", ".tx_fifo_count(tx_count)", ".tx_fifo_count(9'd0)"),
    _m("bus_idle_not_in_status", ".bus_idle(bus_idle), .tx_state(tx_state)", ".bus_idle(1'b0), .tx_state(tx_state)"),
]


def _only(mutants):
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")      # development aid: comma-separated names
    if only:
        mutants = [m for m in mutants if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    return mutants


@pytest.mark.mutation
def test_rtutap_core_mutants(seed):
    """Every mutant must make a cocotb test fail (tb/common/mutate.py): the whole core bench in the MUT_CELL, Verilator."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("rtutap_core_mut", "verilator", tag, seed=seed, **_args(MUT_CELL, "fast", sources=sources, extra_env=mutation_env()))

    check_mutants(module="rtutap_core", files=RTL_FILES, mutants=_only(MUTANTS), run=run, workers=6)


@pytest.mark.mutation
def test_prove_de_core_mutants():
    """The SAT proof of the core must reject every damaged DE gate (mode path)."""
    from common.mutate import _apply
    from common.simrun import CACHE
    work = CACHE / "mutants" / "prove_de_core"
    work.mkdir(parents=True, exist_ok=True)
    bad = []
    for name, f, edits in _only(GATE_MUTANTS + PROOF_ONLY_MUTANTS):
        p = work / f"{name}.v"
        p.write_text(_apply((REPO / f).read_text(), edits, name))
        r = subprocess.run(["bash", "scripts/prove_de.sh", "core", str(p)], cwd=REPO, capture_output=True, text=True,
                           env=dict(os.environ, PROVE_OUT=str(work / name)))
        if r.returncode == 0:
            bad.append(f"{name}: the proof passed on a damaged gate")
    assert not bad, "; ".join(bad)
