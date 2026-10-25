# mode_ctrl — hardware mode switches and the applied mode (Phase 7b)

Source: `rtl/mode_ctrl.v` (instantiated by `rtl/rtutap_core.v`). Tests: `tb/mode_ctrl/` (`mode_ctrl_top.v`, `tb_mode_ctrl.py`, `test_mode_ctrl.py`); core level: `tb/rtutap_core/` (`hardware_switch_modes`,
`switch_leaves_adapter_mid_frame`, `button_in_status`); pins: `tb/platform/`. Plan and decisions: [phase7b_plan.md](phase7b_plan.md) (D1-D7 approved by the owner 2026-10-26). Register view: STATUS in [registers.md](registers.md).

## Behaviour

Pins `MODE0 = PIN_21`, `MODE1 = PIN_22` (internal pull-ups, switch/jumper to GND), read as `sw = {PIN_22, PIN_21}`:

| sw | mode |
|---|---|
| `11` (open) | SNIFF (default, safest) |
| `01` | ADAPTER |
| `10` | LOOPBACK |
| `00` | software control: `CTRL.mode` (reserved value 11 = SNIFF); until the Phase 6 PC protocol exists the firmware writes SNIFF |

For every other position `CTRL.mode` is ignored. `mode_applied` is the one mode the core uses (DE gate, TX hold, LOOPBACK mux, STATUS); `mode_eff = run ? mode_applied : SNIFF`.

- **Synchronizer + debounce:** 2 FF per pin, then the value must be unchanged for `DEB_TICKS` ticks of a free-running prescaler before it becomes `sw_db` (reset value `11`). The prescaler is a maximal-length
  XNOR LFSR of `PRE_BITS` bits (14 bits: 16383 clocks = 163.8 us at 100 MHz; tick when the register is 0), `DEB_TICKS` = 123 gives **20.0 .. 20.2 ms** (accepted at the 123rd tick after the change: stable for at least 122 and at
  most 123 ticks, + 3 clocks of synchronizer). A glitch shorter than 122 ticks, or skewed edges of the two pins (the intermediate value never lasts 20 ms), changes nothing. SW2 (PIN_29) has only a 2-FF synchronizer
  (`btn_pressed = ~b2`). **Why an LFSR:** the first version (one 21-bit counter with a comparator, `DEBOUNCE_CLKS` = 2 000 000) cost about 45 LUT4 and the complete design reached 1482 LUT4 (> 1478) with seeds at 105.8 / 77.3 MHz and one
  failed route (docs/phase7b_plan.md); the LFSR + 7-bit stable counter costs about 25.
