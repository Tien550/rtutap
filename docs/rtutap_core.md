# rtutap_core

Source: `rtl/rtutap_core.v` (wires `baud_gen`, `uart_rx`, `timestamp`, `frame_detector`, `tx_path`, `event_fifo`, `regs`). Tests: `tb/rtutap_core/` (`core_top.v` = the core on a modelled RS-485 pair, `tb_rtutap_core.py`).
Register map: [registers.md](registers.md) (normative). Plan and decisions: [phase5_plan.md](phase5_plan.md). Native synthesis: [synth_native.md](synth_native.md).

```text
 rs485_rxd ─► uart_rx ─► frame_detector ─┐
 timestamp (TS_ROLLOVER) ────────────────┼─► merge (AND-OR, grants) ─► event_fifo (256×64, 2 M9K) ─► regs ─► EVENT_LO / HI
 tx_path (TX_DONE) ──────────────────────┘                                    └─ dropped ─► frame_detector.ev_dropped
 regs ─► TX_FIFO / TX_CTRL ─► tx_path ─► uart_tx + auto_de ─► rs485_txd, rs485_de        regs ─► irq[1:0]
```

## Ports

| Port | Meaning |
|---|---|
| `CLK_HZ` (parameter) | Core clock in Hz (default 100 MHz); read back through the CLK_HZ register. |
| `clk`, `rst` | Synchronous active-high reset of the whole core. |
| `rs485_rxd`, `rs485_txd`, `rs485_de` | The transceiver pins. **`rs485_de` is `tx_path.de` with nothing in between** (the platform wrapper must not add logic). `/RE` of the transceiver stays enabled (SPEC §2). |
| `mode_sw[1:0]`, `sw2_pin` | Phase 7b: the hardware mode switches `{PIN_22, PIN_21}` and the button SW2 (asynchronous inputs, pull-ups outside; `mode_ctrl` synchronizes and debounces them: docs/mode_ctrl.md). `MODE_PRE_BITS` (14) and `MODE_DEB_TICKS` (default for 20 ms from `CLK_HZ`: 123 at 100 MHz) |
| `addr[3:0]`, `wdata`, `we`, `re`, `rdata`, `ready` | Register bus, protocol in registers.md (APB mapping: pready = ready, one wait state per read). |
| `irq[1:0]` | Level interrupts: events available, fault (registers.md). |

## Structure and rules

- **`CTRL.run`**: `core_rst <= rst | ~run` (registered); everything except `regs` is in that reset, i.e. with `run = 0` the detector, `tx_path`, UART, timestamp and both FIFOs are held in reset: no events, the timestamp stays 0, a send command does nothing. `bus_idle`
  (hence any transmission) waits for t3.5 of silence after `run` rises, measured with the configuration written before (cold start, frame_detector.md).
- **Mode seen by `tx_path`** is `mode_eff = run ? mode_applied : SNIFF` (combinational AND of flops; `mode_applied` comes from `mode_ctrl`: the hardware switches, or `CTRL.mode` at switch position 00). The DE gate inside `tx_path` is `de_core & (mode_eff == ADAPTER)`. **The TX pin is held high outside ADAPTER:** `rs485_txd = tx_txd | (mode_eff != ADAPTER)` (the LOOPBACK mux keeps using the raw `tx_txd`). **`make prove-de`** proves `rs485_de == 0` for every internal state unless `CTRL.mode == ADAPTER` and `run == 1` (all modes with
  `run = 0`/`1`, `mode 01` with `run = 0`); the mutants of this gate go through the proof too.
- **LOOPBACK** (mode 10): the receiver input is `tx_path.txd` instead of `rs485_rxd`; the DE gate keeps the pin low.
- **Event merge:** `frame_detector` > TX_DONE > TS_ROLLOVER by the grants (`tx.ev_grant = ~det_v`, `ts.ev_grant = ~det_v & ~tx_v`, docs/timestamp.md), so the three valids are mutually exclusive and the words are gated and ORed (no mux): one push per clock into `event_fifo`.
  OVERFLOW events are made inside `event_fifo`.
