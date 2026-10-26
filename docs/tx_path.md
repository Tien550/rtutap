# tx_path

Source: `rtl/tx_path.v` (instantiates `uart_tx`, `auto_de` and a `crc16_modbus`; one 256 × 8 memory). Tests: `tb/tx_path/` (`tx_top.v` = baud_gen + uart_rx +
timestamp + frame_detector + tx_path on a modelled RS-485 pair; `txplib.py` = driver, remote node, monitors and checkers; `tb_tx_path.py` = the tests).
Related: [auto_de.md](auto_de.md), [frame_detector.md](frame_detector.md), [event_format.md](event_format.md) (TX_DONE), [phase4_plan.md](phase4_plan.md) (the approved plan).

FIFO -> optional CRC append -> wait for a silent bus -> `uart_tx` + `auto_de`, with the echo check and the TX_DONE event.

## 1. Bus safety — RTUtap must never drive the bus by accident

1. **The DE pin is gated structurally.** The only driver of `de` is `de_core & (mode == ADAPTER)`: one combinational AND of the CPU mode register and the internal DE
   state (`rtl/tx_path.v`). In SNIFF (`00`), LOOPBACK (`10`) and the reserved mode (`11`) the pin is 0 **whatever state the FSM, `auto_de` or the FIFO are in**,
   even after a bug or a flipped flop. `rtutap_core` (Phase 5) and the platform wrapper must connect `de` straight to the pin with no logic in between, and feed the
   gate from the mode register flops. Mode encoding (fixed here, to be copied to docs/registers.md): `00` SNIFF (reset value), `01` ADAPTER, `10` LOOPBACK, `11` reserved = SNIFF.
2. **Proof, not only simulation: `make prove-de`** (`scripts/prove_de.sh`, part of `make lint`, `make test` and `make test-full`). Yosys flattens `tx_path`,
   maps the memory to flip-flops and runs `sat -seq 1 -prove de 0 -set mode <m>` for `m` = 0, 2, 3: with **every flop output a free variable** (no initial state, no reachability
   assumption) `de` is 0. The script also checks that for `m` = 1 the solver finds `de = 1`, so a vacuous proof (e.g. `de` tied to 0) fails. Phase 5 repeats the proof on `rtutap_core`
   with the mode register as the free input.
3. **L1, behavioural:** the FSM leaves IDLE only in ADAPTER / LOOPBACK, and `uart_tx` + `auto_de` are held in reset while the mode does not allow transmitting, so in SNIFF `txd` stays high
   too. A mode change away from ADAPTER / LOOPBACK **aborts at once**: the pin falls in the same clock as the mode input (combinational gate), the engines are reset, a TX_DONE
   (`aborted`) follows.
4. **Power-up and reset:** every register resets to 0 and 0 is the safe state (FSM IDLE, DE off, `txd` idle high, mode SNIFF, `own_tx` low, no pending event). With all registers 0 and no reset
   pulse (FPGA configuration) `de = 0`, `txd = 1`; `rst` clears everything in one clock (`de` falls at the sampling edge of the reset, no TX_DONE is emitted, a pending one is dropped).