- **Slow in:** `applied != ADAPTER`: `applied` follows `desired_db` (the decoded `sw_db`, or `CTRL.mode` at 00) at once, except that entering ADAPTER also needs the synchronized pins (unfiltered, stable for 2 clocks) to agree.
- **Fast out (D1):** while `applied == ADAPTER`, as soon as the synchronized pins (stable for 2 clocks, no 20 ms) no longer ask for ADAPTER, `abort_req` goes to `tx_path.cmd_abort` (OR with `TX_CTRL.abort`): the
  transmitter stops exactly at the end of the current character, sends the tail, DE falls, `tx_idle` rises, and only then `applied` leaves ADAPTER (to `desired_db`, or to SNIFF when the debounced value still says ADAPTER;
  LOOPBACK then follows after the debounce). If `tx_idle` does not come, or `desired_db` already left ADAPTER (the debounce time is over, or `CTRL.mode` changed in software mode) `applied` leaves at once
  (the same clock for software changes; `tx_path`'s own "mode left ADAPTER" abort is the backstop). A pin change shorter than 2 clocks does nothing; one of 2 clocks aborts (use an RC filter on the PCB).
- Cost of the quiesce: DE can stay on for at most the rest of one character plus the tail (about 1.2 ms at 9600 baud) after the switch moved; the pin is never driven in a non-ADAPTER *applied* mode.
- `mode_pending` (STATUS[25]) = `applied != desired_db` or a debounce is running. Power-up and reset: `applied = SNIFF`, `sw_db = 11`, no abort; an all-zero state (no reset) is SNIFF as well.

## Pin safety (the rule, and what is proved)

`rs485_de = de_core & (mode_eff == ADAPTER)` (tx_path, unchanged) and **`rs485_txd = tx_txd | (mode_eff != ADAPTER)`** (rtutap_core; the LOOPBACK path uses the raw `tx_txd` internally, so LOOPBACK works and the TX pin idles high).

`make prove-de` (Yosys SAT, `sat -seq 1`, every flop output free):
- **P1** (`prove_de.sh core`): applied mode 00 / 10 / 11 with `run` 0 or 1, and applied 01 with `run = 0`: `rs485_de = 0` **and** `rs485_txd = 1` for every internal state, hence for every `CTRL` register value, every switch value and
  every state of the debounce/quiesce logic; applied 01 with `run = 1`: DE CAN be 1 and TXD CAN be 0 (non-vacuity, both checked). The core mutants of the gate and of the TX hold are run through the same proof.
- **P2** (`prove_de.sh mode`): for every state, `applied_next == ADAPTER => applied == ADAPTER or desired_db == ADAPTER`, and `desired_db == ADAPTER => sw_db == 01 or (sw_db == 00 and CTRL.mode == ADAPTER)`
  (`chk_next_ok`, `chk_desired_ok`). The statement "the pin follows the switch" is the conjunction of P1, P2 and the simulation of the time-based part (sync, debounce, quiesce), which SAT does not cover.
  There is no single combinational statement over the raw pins: the debounce and the quiesce are intentional delays.

## Tests (`make test-mode_ctrl`)

Cocotb, prescaler 4 bits (15 clocks) x 13 ticks (Verilator), x 6 ticks (Icarus smoke), the real 14 bits x 123 ticks in a `full` cell: `power_up_and_reset`, `decode_table_and_ctrl_mode` (all positions x all CTRL.mode values), `debounce_slow_in` (glitches of every length,
skewed pins, acceptance window of (DEBT-1)*15+4 .. DEBT*15+6 clocks), `fast_out_quiesce`, `fast_out_forced_after_debounce`, `leave_to_loopback_via_sniff`, `software_mode` (incl. pin flicker), `pending_and_button`, `random_against_model` (40 000 clocks with random resets against a cycle
model written from this document, LFSR phase included), `real_clock_20ms`, and the SAT check P2. Mutation check: `make mutate-mode_ctrl` (results below).

## Mutation results (`make mutate-mode_ctrl`)

**45/45 caught (wall 106 s, 6 workers)**

| Mutant | Caught by |
|---|---|
| `decode_adapter_row_loopback` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, random_against_model |
| `decode_loopback_row_adapter` | decode_table_and_ctrl_mode, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, pending_and_button, random_against_model |
| `decode_sniff_row_loopback` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `decode_sniff_row_follows_ctrl` | decode_table_and_ctrl_mode, random_against_model |
| `decode_adapter_row_follows_ctrl` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `decode_software_row_sniff` | decode_table_and_ctrl_mode, software_mode, random_against_model |
| `reserved_ctrl_mode_not_sniff` | decode_table_and_ctrl_mode, random_against_model |
| `pins_swapped` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, pending_and_button, random_against_model |
| `sync_stage_missing` | random_against_model |
| `prev_stage_wrong` | debounce_slow_in, fast_out_quiesce, random_against_model |
| `debounce_one_tick_short` | debounce_slow_in, random_against_model |
| `debounce_one_tick_long` | decode_table_and_ctrl_mode, debounce_slow_in, random_against_model |
| `debounce_not_restarted_by_glitch` | debounce_slow_in, random_against_model |
| `debounce_never_accepts` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, software_mode, pending_and_button, random_against_model |
| `debounce_counts_without_tick` | power_up_and_reset, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `tick_never` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, software_mode, pending_and_button, random_against_model |
| `tick_always` | power_up_and_reset, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `prescaler_stuck` | power_up_and_reset, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `prescaler_xor_instead_of_xnor` | power_up_and_reset, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `prescaler_wrong_tap` | power_up_and_reset, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `sw_db_takes_s1` | random_against_model |
| `prescaler_not_reset` | random_against_model |
| `sw_db_reset_software` | power_up_and_reset, pending_and_button, random_against_model |
| `applied_not_reset` | power_up_and_reset, random_against_model |
| `sync_regs_reset_low` | power_up_and_reset, pending_and_button, random_against_model |
| `button_reset_pressed` | power_up_and_reset, pending_and_button, random_against_model |
| `enter_without_fast_agree` | fast_out_quiesce, random_against_model |
| `enter_by_fast_value` | debounce_slow_in, fast_out_quiesce, random_against_model |
| `quiesce_skipped` | power_up_and_reset, fast_out_quiesce, fast_out_forced_after_debounce, random_against_model |
| `quiesce_never_times_out` | fast_out_forced_after_debounce, software_mode, random_against_model |
| `quiesce_tx_idle_inverted` | power_up_and_reset, fast_out_quiesce, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, random_against_model |
| `abort_missing` | fast_out_quiesce, random_against_model |
| `abort_always_in_adapter` | decode_table_and_ctrl_mode, fast_out_quiesce, random_against_model |
| `abort_not_registered` | random_against_model |
| `abort_register_from_wrong_term` | fast_out_quiesce, random_against_model |
| `abort_register_not_reset` | power_up_and_reset, random_against_model |
| `fast_out_debounced` | fast_out_quiesce, leave_to_loopback_via_sniff, random_against_model |
| `fast_stable_missing` | fast_out_quiesce, random_against_model |
| `leave_target_loopback` | fast_out_quiesce, leave_to_loopback_via_sniff, random_against_model |
| `software_leave_branch_missing` | software_mode, random_against_model |
| `applied_never_updates` | power_up_and_reset, decode_table_and_ctrl_mode, debounce_slow_in, fast_out_quiesce, fast_out_forced_after_debounce, leave_to_loopback_via_sniff, software_mode, pending_and_button, random_against_model |
| `pending_debounce_term_missing` | fast_out_quiesce, pending_and_button, random_against_model |
| `pending_applied_term_missing` | random_against_model |
| `button_inverted` | power_up_and_reset, pending_and_button, random_against_model |
| `button_not_synchronized` | pending_and_button, random_against_model |