- Clock domains: one (`clk`). No tri-states, no vendor primitives.

## Tests (`make test-rtutap_core`; cells (CLK_HZ, baud, parity, stop): fast = (12 MHz, 9600, E, 1), (12 MHz, 115200, N, 1), (12 MHz, 38400, O, 2) on Verilator; smoke = (12 MHz, 19200, E, 1) on Icarus; full adds (48 MHz, 38400), (100 MHz, 9600 / 115200), (12 MHz, 19200 N2))

**1200 baud is not in the core matrix** (decision 2026-10-25): the 12 MHz / 1200 baud cell alone took 1094 s wall (18 of the 30 minutes of the test phase of the end-of-Phase-5 gate), while the logic of the core does not depend on the baud, only its units do. 1200 baud stays covered where it matters: `frame_detector` (thresholds, overrides, EOF timing, `make test-full` cell 12 MHz / 1200), `uart_rx`, `uart_tx`, `tx_path` (12 MHz / 1200 cells).

**TIMING override range (found by that cell):** the T15 / T35 override registers are 16 bit in µs (SPEC §3, registers.md): at most 65.535 ms. The automatic t3.5 at 1200 baud is 32 ms (11-bit characters), 35 ms with 12-bit characters, so an override can be at most about 2.0 × (1.8 × for 12-bit characters) the automatic value there. The failure was a **test parameter bug**: `timing_override_registers` asked for 2.2 × t3.5 = 70 ms, which does not fit the register (the bus write of a value above 32 bits raised in the simulator). The RTL and the SPEC range are correct and sufficient (no Modbus use case needs a t3.5 above 65 ms; 1200 baud t3.5 is 32 ms); the test now uses 1.9 ×, which fits at every baud. The limit is documented in registers.md (TIMING).

Everything goes through the register bus (the way firmware will). Events are read with EVENT_LO / EVENT_HI by a collector coroutine, written to `~/.cache/rtutap/reports/core_<test>_<clk>kHz_<baud>.txt` (one 64-bit word per line), and decoded by the reference decoder `tb/common/evdecode.py`.
**The `host/` decoder (Phase 6) must decode the same dumps; whether the tb decoder stays as a cross-check is decided then.**