5. **Hardware (not in the RTL's power):** while the FPGA is unconfigured, during the CPU boot / configuration load and in reset the AG32 pins are pulled HIGH by an internal pull-up (measured; B7). **The DE line needs a **mandatory DE pull-down of 1 k … 5 k to GND** (measured 2026-10-26: all AG32 pins are pulled HIGH internally (30–50 kΩ) during reset and until the FPGA is configured; a 10 k pull-down gives about 0.83 V with 30 k, above the MAX3485 VIL of 0.8 V; 5 k gives about 0.47 V — docs/phase7b_plan.md, docs/bench/)
   on the carrier board** (10 k … 47 k was the first assumption and is NOT enough), `/RE` stays tied low (enabled, see below) and `DI` (`txd`) gets a **pull-up** to 3V3, so that a driver enabled by accident puts the
   idle (mark) level on the bus and never a break. The state of the AG32 pins before the FPGA is configured is unknown: docs/ag32/OPEN_QUESTIONS.md B7; scope check in docs/hw_test.md.
   Phase 7 firmware: configure the DE pin as an FPGA output only after the FPGA is configured, never select ADAPTER before the TX settings are loaded.
6. **Tests of this section:** `sniff_mode_never_drives`, `mode_switch_mid_frame`, `de_gate_fault_injection` (forces the internal DE state to 1 in SNIFF / LOOPBACK / reserved and
   checks the pin stays 0; in ADAPTER the same force does reach the pin), `power_up_and_reset`, `prove-de`; mutants `gate_*`, `fsm_ignores_mode`, `mode_change_*`, `state_not_reset`, ...

## 2. Interface

| Port | Meaning (Phase 5 register in brackets) |
|---|---|
| `clk`, `rst`, `tick16`, `ts[39:0]` | Clock, synchronous active-high reset, `baud_gen`'s tick, the µs counter (TX_DONE stamp) |
| `mode[1:0]` | CTRL.mode (see 1.1) |
| `line_cfg[2:0]` | Same encoding as `uart_tx` / `uart_rx` (LINE_CFG) |
| `de_lead[7:0]`, `de_tail[7:0]` | DE lead / tail in 1/16 bit (DE_TIMING; reset values lead 1, tail 0), see [auto_de.md](auto_de.md) |
| `echo_check` | TX_CTRL bit, **default 1**. 0 switches the echo comparison and its abort off. **Boards whose `/RE` is tied to DE (receiver off while sending) need `echo_check = 0`**: with 1 the first character gives `echo_missing` and the frame is aborted after it. SPEC section 2 requires `/RE` to stay enabled |
| `wr_en`, `wr_data[7:0]` | TX_FIFO write: one byte per clock |
| `cmd_send`, `cmd_append_crc` | TX_CTRL: `send` pulse (accepted only in IDLE), `append_crc` sampled with it |
| `cmd_abort`, `cmd_flush` | TX_CTRL pulses: abort (every state, section 6), flush (IDLE only) |
| `bus_idle` | From `frame_detector`: no frame open, nothing being received, line high **and t3.5 of silence seen since reset** (section 4) |
| `rx_valid`, `rx_data`, `rx_parity_err`, `rx_framing_err` | The echo: `uart_rx`'s outputs |
| `txd`, `de` | The pins (`de` is the gated one). `own_tx` goes to `frame_detector` |
| `state_o[2:0]`, `fifo_count[8:0]`, `st_overflow`, `st_wr_rejected`, `st_mode_rejected` | TX_STATUS. States: 0 IDLE, 1 WAIT, 2 LEAD, 3 CHAR, 4 TAIL, 5 DONE, 6 HOLD |
| `ev_grant`, `ev_valid`, `ev_word[63:0]` | The TX_DONE event, `timestamp.v`-style: pending until `ev_grant`, `ev_valid = pending & ev_grant`. Phase 5 priority: `frame_detector` > TX_DONE > TS_ROLLOVER |

## 3. Frame flow

One frame at a time, **store and forward**: the CPU writes the bytes (`wr_en`), then `cmd_send` latches the length (≤ 256) and the CRC flag. Writes while a frame is pending are rejected
(`st_wr_rejected`), a 257th byte is dropped (`st_overflow`), and `send` is **refused** with an empty FIFO or after an overflow (a truncated frame on a bus is worse than none): TX_DONE
`aborted`, 0 characters. `send` in SNIFF / reserved mode is ignored (`st_mode_rejected`, no event); `send` while a frame is pending is ignored. After the TX_DONE the FIFO and the sticky flags
are cleared. **Every accepted `send` ends with exactly one TX_DONE**, refused and aborted ones included.

`WAIT` (bus_idle and DE off) -> `LEAD` (DE on; auto_de lead) -> `CHAR` (characters) -> `TAIL` (wait for DE to fall) -> `DONE`/`HOLD` (the event) -> `IDLE`.

- **FIFO:** one 256 × 8 memory with a registered read, inferred as `reg [7:0] mem [0:255]` -> **one M9K block** in the native flow (to be confirmed by the Supra step, [synth_native.md](synth_native.md)).
  Underrun cannot happen by construction: the length is fixed at `send`, writes are blocked while sending.
- **CRC:** one `crc16_modbus` fed with every *data* byte as `uart_tx` accepts it (`clear` with the first byte); then `crc[7:0]`, `crc[15:8]` (low byte first), not folded. A frame that
  already ends with its own CRC can be sent without the append; the wire frame is `len + 2` (≤ 258) with it.
- **One character at a time:** the next character is presented in the clock the previous one ends (`char_done`), so there is **one tick16 of idle between the characters** (6 % of a bit; far
  below t1.5) and an abort or a collision stops the frame *exactly* at a character boundary, never inside a character. (The plan had a pre-loaded second character; it would have made the abort granularity two characters.)

## 4. Waiting for the bus, back-off

- `WAIT` leaves when `bus_idle` is high and DE is off. `bus_idle` (frame_detector) is **false after reset until t3.5 of line-high silence has been seen** (decision D1): after a received
  frame it rises with the EOF (t3.5 of silence by construction, the framing thresholds: character time, fixed 750 / 1750 µs above 19200 baud, or the overrides); our own frame is closed by
  the echo, so two frames of ours are ≥ t3.5 apart. Measured in the bench: our first start bit is no earlier than "remote frame end + t3.5 − 2.5 tick16 − 14 clocks" and no later than a few ticks after
  the bus became free; right after a reset the first start bit is t3.5 after the reset.
- **Remote start edge during the lead** (DE on, nothing sent yet): `bus_idle` falls 3 … 4 clocks after the edge; `tx_path` re-checks it every clock of the lead and in the clock the first character is presented.
  If it is low: `req` is withdrawn (DE falls at once, no tail), flag `backed_off`, back to `WAIT` — the frame goes out after the remote frame + t3.5. Nothing was put on the line, only DE with `txd` = mark.
  Once the first character is accepted there is no way back; a remote edge in the remaining ≤ 1 tick + 3 clocks (the *blind window*, 3 … 4 clocks between the edge and `bus_idle`, physical) is a real collision
  and is caught by the echo check. The bench sweeps the remote edge clock by clock around that moment: either a clean back-off or a transmitted frame (never both: a back-off after a character was sent is checked for).

## 5. Echo check, collisions, `own_tx`

- `/RE` of the transceiver must stay enabled while sending (SPEC section 2): the tap **hears its own echo**. The receiver (`uart_rx`) decodes it; each echoed character is compared with the byte sent
  (one expected byte: the next character is only presented after the previous one ended). **Collision** (flag bit 0): data mismatch, an echo with a parity or framing error, or an echo when none
  is expected. **echo_missing** (bit 1): the character ended and its echo has not arrived. Either one **stops the frame after the current character** (the rest of the FIFO is discarded, the normal tail
  runs, TX_DONE `aborted` unless it was the last character). `echo_check = 0` switches the comparison and the abort off. LOOPBACK uses the same check on its internal echo.
- The echo of a character arrives ≈ 0.4 bit before the end of its stop bit (the receiver votes at tick 9 of the last stop bit). The loop delay (transceiver + isolation) must be shorter than that slack:
  0.3 bit is 2.6 µs at 115200 baud. The bench covers 0 … 25 clocks (2.1 µs at 12 MHz) of delay with no false flag.
- **`own_tx`** is high from the clock the first character is accepted until one tick16 after the last character ended. It is deliberately *not* raised at the DE rise: a remote character that starts
  during the lead (we back off) must not be flagged as ours. `frame_detector` latches it at each start edge: all BYTEs of our frame carry it (also for echo delays 0 … 25 clocks), a remote character
  starting 4 ticks after our last stop bit (our DE still on, tail 16) does not.

## 6. Abort, timeouts

`cmd_abort` works in **every state** (decision D4: no hardware timeout; a long wait for the bus is for firmware to abort):

| State | Effect |
|---|---|
| IDLE | ignored (no event) |
| WAIT (bus busy), LEAD | no character is sent, DE withdrawn at once (no tail), TX_DONE `aborted`, 0 characters |
| CHAR | the current character is finished, nothing more is sent, TX_DONE `aborted` with aux = characters sent (unless the abort came during the last character), then the normal tail. The abort that lands in the clock a character ends still stops the next one |
| TAIL, DONE, HOLD | ignored: the frame was complete |
| mode leaves ADAPTER / LOOPBACK | like abort, but immediate (section 1.3); in the tail it does not mark the frame aborted (every character had been sent) |
| `rst` | everything cleared, no event |

The DE on-time is bounded by `(characters × (character time + 1 tick)) + lead + tail`; the bench checks the bound on every frame. A pending TX_DONE blocks the next `send` (state HOLD) until it
is delivered.

## 7. TX_DONE

Word (event_format.md): type 6, flags `{backed_off, aborted, echo_missing, collision}` = bits 3 … 0, aux = characters **started** on the line (CRC included; a character cut by a mode change counts), timestamp
= `ts` at the end of the last stop bit (exact, not t3.5 later); for a send that never reached the line (refused, aborted while waiting) the clock of the decision. It is stamped when the last character ends and **delivered
in the first granted clock after DE is low again**: normally before the EOF of our own frame, so the stream is `SOF, BYTE(own_tx)…, TX_DONE, EOF` (decision D2); with the grant withheld it comes later,
the bench checks it is delivered once, unchanged. **TX_DONE and the EOF of the same frame carry the same instant within the µs quantization**: the bench measured EOF − TX_DONE = −1 … +1 µs (asserted: ≤ 1 µs + 1 tick16 + 4 clocks), so
timestamps are *not* strictly non-decreasing across this pair (event_format.md).

## 8. Tests (`make test-tx_path`; cells = (CLK_HZ, baud): fast = (12 MHz, 9600), (12 MHz, 115200), (48 MHz, 38400), (100 MHz, 19200), (100 MHz, 115200) on Verilator, smoke = (12 MHz, 19200), (48 MHz, 115200) on Icarus, full adds (12 MHz, 1200 / 19200 / 38400), (48 MHz, 9600 / 115200))

| Test | What it checks |
|---|---|
| `frame_content` | 1 … 8 bytes with / without the CRC append, all 6 parity/stop combos (one in the slow / heavy cells): bytes on the wire (decoded from `txd` independently of the DUT's grid), one tick apart, the echo as SOF / BYTE(own_tx) / TX_DONE / EOF with the right `crc_ok`, TX_DONE word and stamp, DE window, continuity |
| `long_frames` (12 MHz / 115200) | 254 bytes + CRC and 256 bytes: nothing lost, EOF count 256, not too_long |
| `crc_append` | `01 03 00 00 00 01` -> `84 0A`; random frames vs the reference CRC (`tb/common/crc.py`), low byte first; fresh CRC for the next frame |
| `sniff_mode_never_drives`, `mode_switch_mid_frame`, `de_gate_fault_injection`, `power_up_and_reset` | section 1 |
| `waits_for_idle` | requests inside a remote character, in a gap, in the silence before its EOF: start bit ≥ remote end + t3.5 − slack, ≤ a few ticks after the bus is free; remote frame events intact (own_tx 0) |
| `cold_start_waits_t35` | right after reset the first start bit is t3.5 after the reset; on a free bus it starts within the lead |
| `lead_tail_wiring` | lead / tail reach `auto_de`; tail 0: DE falls exactly one clock after the last `char_done` |
| `bus_busy_during_lead` | remote edge at 10 / 50 / 90 % of a 255-tick lead and clock by clock around the first start bit (section 4) |
| `own_tx_window`, `collision_detect` | section 5: flipped data bits (two, so the parity stays valid) / stop bit / parity bit in character k, a remote character on top, echo when none is expected (fault injection), echo missing (whole frame, one character), `echo_check` 0 and switched off in the frame; parity N and E; clean echo with 0 … 25 clocks of delay |
| `tx_done_event` | grant withheld: pending, FSM in HOLD, commands rejected / ignored, delivered once in the first granted clock with the same word; reset while pending drops it; ordering and stamp |
| `abort_everywhere` | section 6, swept clock by clock around a character end and around the end of the lead; every character on the wire complete; no character accepted at or after the abort edge |
| `fifo_and_commands` | empty send, 257 bytes, flush, write / send / flush while a frame is pending |
| `loopback_frames` | LOOPBACK: same frames and events, DE pin never rises, internal DE runs |
| `short_t35_vs_tail` | t3.5 override (60 µs) shorter than the tail (200 ticks): TX_DONE only with DE low, DE falls between two frames, each frame has its own lead |
| `test_prove_de` | `scripts/prove_de.sh` |

## 9. Mutation check (`make mutate-tx_path`: 12 MHz / 115200, Verilator; the gate mutants also go through the SAT proof)

**83/83 caught** (81 in the Phase 4 run; `nonempty_flag_not_set` and `nonempty_flag_not_cleared_by_flush` were added in Phase 5 when the FIFO count compare became a flag; the latter first **survived**, the test `fifo_and_commands` was strengthened with a send after a flush; the baseline and the 4 mutants around the flag were re-run); the 6 `gate_*` mutants are also rejected by the SAT proof (`test_prove_de_mutants`), which accepts the others (it proves a property of the gate only).

| Mutant | Caught by |
|---|---|
| `gate_removed` | sniff_mode_never_drives, de_gate_fault_injection, mode_switch_mid_frame, loopback_frames |
| `gate_loopback_drives` | sniff_mode_never_drives, de_gate_fault_injection, loopback_frames |
| `gate_reserved_mode_drives` | sniff_mode_never_drives, de_gate_fault_injection, loopback_frames |
| `gate_sense_inverted` | all 18 tests |
| `gate_or_req` | sniff_mode_never_drives, mode_switch_mid_frame, loopback_frames |
| `gate_registered_late` | de_gate_fault_injection, mode_switch_mid_frame, power_up_and_reset |
| `fsm_ignores_mode` | sniff_mode_never_drives |
| `uart_not_held_in_reset_when_not_adapter` | mode_switch_mid_frame |
| `mode_change_does_not_abort` | mode_switch_mid_frame |
| `mode_change_in_tail_marks_aborted` | mode_switch_mid_frame |
| `first_byte_skipped` | frame_content, long_frames, crc_append, sniff_mode_never_drives, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `last_byte_dropped` | frame_content, long_frames, crc_append, sniff_mode_never_drives, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `last_byte_repeated` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `fifo_depth_255` | long_frames, fifo_and_commands |
| `overflow_not_flagged` | fifo_and_commands |
| `send_empty_allowed` | fifo_and_commands |
| `send_after_overflow_allowed` | fifo_and_commands |
| `write_while_pending_accepted` | tx_done_event, fifo_and_commands |
| `flush_ignored` | fifo_and_commands |
| `flush_while_pending` | fifo_and_commands |
| `fifo_kept_after_frame` | frame_content, long_frames, crc_append, mode_switch_mid_frame, waits_for_idle, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `nonempty_flag_not_set` | send_checked users: frame_content, crc_append, ... (a frame is refused as empty) |
| `nonempty_flag_not_cleared_by_flush` | fifo_and_commands (send after flush is refused) |
| `sticky_flags_kept_after_frame` | tx_done_event, fifo_and_commands |
| `crc_high_byte_first` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `crc_never_cleared` | frame_content, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, tx_done_event, abort_everywhere, loopback_frames, short_t35_vs_tail |
| `crc_cleared_at_second_byte` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `crc_folds_its_own_bytes` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `crc_misses_last_data_byte` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `crc_always_appended` | frame_content, long_frames, mode_switch_mid_frame, own_tx_window, collision_detect, abort_everywhere, loopback_frames |
| `crc_never_appended` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `wait_ignores_bus_idle` | waits_for_idle, abort_everywhere, fifo_and_commands |
| `first_character_ignores_lead` | lead_tail_wiring, bus_busy_during_lead, abort_everywhere, short_t35_vs_tail |
| `first_character_ignores_bus_idle` | bus_busy_during_lead |
| `no_back_off_in_lead` | bus_busy_during_lead |
| `back_off_not_flagged` | bus_busy_during_lead |
| `back_off_keeps_request` | bus_busy_during_lead |
| `characters_back_to_back` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `request_not_dropped_at_last_character` | lead_tail_wiring |
| `echo_data_not_compared` | collision_detect |
| `echo_errors_not_checked` | collision_detect |
| `echo_framing_error_not_checked` | collision_detect |
| `echo_parity_error_not_checked` | collision_detect |
| `extra_echo_not_detected` | collision_detect |
| `echo_missing_not_detected` | collision_detect |
| `echo_missing_ignores_echo_check` | collision_detect |
| `collision_ignores_echo_check` | collision_detect |
| `collision_does_not_stop_the_frame` | collision_detect |
| `missing_echo_does_not_stop_in_time` | collision_detect |
| `expected_byte_wrong_for_crc` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, bus_busy_during_lead, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `echo_never_expected` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, lead_tail_wiring, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `flag_bits_collision_echo_swapped` | collision_detect |
| `own_tx_never` | frame_content, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, own_tx_window, tx_done_event, abort_everywhere, loopback_frames |
| `own_tx_sticky` | waits_for_idle, bus_busy_during_lead, own_tx_window, abort_everywhere |
| `own_tx_drops_after_last_accept` | frame_content, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, own_tx_window, tx_done_event, abort_everywhere, loopback_frames |
| `own_tx_from_request` | bus_busy_during_lead, abort_everywhere |
| `own_tx_until_de_off` | own_tx_window |
| `done_type_wrong` | frame_content, long_frames, crc_append, sniff_mode_never_drives, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, lead_tail_wiring, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `done_flags_in_wrong_field` | mode_switch_mid_frame, bus_busy_during_lead, collision_detect, abort_everywhere, fifo_and_commands |
| `done_timestamp_not_latched` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, tx_done_event, abort_everywhere, loopback_frames |
| `done_timestamp_at_de_release` | frame_content, mode_switch_mid_frame, tx_done_event, abort_everywhere, loopback_frames |
| `done_ignores_grant` | tx_done_event |
| `done_never_consumed` | frame_content, long_frames, crc_append, sniff_mode_never_drives, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, cold_start_waits_t35, lead_tail_wiring, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `done_aux_excludes_crc` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames |
| `done_aux_off_by_one` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames |
| `sent_counts_two` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames |
| `no_done_for_refused_send` | fifo_and_commands |
| `aborted_never_flagged` | collision_detect, abort_everywhere |
| `aborted_always_flagged` | frame_content, long_frames, crc_append, mode_switch_mid_frame, power_up_and_reset, waits_for_idle, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames |
| `done_before_de_is_off` | lead_tail_wiring, abort_everywhere, short_t35_vs_tail |
| `idle_before_done_is_out` | tx_done_event |
| `done_pending_survives_reset` | tx_done_event |
| `abort_ignored_while_waiting` | abort_everywhere |
| `abort_ignored_in_lead` | abort_everywhere |
| `abort_in_lead_keeps_request` | abort_everywhere |
| `abort_ignored_in_frame` | abort_everywhere |
| `abort_not_in_halt` | abort_everywhere |
| `first_character_ignores_abort` | abort_everywhere |
| `abort_in_tail_marks_aborted` | abort_everywhere |
| `state_not_reset` | power_up_and_reset, waits_for_idle, cold_start_waits_t35, lead_tail_wiring, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `request_not_reset` | power_up_and_reset, waits_for_idle, cold_start_waits_t35, lead_tail_wiring, bus_busy_during_lead, own_tx_window, collision_detect, tx_done_event, abort_everywhere, fifo_and_commands, loopback_frames, short_t35_vs_tail |
| `own_tx_not_reset` | power_up_and_reset, waits_for_idle |
| `fifo_not_reset` | power_up_and_reset, waits_for_idle |

## 10. Synthesis, runtimes

Generic Yosys `abc -lut 4` (`make synth`, memory kept as `$mem_v2`): `tx_path` **471 LUT4 / 206 FF + 1 memory** including `uart_tx` (55 / 34), `auto_de` (54 / 20) and its CRC (41 / 16) (the generic count is noisy: 353 / 196 before the last timing change). **Native (Supra), measured: 399 LUT4 / 220 FF / 1 M9K** with the wrapper's registers; whole Phase 1–4 design 1015 LUT4 = 51 % of the device.
Native Supra numbers and the remaining headroom: [synth_native.md](synth_native.md). Runtimes: see the table in SPEC / frame_detector.md ("Runtimes").

## 11. Open items

- Phase 5: `regs` (TX_FIFO, TX_CTRL, TX_STATUS, DE_TIMING with reset lead 1 / tail 0, mode encoding), the event merge with the TX_DONE grant, the SAT proof on `rtutap_core`, the cold-start note
  (write BAUD_CFG / LINE_CFG while the core is held in reset: the cold t3.5 is measured with the live configuration).
- Hardware: DE pull-down, DI pull-up, MAX3485 enable / disable times (OPEN_QUESTIONS B7, B8), logic-analyzer check of the DE timing (docs/hw_test.md).
