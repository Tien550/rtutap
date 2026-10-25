# Phase 4 plan — auto_de, tx_path

Status: **approved 2026-10-25 and implemented.** This file keeps the plan as it was approved (records rule) plus the approval, the decisions and the deviations
below; the results (tests, mutant tables, measurements) are in [auto_de.md](auto_de.md), [tx_path.md](tx_path.md), [frame_detector.md](frame_detector.md) and [synth_native.md](synth_native.md).

### Approval and decisions (user, 2026-10-25)

- **D1** (changed from the plan): no new `idle35` output; `frame_detector.bus_idle` itself is false after reset until t3.5 of line-high silence has been seen. One safe idle signal. Only `tx_path` consumes it (checked). Detector tests re-run, `cold_start_silence` + 9 mutants added.
- **D2** approved: event_format.md amended (TX_DONE flags collision / echo_missing / aborted / backed_off; TX_DONE precedes the EOF of our own frame).
- **D3** approved: abort at the next character boundary; `echo_check` bit, default on; boards with `/RE` tied to DE need `echo_check` off (documented in SPEC section 2 and tx_path.md).
- **D4** (changed from the plan): **no hardware wait timeout** (long timeouts belong in firmware); `cmd_abort` works in every state (idle, waiting, lead, frame, tail), with tests and mutants.
- **D5** approved: tick16 units; **defaults lead = 1, tail = 0** (lead = the transceiver's driver-enable time; documented in auto_de.md).
- Also: `make prove-de` is part of `make test-full` (and `make lint`, `make test`) and in docs/pre_push_checklist.md (CI); this file is kept and committed with the phase; if `make test-full` + mutate exceeds 35 min, report before trimming.

### Deviations from the plan found while implementing

1. **One character at a time** (`tx_path` presents the next character in the clock the previous one ends) instead of a pre-loaded second character: one tick16 of idle between characters, but the abort / collision granularity is exactly one character (the plan's wording "stop after the current character" would otherwise have meant two) and the echo queue is depth 1.
2. **TX_DONE vs EOF stamps** are equal within ±1 µs (both mark the end of the last stop bit), not "EOF = TX_DONE + 1 tick16" as the plan assumed: event_format.md says so now.
3. TX_DONE `aux` counts the characters *started* (a character cut by a mode change counts); `aborted` is not set for a mode change in the tail (every character had been sent).
4. `auto_de` withdraws DE at once (no tail) when `req` drops before any character was sent; it needs the extra flop `used` for that.
5. The native Supra step found the complete design at 99.95 MHz (first run 71.8 MHz: the CRC XOR network behind the echo compare); the CRC now folds from registered strobe / byte and `echo_bad` left `halt` (docs/synth_native.md).
6. Generic synthesis (`make synth`) now keeps memories as `$mem_v2` (MEM column) instead of expanding them to 2048 flip-flops.

## 0. Architecture

```text
 CPU regs (Phase 5)                                   frame_detector (Phase 3)
   mode[1:0], cmds, FIFO wr ─►┌────────────── tx_path ───────────────┐◄─ bus_idle / idle35, ts, tick16, tick_us
                              │ TX FIFO 256x8 (1 M9K)                │◄─ uart_rx echo: valid, data, parity_err, framing_err
                              │ FSM  IDLE→WAIT_IDLE→LEAD→SEND→TAIL→DONE
                              │ crc16_modbus (append, low byte first)│──► own_tx ─► frame_detector
                              │ sent-queue (depth 2) + echo compare  │──► TX_DONE event (valid/word, waits for ev_grant)
                              │   uart_tx ◄── in_valid/in_data        │
                              │   auto_de  ◄── req, busy, char_done   │──► txd, de_core
                              └─ de = de_core & (mode == ADAPTER) ────┘──► DE pin (single gate, last stage)
```

`auto_de` is a separate module (own tests and mutants, SPEC §5), instantiated inside `tx_path` next to `uart_tx`. Clock/reset rules as everywhere:
synchronous active-high `rst`, `CLK_HZ` parameter, every register 0 = idle (power-up without reset must be safe).

## 1. Bus safety

### 1.1 DE provably 0 outside ADAPTER (structural, two layers + a proof)

Mode encoding (to be fixed in docs/registers.md in Phase 5): `00 SNIFF` (reset value), `01 ADAPTER`, `10 LOOPBACK`, `11` reserved = behaves as SNIFF.

- **L2, the last gate (what makes it structural):** the only driver of the `de` output of `tx_path` is `assign de = de_core & (mode == 2'b01);` —
  a combinational AND of the CPU mode register and the internal DE state. Nothing else can reach the pin: no OR, no registered path, no second
  driver. In SNIFF, LOOPBACK and reserved mode the pin is 0 **whatever state the FSM, auto_de or the FIFO are in** (even after a bug or a
  corrupted flop). `rtutap_core` (Phase 5) and the platform wrapper connect `de` straight to the pin with no logic in between.
- **L1, behavioural:** the FSM leaves IDLE only when `mode` is ADAPTER or LOOPBACK; leaving ADAPTER/LOOPBACK mid-frame aborts (TX_DONE with
  `aborted`). So in SNIFF `de_core` itself stays 0 and no TX_DONE / backoff events can happen.
- **Proof (not only sim):** `scripts/prove_de.sh` (`make prove-de`, part of `make lint` and `make test`) runs Yosys on the flattened `tx_path`
  (`proc; flatten; async2sync`) and proves `de == 0` under the assumption `mode != 2'b01` (`sat -prove de 1'b0 ...`) with **all internal state treated as free variables** — i.e. the
  statement holds for every state, reachable or not. First implementation step is a 3-line experiment that confirms Yosys `sat` really cuts the
  flops this way (if not, fallback: `miter` + `sat -seq 1` with an induction step, or an explicit netlist-structure check of the driver of `de`).
  Phase 5 repeats the proof on `rtutap_core` with `ctrl_mode` as the free input, so the register → pin path is covered too.
- **Why the gate is combinational and not a register:** a registered `de` would need an induction proof and would stay high one clock after a
  mode change. A combinational AND of two flops cannot glitch except when mode and `de_core` change in the same clock (an abort), which a
  transceiver sees as a ≤ 1 clock pulse edge, harmless; this is the trade-off, documented.
- **Tests / mutants:**
  - `sniff_mode_never_drives`: in SNIFF, LOOPBACK and mode 11: random send / abort / flush / FIFO writes / CRC flag / lead+tail values for
    thousands of clocks; checks `de == 0` **and** `txd == 1` on every clock and that the FSM never leaves IDLE (L1).
  - `mode_switch_mid_frame`: mode → SNIFF at every phase (WAIT_IDLE, LEAD, first char, mid-frame, TAIL): `de` is 0 **in the same clock**, TX_DONE
    (aborted) follows.
  - `de_gate_fault_injection` (Icarus: `deposit` `de_core = 1` and each FSM state in SNIFF; checks the pin stays 0). This is what catches "L2 removed"
    in simulation even though L1 would hide it in the normal flow; the SAT proof is the complete answer.
  - Mutants (caught by `prove-de` and the tests above): `gate_removed`, `gate_mode_ne_sniff` (LOOPBACK drives the pin), `gate_reserved_mode_drives`
    (mode 11), `gate_sense_inverted`, `gate_registered_late`, `de_or_req` (pin = gate&core | req), `fsm_ignores_mode` (L1 removed),
    `mode_change_not_abort`.

### 1.2 Power-up and reset

- Every register of `uart_tx` is 0 = idle line; `auto_de` state 0 = off; FSM state 0 = IDLE; `mode` register 0 = SNIFF; no output depends on
  FIFO contents (pointers decide validity). So **FPGA configuration (all flops 0, no reset pulse) means `de = 0`, `txd = 1`**.
- `rst` clears everything in one clock: `de` falls one clock after `rst` (flop clear); the test asserts exactly that. The SAT proof does not depend on it.
- Test `power_up_without_reset`: same method as `frame_detector`'s test (declared regs of every instance deposited to 0, no reset pulse, mode
  ADAPTER selected afterwards): `de == 0`, `txd == 1`, `own_tx == 0`, no event, then a normal frame works. Test `reset_mid_tx`.
  Mutant `state_encoding_nonzero_idle` (idle state encoded non-zero), `de_not_reset`, `txd_not_reset`.

### 1.3 Hardware notes (to go into SPEC §2 "Transceiver wiring requirement", docs/hw_test.md, docs/ag32/OPEN_QUESTIONS.md)

- **DE (MAX3485 pin DE) needs a pull-down (10 k … 47 k) to GND on the carrier board.** AG32 pins may float (or sit at an unspecified level) while the
  FPGA is unconfigured, during the CPU boot / FPGA configuration load and while the board is in reset; the RTL guarantees 0 only once configured.
- `/RE` stays tied low (enabled; echo requirement already in SPEC §2). `DI` (our `txd`) gets a **pull-up** to 3V3: if DE were ever enabled by
  accident the bus is driven to the idle/mark level, never to a break.
- Failsafe bias on the bus (not ours to add per node) is the cause of the "stuck-low" fault `line_low_long` reports — unchanged.
- OPEN_QUESTION to add: **[U]** state of the AG32 pins mapped to FPGA outputs before/while the FPGA is configured (internal pull? high-Z?) —
  look in docs/ag32/PERIPHERALS.md at implementation; settled by a scope on DE during power-up in docs/hw_test.md (checklist item: DE trace
  during power-on, reset, flashing, FPGA reconfiguration).
- Phase 7 firmware note: drive the DE pin as an FPGA output only after the FPGA is configured; never enable ADAPTER before TX settings are loaded.

## 2. auto_de

Interface: `clk, rst, tick16, lead[7:0], tail[7:0], req, busy (uart_tx), char_done (uart_tx)` → `de_core`, `lead_done`.

- `req` is raised by `tx_path` at the decision to transmit and held until the last character has been **accepted** by `uart_tx`. `de_core` rises in
  the clock `req` is seen; `lead_done` rises after `lead` ticks of `tick16`; `tx_path` presents the first character only after `lead_done`.
  `de_core` stays high while `req | busy`, so between characters (back-to-back, or a FIFO read hiccup) it **cannot drop**; after the last
  character `char_done` starts the tail count and `de_core` falls `tail` tick16 after the end of the last stop bit.
- Not knowing the character length at all is deliberate: "one character after the last start bit" falls out of `uart_tx.busy` for every parity /
  stop combination.
- **Units (Phase 4 TODO): 1/16 bit (tick16) like STM32 DEAT/DEDT, 8 bits each, 0…255 = 0…15.9 bit times.** Reasons: uses the existing tick, no
  second prescaler, DE edges stay on the same grid as the UART bit edges, deterministic in tests. Physical delays (transceiver enable/disable
  ≈ 1 µs) are ≥ 1 tick at every baud ≥ 1200 and 0.5 µs-resolution at 115200. **Defaults (register value 0 = reset value): lead 0, tail 0** — DE
  rises ≥ 1 clock before the start bit (busy rises first) and falls at the end of the last stop bit (the transceiver turn-off delay only extends
  the stop bit, never truncates it). A tail of 1…2 ticks is the recommended setting for real hardware; to be tuned with the logic analyzer
  (docs/hw_test.md). SPEC wording "tail ≤ 1 bit time" holds for every value ≤ 16.
- Exactness: tail is exact (counted from `char_done`, a tick16-aligned pulse): DE falls `tail` ticks (+ ≤ 2 clocks) after the end of the last stop
  bit. Lead is quantized by one tick: DE-rise → start-bit fall is in `[lead, lead + 1]` tick16 (`uart_tx` starts on the next tick16 after the
  accept). Both documented and asserted.
- Latching: `lead` and `tail` are latched when `req` rises; a register change takes effect at the next frame (same convention as `line_cfg`).
- Back-to-back characters: `req` held, `busy` continuous → DE continuous. A new `req` during the tail of the previous frame keeps DE high and
  skips the lead (DE is already on); `tx_path` never does this (it waits for t3.5), the stand-alone test pins the behaviour down anyway.
- Tests (`tb/auto_de`, top = `uart_tx` + `auto_de`; SPEC §5 line "auto_de"):
  - `de_timing`: lead ∈ {0,1,2,8,16,255} × tail ∈ {0,1,2,8,16,255}; all six parity/stop combos at 12 MHz/9600, one combo at the other cells;
    measures DE rise vs start-bit fall (DE high at or before the start edge, lead window) and DE fall vs end of last stop bit (exact).
  - `never_low_mid_character`: data 0x00, 0xFF, 0x55, 0xAA and random, frames of 1…20 characters, back-to-back and with FIFO-hiccup gaps: a
    per-clock monitor asserts `uart_tx.busy ⇒ de_core` and `req ⇒ de_core`.
  - `back_to_back_keeps_de`: DE has exactly one rising and one falling edge per frame; re-request during the tail keeps DE (no glitch).
  - `config_latched_per_frame`, `reset_mid_frame`, `power_up_without_reset`.
- Mutants (≈ 30, `tb/auto_de/test_auto_de.py`, table in docs/auto_de.md): `lead_plus_1`, `lead_minus_1`, `lead_ignored`, `lead_counts_clocks`,
  `lead_not_latched`, `lead_done_early`, `tail_plus_1`, `tail_minus_1`, `tail_ignored`, `tail_from_busy_fall`, `tail_counter_7_bit`,
  `tail_not_latched`, `tail_counter_not_cleared`, `de_follows_busy_only` (drops in hiccups), `release_at_9_bits` (ignores parity/2nd stop),
  `release_one_char_after_first_start`, `de_rises_with_start`, `de_not_reset`, `idle_state_nonzero`, `rerequest_during_tail_glitches_low`,
  `rerequest_restarts_lead`, `de_high_without_req`, `de_stuck_after_reset`, `char_done_ignored`, …

## 3. tx_path

### 3.1 FIFO and frame handling (Q6, Q11)

- **TX FIFO = BRAM, 256 × 8 = 1 M9K** (measured, FPGA_RESOURCES §1a). Registers would be 2048 FF = the whole device. Inferred as `reg [7:0] mem [0:255]`
  with **registered read, one write port, one read port** (simple dual port); an asynchronous read would turn it into LUT/FF — the Supra step
  (§6) must show 1 block.
- **Store-and-forward, one frame at a time:** the CPU writes bytes (TX_FIFO register), then `TX_CTRL.send` latches the length (`len`, 9 bits, ≤ 256)
  and the flags. Writes while a frame is pending/sending are **rejected** (sticky status flag `tx_wr_rejected`), the 257th byte is dropped and sets
  sticky `tx_overflow`; `send` with `tx_overflow` set or with an empty FIFO is **refused** (TX_DONE with `aborted`, 0 bytes) — a silently truncated
  frame on a bus is worse than no frame. `flush` clears pointers and the sticky flags. With CRC append the wire frame is `len + 2` ≤ 258 bytes
  (a user-chosen over-long frame is allowed and shows up as `too_long`; testing bad frames is a legitimate use).
- **Underrun cannot happen by construction:** `len` is fixed at `send`, the read pointer is bounded by it, and writes are blocked while sending. A
  defensive check (read requested while `rd == wr`) aborts with `aborted` and is covered by mutants (`len_not_latched`, `read_ignores_len`), not by a
  reachable scenario. Test `no_underrun_random_write_timing`: random write pacing before `send`, every baud, DE continuous.
- Read latency: the BRAM output register is prefetched one byte ahead; `uart_tx` takes a character only every ≥ 10 bits, so throughput is not an issue.

### 3.2 CRC append (Q7)

One `crc16_modbus` instance, fed with each byte on the clock `uart_tx` accepts it (`in_valid & in_ready`), `clear` at the first byte of the frame
(`clear` together with `valid` folds the first byte into the init value, no dead cycle). After the last data byte the next two characters are
`crc[7:0]` then `crc[15:8]` (low byte first; the register is stable ≥ 1 clock after the last fold, the next accept is ≥ 1 character later).
CRC bytes are not folded. Tests: known vector `01 03 00 00 00 01` → `84 0A`; 10k random frames vs the Python reference (`tb/common/crc.py`);
and the closing cross-check: the echoed frame goes through `frame_detector` and its EOF has `crc_ok = 1`. Mutants: `crc_high_first`, `crc_not_cleared_between_frames`,
`crc_folds_crc_bytes`, `crc_missing_last_data_byte`, `crc_appended_when_flag_clear`, `crc_not_appended_for_1_byte`, `crc_init_wrong`.

### 3.3 FSM (all states: 0 = IDLE)

`IDLE → WAIT_IDLE → LEAD → SEND → TAIL → DONE → IDLE` (+ abort edges). `send` accepted only when IDLE and mode ∈ {ADAPTER, LOOPBACK}.

### 3.4 Waiting for the bus (Q5)

- Condition: **`frame_detector.bus_idle`** (no frame open, nothing being received, line high). After a received frame it rises exactly when the EOF is
  emitted, i.e. after **silence ≥ t3.5** (with the same fixed/override/auto thresholds as framing — no second copy of the threshold logic). After our own
  frame it rises t3.5 after our echo ended, so two consecutive frames of ours are spaced ≥ t3.5 for free.
- **Gap to close — cold start:** after reset the detector has seen no character, so `bus_idle` is true at once, possibly in the middle of a foreign
  character, and without any silence having been measured. Decision **D1** (below): add one output `idle35` to `frame_detector` =
  `bus_idle` and (a character was seen since reset **or** the idle gap counters, running from reset, have reached t3.5). About +15 LUT, the
  existing outputs and events do not change; its tests + mutants are added (`cold_start_waits_t35`, `idle35_ignores_activity`, …) and the
  existing 111 detector mutants are re-run once.
- `WAIT_IDLE` leaves on the first clock `idle35` is high. **No wait timeout in hardware by default; hardware stale-frame guard** — decision **D4**:
  16-bit `TX_WAIT_MS` (0 = wait forever = reset value, firmware sets e.g. 1000): a pending frame that has not got the bus within the time is dropped
  with TX_DONE `aborted`, 0 bytes. Reason: a frame queued behind a jabbering / stuck bus must not be transmitted minutes later. Cost ≈ 40 LUT
  (µs → ms prescaler + 16-bit counter); first candidate to cut if the budget gets tight. A stuck-low bus (`line_low_long`) keeps `idle35` low, so
  TX waits and the host sees the warning (Phase 5 status bit).

### 3.5 Bus becomes busy during the lead (Q5)

While `LEAD` (DE already on, txd still idle) a remote start edge makes `idle35` fall within 2–3 clocks. `tx_path` re-checks it **every clock in
LEAD and in the clock where it presents the first character**: if it is low → drop `req` (DE falls through `auto_de`, tail not applied since no
character was sent), `backed_off` is remembered for the TX_DONE flags, back to `WAIT_IDLE`. We have not put a bit on the line, only a DE with
txd = mark, so backing off is safe. After the first character is accepted there is no way back (a started character cannot be un-sent): a remote
start edge in the remaining ≤ 1 tick16 + 3 clocks is a genuine collision and is reported by the echo check (§3.7). The blind window (decision →
edge visible) of 3–4 clocks is physical and documented. Tests: `bus_busy_during_lead` injects a remote start edge at every clock offset across
the lead and the last 8 clocks before the first accept (lead 0 and 255).

### 3.6 `own_tx` (Q8)

`own_tx` = high from the clock the first character is accepted (≥ 1 clock before txd falls) until `char_done` of the last character + 1 tick16.
Reasoning: the echo of character *k* has its start edge detected 2–3 clocks (+ transceiver delay ≈ 0.1 µs) after our own txd edge, which is
inside the window for every character, including the first; the last character's start edge lies 10 bits before the window ends. Not raised at DE
rise: during the lead any start edge is a remote one (we back off) and must not be flagged as ours. Also high in LOOPBACK. Tests (full chain
`uart_rx` + `frame_detector`, echo delay 0…20 clocks): every BYTE of our frame has `own_tx = 1`; a remote reply starting right after our tail
(1 bit, 3.5 chars) has `own_tx = 0`; a remote character that starts during the lead is `0`. Mutants: `own_tx_after_first_start`, `own_tx_drops_after_last_accept`,
`own_tx_sticky`, `own_tx_from_de_rise`, `own_tx_ends_at_tail_end`, `own_tx_never`.

### 3.7 Collision detection (Q9)

- A **sent-queue of depth 2** (FF, not BRAM) holds the bytes accepted by `uart_tx` and not yet echoed: the echo of character *k* arrives
  ≈ 0.44 bit **before** its `char_done`, i.e. before character *k+1* starts, so at most [in flight, holding register] are outstanding. Each echo `valid` from `uart_rx` pops the head and is
  compared (data, plus `parity_err | framing_err` of the echo counts as mismatch).
- Cases → **flag `collision`** (TX_DONE bit 0): data mismatch; echo with parity/framing error; extra echo character with the queue empty while
  `own_tx` is high. **Flag `echo_missing`** (bit 1): at `char_done` of character *k* its echo has not arrived (SPEC §2 wiring fault: `/RE` tied to
  DE, receiver off). `TX_CTRL.echo_check` (default 1; 0 for hardware without echo) disables both comparisons and the abort.
- **Abort on detection (decision D3, fixed, not configurable):** stop feeding after the current character completes (a character is never cut
  — that would produce a second, garbled character), discard the rest of the frame, run the normal tail, then TX_DONE with `aborted`, aux = characters
  actually put on the wire. Reason: after a collision the frame is destroyed anyway; continuing only prolongs the jam. LOOPBACK uses the same
  check (its echo is internal, so a mismatch there is a real bug).
- Tests: corrupt echo of character 0 / middle / last (data, framing, parity), extra character, no echo at all, `echo_check = 0`, echo delay sweep
  (queue ordering with 1-deep and 2-deep outstanding), remote start edge inside our first character. Mutants: `compare_ignores_data`,
  `compare_wrong_slot` (next byte), `echo_error_flags_ignored`, `extra_echo_not_detected`, `echo_missing_not_detected`, `collision_no_abort`,
  `abort_mid_character`, `queue_depth_1`, `echo_check_ignored`, `flag_bit_mapping_swapped`.

### 3.8 TX_DONE (Q10)

- Word: type 6, aux = characters transmitted (including appended CRC bytes), timestamp = `ts` latched at the `char_done` of the last
  character sent (end of the last stop bit — exact, not t3.5 later), flags below. Exactly one TX_DONE per `send` command, including refused,
  backed-off-then-timed-out and aborted ones (so the host never waits for a completion that does not come).
- Mechanism copied from `timestamp.v`: the event stays **pending** (40-bit `ts` register + flags + count) until `ev_grant`; `ev_valid = pending &
  ev_grant`. Phase 5 priority: `frame_detector` > TX_DONE > TS_ROLLOVER. A new `send` is not accepted while the previous TX_DONE is pending (cannot
  happen in practice: t3.5 spacing).
- **Order in the stream:** TX_DONE is emitted at the end of the last stop bit, i.e. **before** the EOF of our own frame (t3.5 later):
  `SOF, BYTE(own_tx)…, TX_DONE, EOF`. Timestamps stay non-decreasing (EOF stamp = echo char_end = TX_DONE stamp + ≈ 1 tick16). Reason: waiting for
  the EOF would never emit TX_DONE without echo (`echo_check = 0`, LOOPBACK-less hardware) and would delay the host's completion by t3.5.
  **This contradicts one sentence in event_format.md ("…EOF … followed by TX_DONE") and TX_DONE flags are "0 (reserved)" there: decision D2.**
- Proposed TX_DONE flags (event_format.md amendment, normative file → needs your OK): bit0 `collision`, bit1 `echo_missing`, bit2 `aborted` (not
  all bytes sent: CPU abort, collision, mode change, timeout, refused), bit3 `backed_off` (the bus became busy during a lead at least once —
  informational), bits 4–7 reserved 0. SPEC §3 summary line updated with it.
- Tests: exact word (type, flags, aux, ts within 1 tick16 of the ideal end of last stop bit), delivered once, held while `ev_grant` low (also
  against a simultaneous BYTE/EOF from the detector, then delivered in the first granted clock), ordering BYTE(last) < TX_DONE < EOF, `|TX_DONE.ts − EOF.ts|` ≤ 1 tick16 + 1 µs, one per send for every
  outcome. Mutants: `done_type_wrong`, `done_ts_at_accept`, `done_ts_at_de_release`, `done_not_held`, `done_twice`, `done_missing_on_abort`,
  `done_ignores_grant`, `done_aux_excludes_crc`, `done_aux_off_by_one`, `done_flags_swapped`.

### 3.9 Abort and timeouts (Q11)

| Situation | Behaviour |
|---|---|
| `abort` in IDLE | ignored |
| `abort` in WAIT_IDLE / LEAD | no character sent, DE released (no tail), TX_DONE `aborted`, aux 0 |
| `abort` in SEND | stop feeding after the current character, tail, TX_DONE `aborted`, aux = characters sent (never cut mid-character) |
| `abort` in TAIL / DONE | ignored (frame complete) |
| mode leaves ADAPTER/LOOPBACK, `rst` | mode: `de` 0 in the same clock (gate), FSM clears, TX_DONE `aborted` (if a send was pending); `rst`: everything cleared, no event |
| `send` with empty FIFO / overflow flag | refused: TX_DONE `aborted`, aux 0 |
| `TX_WAIT_MS` expired (D4) | as abort in WAIT_IDLE |
| FIFO underrun | not reachable (§3.1); defensive abort |
| FIFO write while sending | rejected, sticky flag |

Maximum DE on-time is bounded: `(len + 2) × char_time + lead + tail`; test monitor (`de_on_time_bound`) runs in every integration test.

## 4. Tests and gates (Q12)

| SPEC §5 line | Phase 4 tests |
|---|---|
| auto_de: DE high no later than the start bit edge | `de_timing` |
| auto_de: low within 1 bit after the final stop bit | `de_timing` (tail ∈ 0…16) |
| auto_de: never low mid-character (0x00, 0xFF, 0x55, random) | `never_low_mid_character` |
| auto_de: back-to-back characters keep DE high | `back_to_back_keeps_de` |
| tx_path: waits idle ≥ t3.5 before sending | `waits_for_idle` (request during a remote character / gap / just before the EOF: our start edge ≥ t3.5 after the last remote character, and ≤ t3.5 + small; free bus: starts at once; cold start after reset) |
| tx_path: appended CRC correct | `crc_append` (vector, 10k random, EOF `crc_ok`) |
| (new) bus safety | `sniff_mode_never_drives`, `mode_switch_mid_frame`, `de_gate_fault_injection`, `prove-de`, `power_up_without_reset`, `reset_mid_tx` |
| (new) own_tx / collision / TX_DONE / abort | §3.5 … §3.9 tests, `frame_content` (random frames 1…N + 254/256 bytes, bytes on the wire = FIFO + CRC), `config_matrix` (six line configs, lead/tail combos, LOOPBACK path), `no_underrun_random_write_timing` |

Cells: same fast set as Phase 3 — (12 MHz, 9600), (12 MHz, 115200), (48 MHz, 38400), (100 MHz, 19200), (100 MHz, 115200) on Verilator + Icarus smoke
for the fault-injection test; `full` adds 1200 baud at 12 MHz and the all-parity/stop sweep, heavy tests scaled per cell as in Phase 3.

**Runtime estimate (to be measured; anchor = measured Phase 3: `make test-full` 1348 s = 22.5 min, 90 detector mutants in 562 s ≈ 6 s wall per mutant
with 6 workers):** new tests ≈ 3–4 min in `make test-full` (≈ 1 min in `make test`); mutants ≈ 30 (auto_de, tiny bench, ~1 min) + ≈ 60 (tx_path with targeted
profiles, ~6 min) + 8 gate mutants (`prove-de`, seconds) + the re-run of the detector mutants for D1 (already inside the 22.5 min). Estimated
total **≈ 34 min, against the 35 min budget — no slack.** Levers if the first measurement overshoots: profile-targeted mutant runs (already supported by
`check_mutants`), fewer cells for the volume tests, `JOBS`/`MUT_JOBS` cap unchanged; mutants are never dropped. Record measured numbers in docs.

Mutation rule as in CLAUDE.md: every mutant must fail a cocotb test (or `prove-de` for the pin-gate class); survivors are reported and the test
strengthened; tables (mutant → caught by) go to docs/auto_de.md and docs/tx_path.md in the same commit.

## 5. Budget (Q6)

| Block RAM (4 × M9K) | Phase 4 | Phase 5 option B (recommended) | Phase 5 option A |
|---|---|---|---|
| TX FIFO 256×8 | **1** | 1 | 1 |
| Event FIFO | – | 2 (256×64) | 1 (256×36, 128 events) |
| Total | 1 | **3** | 2 |
| Free | 3 | 1 | 2 |

The sent-queue (2 × 8 bit), CRC and counters are FF/LUT. Nothing else in Phase 4 needs a block. Risk: the inference must produce one block, not
registers (checked in §6). Generic LUT4 estimate for Phase 4 (rough, to be measured): `auto_de` ≈ 35 / 30 FF, `tx_path` incl. CRC (41), queue, FSM, TX_DONE
(40 FF for `ts`), optional timeout (≈ 40) ≈ 220–280 LUT / 200 FF, `uart_tx` already counted. Cumulative generic ≈ 650 + 280 ≈ **930 LUT4**, just below the 1000
early-warning line **before** event_fifo and regs — the Phase 5 remainder will cross it (hard limit 1500; real-flow sign-off ≤ 1478 on 2112). Reported at the gate.

## 6. End-of-phase native synthesis (Q13)

Build only, **no flashing, no board access**: the `ag32_uart_synth` method (`run_synth.ps1`: copy `rtl/*.v` into the trial `logic/`, run the
`ag32-build-flash` skill script with `-Logic` and **without** `-Flash`, read `map.log` / Supra packing statistics; cost of a module = variant − baseline). Extend
it (a new trial `ag32_rtl_synth`, or the existing one with the new modules — decided when doing it) with variants: baseline wrapper; + `auto_de`; + `tx_path`
(with the 256×8 memory); + `frame_detector` and `timestamp` (not measured natively yet); + everything (complete Phase 1–4 design with registered I/O so nothing is
optimised away). Before running, re-check that the script and the `.ve` do not trigger any option-byte / board write (CLAUDE.md hard rules). Output, in
`docs/` (a new `docs/synth_native.md`, linked from FPGA_RESOURCES and each module doc): real LUT4 / FF / M9K per module and for the sum vs the generic `make synth`
numbers, the Fmax against 100 MHz (and 110 MHz sign-off gate), and the headroom for Phase 5 (event_fifo, regs, platform wrapper: wrapper + register file measured 69 LUT4 + 132 FF) against
the 70 % (1478 LUT4) gate and the 4 M9K.

## 7. Files touched

New: `rtl/auto_de.v`, `rtl/tx_path.v`, `tb/auto_de/`, `tb/tx_path/` (benches, echo/collision/bus models in `tb/common`), `scripts/prove_de.sh`,
`docs/auto_de.md`, `docs/tx_path.md`, `docs/synth_native.md`. Changed: `Makefile` (modules, `prove-de`), `rtl/frame_detector.v` + `docs/frame_detector.md`
+ its tests/mutants (D1), `docs/event_format.md` + SPEC §3/§6 (D2), SPEC §2 (hardware note), `docs/hw_test.md` (DE checks), `docs/ag32/OPEN_QUESTIONS.md`, `docs/ag32/FPGA_RESOURCES.md`
(TX FIFO block), CLAUDE.md only if a new process rule appears.

## 8. Decisions needing your OK before coding

| # | Decision | Recommendation |
|---|---|---|
| D1 | Cold-start guard: add `idle35` output to `frame_detector` (touches a closed phase; +~15 LUT; detector mutants re-run) vs. only `bus_idle` and let firmware wait t3.5 after enabling ADAPTER | add `idle35` |
| D2 | Amend normative event_format.md: TX_DONE flags (collision, echo_missing, aborted, backed_off) and the order `…BYTE, TX_DONE, EOF` | yes |
| D3 | Collision / missing echo → abort at the next character boundary (fixed), `echo_check` bit to disable | yes |
| D4 | Hardware wait-timeout register `TX_WAIT_MS` (stale-frame guard, ~40 LUT) in Phase 4 | yes, cut first if over budget |
| D5 | DE lead/tail in tick16, 8 bit, defaults 0 / 0 | yes |