| Test | What it checks |
|---|---|
| `registers_and_cold_start` | VERSION, CLK_HZ, reset state with `run = 0` (STATUS 0, timestamp stays 0), `run` starts the timestamp, first `bus_idle` t3.5 after `run`, CTRL / LINE_CFG read-back, STATUS.run |
| `sniff_modbus_traffic` | request / response transactions with random function codes, turnaround 1.2 … 3 × t3.5, injected bad CRC / parity error / stop-bit error / short frame / gap violation: decoded frames = what the bus model sent (data, crc_ok, EOF and BYTE flags, counts), SOF / EOF timestamps within the quantisation, response time, no TX activity, DROP_COUNT 0 |
| `adapter_send_and_response` | ADAPTER: FIFO bytes + `send` (with and without `append_crc`) → wire bytes (CRC low byte first), DE lead / tail as programmed (6 / 4 ticks), STATUS before / after send, own frames with `own_tx` on every BYTE, TX_DONE (flags 0, aux = length), the remote response decoded as a normal frame |
| `adapter_abort_collision_and_echo` | TX_CTRL abort while the bus is busy (TX_DONE aborted, DE never rose), echo muted: `echo_missing` + aborted after one character, the same with `CTRL.echo_off`: complete, no flags; a remote character on top of our frame: collision + aborted |
| `loopback_mode` | LOOPBACK: own frame with valid CRC and TX_DONE through the internal loop, DE pin low, remote traffic ignored |
| `overflow_with_slow_reader` (baud ≥ 19200) | a 300-byte frame passes while nobody reads: FIFO full, drops counted (DROP_COUNT, STATUS.ev_overflow, irq[1]); after the reader resumes the OVERFLOW event sits at the hole (aux = DROP_COUNT), events before / after are exact, `EOF.overflow_in_frame`, W1C of the flag, DROP_COUNT clear, the next frame is intact |
| `interrupts_and_line_low` | irq[0] follows `ev_nonempty`, drains to 0; a bus held low > t3.5: STATUS.line_low_long and irq[1], both fall on release; the held-low line is one break character |
| `run_gating_and_reconfiguration` | `run = 0` empties the event FIFO and blocks bus traffic and commands even in ADAPTER; `run = 0` during a frame drops DE within a few clocks; another line format + `run = 1` works from a clean cold start |
| `mode_safety_through_registers` | SNIFF, reserved mode, LOOPBACK: hammering FIFO / send / abort / flush / CTRL (also `run = 0` with ADAPTER selected) never raises DE (txd stays idle outside LOOPBACK); the per-clock DE monitor on `mode_eff` runs in **every** test |
| `timing_override_registers` | TIMING register: T35 override keeps characters 1.5 × t3.5 apart in one frame and splits at the overridden value; T15 override flags a gap the automatic value would not |
| `event_grant_priority_at_the_core` | a pending TX_DONE and a pending TS_ROLLOVER are forced (deposit) in the clock where the detector emits SOF / BYTE / EOF: detector events intact, TX_DONE then TS_ROLLOVER, once each |
| `power_up_without_reset` | every register of every module 0 and no reset pulse: DE low, txd high, no irq, configuration and `run` work, a frame is received |
| `test_prove_de_core` | `scripts/prove_de.sh core` |

## Mutation check (`make mutate-rtutap_core`: whole bench in the cell (12 MHz, 38400, O, 2), Verilator; the DE-gate and TX-hold mutants also go through the SAT proof)

**52/52 caught (wall 1290 s, 6 workers; Phase 7b: 52 mutants, 13 added for the mode switch wiring, the TX hold and the STATUS fields)**. The `mode_eff_*` and `txd_hold_*` mutants (and the DE / TX gate of every other mode) are also rejected by the SAT proof (`test_prove_de_core_mutants`), which additionally rejects two mutants no simulation can reach (`mode_eff_reserved_is_adapter`: the applied mode is never 11; `txd_hold_ignores_run`: `tx_path` is in reset with `run = 0`).

| Mutant | Caught by |
|---|---|
| `mode_eff_ignores_run` | run_gating_and_reconfiguration, mode_safety_through_registers |
| `mode_eff_run_inverted` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, run_gating_and_reconfiguration, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `mode_eff_always_adapter` | loopback_mode, run_gating_and_reconfiguration, mode_safety_through_registers, hardware_switch_modes |
| `mode_eff_loopback_is_adapter` | loopback_mode, mode_safety_through_registers, hardware_switch_modes |
| `txd_hold_removed` | loopback_mode, hardware_switch_modes |
| `txd_hold_loopback_leaks` | loopback_mode, hardware_switch_modes |
| `txd_hold_inverted` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, run_gating_and_reconfiguration, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `run_does_not_reset_core` | registers_and_cold_start, run_gating_and_reconfiguration |
| `loopback_uses_reserved_code` | loopback_mode, hardware_switch_modes |
| `loopback_never` | loopback_mode, hardware_switch_modes |
| `loopback_always` | sniff_modbus_traffic, adapter_send_and_response, adapter_abort_collision_and_echo, overflow_with_slow_reader, interrupts_and_line_low, run_gating_and_reconfiguration, timing_override_registers, event_grant_priority_at_the_core, power_up_without_reset |
| `echo_check_inverted` | adapter_abort_collision_and_echo |
| `abort_and_flush_swapped` | adapter_abort_collision_and_echo, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `mode_abort_not_connected` | switch_leaves_adapter_mid_frame |
| `tx_idle_always` | switch_leaves_adapter_mid_frame |
| `tx_idle_never` | switch_leaves_adapter_mid_frame |
| `mode_switch_not_connected` | hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `mode_switch_pins_swapped` | hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `button_not_connected` | button_in_status |
| `ctrl_mode_not_connected` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, run_gating_and_reconfiguration, hardware_switch_modes |
| `status_sw_db_not_connected` | hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `status_applied_not_connected` | hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `status_pending_not_connected` | hardware_switch_modes (after the test was strengthened; the other 51 in the full run, this one re-run alone) |
| `status_button_not_connected` | button_in_status |
| `append_crc_always` | adapter_send_and_response |
| `append_crc_never` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, hardware_switch_modes |
| `receiver_line_cfg_zero` | sniff_modbus_traffic, adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, run_gating_and_reconfiguration, timing_override_registers, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `transmitter_line_cfg_zero` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, run_gating_and_reconfiguration, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `t15_t35_overrides_swapped` | timing_override_registers |
| `detector_baud_zero` | registers_and_cold_start, sniff_modbus_traffic, interrupts_and_line_low |
| `de_lead_tail_swapped` | adapter_send_and_response, switch_leaves_adapter_mid_frame |
| `own_tx_not_connected` | adapter_send_and_response, loopback_mode, hardware_switch_modes |
| `ev_dropped_not_connected` | overflow_with_slow_reader |
| `txd_pin_stuck_high` | adapter_send_and_response, adapter_abort_collision_and_echo, run_gating_and_reconfiguration, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `tx_ignores_bus_idle` | adapter_abort_collision_and_echo |
| `merge_detector_word_ungated` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, event_grant_priority_at_the_core, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `merge_tx_word_ungated` | sniff_modbus_traffic, adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, overflow_with_slow_reader, interrupts_and_line_low, run_gating_and_reconfiguration, timing_override_registers, event_grant_priority_at_the_core, power_up_without_reset, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `merge_misses_rollover` | event_grant_priority_at_the_core |
| `merge_misses_tx_done` | adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, event_grant_priority_at_the_core, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `rollover_grant_ignores_tx_done` | event_grant_priority_at_the_core |
| `rollover_grant_always` | event_grant_priority_at_the_core |
| `tx_done_grant_always` | event_grant_priority_at_the_core |
| `timestamp_not_in_reset_with_run` | registers_and_cold_start |
| `event_fifo_not_in_reset_with_run` | run_gating_and_reconfiguration |
| `drop_count_not_connected` | overflow_with_slow_reader |
| `pop_not_connected` | sniff_modbus_traffic, adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, overflow_with_slow_reader, interrupts_and_line_low, run_gating_and_reconfiguration, timing_override_registers, event_grant_priority_at_the_core, power_up_without_reset, hardware_switch_modes, switch_leaves_adapter_mid_frame |
| `drop_clear_not_connected` | overflow_with_slow_reader |
| `timestamp_register_stuck` | registers_and_cold_start |
| `line_low_not_connected` | interrupts_and_line_low |
| `tx_state_not_connected` | adapter_send_and_response |
| `tx_fifo_count_not_connected` | adapter_send_and_response |
| `bus_idle_not_in_status` | registers_and_cold_start, sniff_modbus_traffic, adapter_send_and_response, adapter_abort_collision_and_echo, loopback_mode, overflow_with_slow_reader, interrupts_and_line_low, run_gating_and_reconfiguration, mode_safety_through_registers, timing_override_registers, event_grant_priority_at_the_core, power_up_without_reset, hardware_switch_modes, switch_leaves_adapter_mid_frame |

## Synthesis

Native (Supra) numbers of the whole core: [synth_native.md](synth_native.md); generic Yosys: `make synth`.
