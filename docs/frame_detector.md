# frame_detector

Source: `rtl/frame_detector.v` (instantiates `rtl/crc16_modbus.v`). Time base: [timestamp.md](timestamp.md). Tests: `tb/frame_detector/`
(`fdlib.py` = bus model, monitors, stream model and exact oracle; `tb_frame_detector.py` = the tests; `fd_top.v` = baud_gen + uart_rx +
timestamp + frame_detector + the event merge of the future core). Event words: [event_format.md](event_format.md).

Turns the characters of `uart_rx` into `SOF`, `BYTE…`, `EOF` events (Modbus RTU framing by silence), with on-the-fly CRC, gap and error flags.

## Interface

| Port | Meaning |
|---|---|
| `CLK_HZ` (parameter) | Used only to compute the "above 19200 baud" threshold of `baud_inc`. |
| `clk`, `rst` | Synchronous, active-high reset. All state encodings are such that **all registers 0 = idle, no frame open** (FPGA power-up without reset). |
| `rxd_s`, `busy`, `start_edge`, `valid`, `data`, `parity_err`, `framing_err`, `brk` | From `uart_rx` (`rxd_s` = the synchronized line, 2 clocks late). The detector relies on `data` and the flags being held until the next `valid`. |
| `tick16`, `tick_us`, `ts[39:0]` | Time base: `baud_gen`'s 16× tick, `timestamp`'s 1 µs tick and counter. |
| `line_cfg`, `baud_inc`, `t15_ovr`, `t35_ovr` | Live configuration. `t15_ovr` / `t35_ovr`: 16-bit µs, **0 = automatic, independent per threshold**. |
| `own_tx` | Level from `tx_path` (high from the first accepted character to one tick16 after the last one ended, docs/tx_path.md). Latched at each `start_edge` into `BYTE.own_tx`. Relies on the transceiver echo (SPEC section 2). |
| `ev_dropped` | One-clock pulse from the event FIFO: a push was rejected. Sets `EOF.overflow_in_frame` when a frame is open. |
| `ev_valid`, `ev_word[63:0]` | The event, valid only (no ready), **at most one event per clock**; combinational from held registers. |
| `bus_idle` | **The one safe "bus is free" signal** `tx_path` waits for: no frame open, no character being received (also not in the clock where `valid` is high), the line high, **and t3.5 of silence seen since reset** (`quiet`, below). 0 at power-up and after reset. |
| `line_low_long` | The synchronized line has been low for ≥ t3.5 (same threshold logic as the frame split); falls two clocks after the line is high again. |

## Behaviour

**Events.** The first character after an EOF (or after reset) is a new frame: `SOF` in the clock after `uart_rx`'s `valid`, `BYTE` in the next
clock (a held `data`/stamp register feeds both); later characters give a `BYTE` in the clock after `valid`. A glitch (an unqualified
`start_edge` without `valid`) produces nothing. `EOF` is registered one clock after the decision and always comes before the next `SOF`.
`SOF`/`BYTE` carry the stamp of the character's start bit (latched at `start_edge`, 3 … 4 clocks after the real edge, see timestamp.md). A start edge in the
2-clock window of the previous character's events is not stamped (a real edge cannot come that early; only a glitch can).

**Gap measurement.** The gap is the idle-high time from `char_end` (the end of the previous character) to the next start edge.
- `char_end` = the 7th `tick16` after `valid`: `valid` is at tick 9 of the last stop bit and the bit ends at tick 16. A `tick16` in the same clock as `valid` counts as
  tick #1 (only possible when ticks come on adjacent clocks, i.e. `CLK_HZ < 32 · baud`, outside the test matrix). The `timestamp` counter is latched there: that is the EOF stamp.
- Two counters restart at `char_end` and count while the synchronized line is high and `uart_rx` is not receiving:
  `tick16` for the character-time thresholds, `tick_us` for the fixed thresholds and the overrides (so a break pauses them, and a noise glitch
  delays EOF by about the 9/16 bit `uart_rx` needs to reject it).
- Thresholds, `cb = 10 + parity + second stop bit` character bits, all compared as `count ≥ T` (frame ends) / `count > T` (violation):

| Mode | t1.5 | t3.5 | When |
|---|---|---|---|
| character time | 24 · cb tick16 | 56 · cb tick16 | baud ≤ 19200 (exact bit fractions, no multiplier) |
| fixed | 750 µs | 1750 µs | `baud_inc` > `inc(19200)` · (1 + 1/128), i.e. baud above 19200 plus a 0.8 % margin (more than the 0.5 % baud error) |
| override | `t15_ovr` µs | `t35_ovr` µs | register ≠ 0, per threshold; if `t35_ovr` ≤ `t15_ovr` the t3.5 rule wins |

- `gap ≥ t3.5`: EOF as soon as the counter gets there (before the next SOF). `t1.5 < gap < t3.5`: the next BYTE has `gap_violation_before` and the EOF
  `gap_violation`; the frame goes on. A character whose start edge comes before `char_end` (a remote clock faster than ours) has gap 0.
- **Quantization (documented limit):** `char_end` is on the `tick16` grid, so the EOF stamp is quantized to **up to 1/16 bit (≈ 6.5 µs at 9600 baud, ≈ 0.54 µs at 115200)**;
  this bounds the accuracy of response times (response SOF − request EOF), on top of the remote-clock term in event_format.md. The µs thresholds
  inherit the same 1/16 bit because their gap starts at `char_end`. All counts are exact ± one counting unit (a `tick16` or a µs) against the true gap.

**Errors inside a frame.** A parity error, a framing error and a break do not split the frame: the BYTE carries the flags, the EOF aggregates them. A break is one BYTE (0x00, framing_err + break); the line held
low pauses the timers, so EOF comes t3.5 after the line is high again, stamped at the end of the break *character*. A normal character is low for at most 9 bit times, far below t3.5.

**Length.** Count is 12 bits, saturating at 4095; `too_short` = count < 4, `too_long` = count > 256 (set at the 257th byte). BYTE events keep flowing for every character;
nothing is truncated. `crc_ok` is the plain residual of the whole frame, independent of the length.

**CRC.** `crc16_modbus` gets `valid` = `uart_rx`'s `valid` and `clear` = "no frame open" in the same clock, so the first byte of a frame clears and folds in one step. `crc_ok` is read when the EOF is
emitted (≥ 1 ms after the last byte). Bytes with errors are folded as received.

**Configuration changes.** Character length, fixed/character mode and the overrides follow the live inputs while no frame is open and nothing is being received, and are **frozen from every
`start_edge`**: the gap before a character is judged with the previous character's thresholds, the gap after it with the new ones (uart_rx latches `line_cfg` per character the same way). No EOF decision is taken
while a character is being received (otherwise a relatched, smaller t3.5 would split the frame in the middle of the character — found by the test `config_changes`). Mid-frame changes are "defined and safe", not
meaningful: exactly one EOF per frame, nothing lost. A `baud_inc` change rescales a gap in progress; `baud_inc = 0` stops the tick16-based timers (and uart_rx).

**Reset and power-up.** Reset clears every register including a pending SOF/BYTE/EOF: nothing comes out after it, the next frame counts from 1. With all registers 0 and no reset (FPGA configuration) the detector is idle, `bus_idle` is 0 (cold start, below) and the
first frame is complete. A line held low through reset gives no character, `bus_idle` stays 0 and `line_low_long` rises t3.5 after (the configuration follows the live inputs while idle).

**Cold start: `bus_idle` after reset (decision D1, Phase 4).** Right after a reset the detector has not seen the bus: a transmitter must not start in the middle of someone else's character, and Modbus wants t3.5 of silence before the first frame. So `bus_idle` is gated with a flop `quiet` (reset 0; all-zero power-up = not quiet). `quiet` is set by the first EOF, or by **t3.5 of continuous line-high silence with no character at all**: in the cold phase (`~quiet & ~in_frame`) the gap counters `g16` / `gus` run from reset with the same thresholds (character time, fixed 750 / 1750 µs, overrides, live configuration) and restart whenever the synchronized line is low (a character or a glitch always makes it low first); `quiet` is set when `ge35` is reached. After that `bus_idle` is the old rule. A reset clears `quiet`. The cold t3.5 uses the configuration live during the silence: write BAUD_CFG / LINE_CFG while the core is held in reset (Phase 5). No other consumer needed the old semantics (only `tx_path`, and the tests, which now expect 0 after a reset).

**`own_tx`.** Latched at `start_edge`, so the flag is the value 2 … 3 clocks after the character's real start. tx_path must hold the level through the echo's start edges (SPEC Phase 4).

**`ev_dropped`.** Sets the overflow flag if a frame is open (from the clock after SOF's `valid` until its EOF), also in the clock where a later character's `valid` is high.

**Event collisions.** The detector itself never emits two events in one clock. TS_ROLLOVER (and TX_DONE in Phase 4) wait for a grant (timestamp.md).

## Tests (`make test-frame_detector`; cells = one (CLK_HZ, baud))

Two checking layers (`fdlib.py`): the **stream model** derives the expected SOF/BYTE/EOF stream from the SPEC with the true start/end times of every character
the bus model drove, and compares types, flags and counts exactly and timestamps / EOF emission time within the quantization bands (a gap inside a threshold's band is a test bug and raises);
the **exact oracle** takes the observed `tick16` / `tick_us` / `valid` pulses and the driven edge times and computes the exact number of ticks the detector must have counted in each gap, hence the exact decision — this is what pins
`≥` vs `>`, the 24 / 56 factors, the 7-tick `char_end` and the EOF-versus-start-edge race, which no tolerance can.

| Test | What it checks |
|---|---|
| `frames_normal` | random frames (1…9 bytes, good/bad CRC), gaps < t1.5, silences > t3.5, all parity/stop combos of the cell; data, flags, counts, stamps, EOF time, `bus_idle` at every event; start_edge latency (2, 3] clocks |
| `gap_thresholds_exact` | t1.5 and t3.5: 1/3-unit steps over ±2.5 units, then clock by clock across the mixed region, plus random probes until the counts T−1, T (t3.5) / T, T+1 (t1.5) have been seen — each gap against the oracle |
| `register_overrides` | o35 only, o15 only, o35 ≤ o15, both, o35 above auto, cleared (0 = auto); same sweeps |
| `errors_in_frame` | parity / framing errors mid-frame and on the first character, breaks mid-frame and ending a frame (held 2 × t3.5, `line_low_long` for that one only) |
| `frame_lengths` | 1…5 bytes, and 256 / 257 (300 in the full matrix) where affordable; `long_frames_saturate` (volume cell): 4094…4100 bytes |
| `crc_wiring` | good, bad, good after bad, 3-byte residual 0 (crc_ok + too_short), first byte 0x00, extra byte, CRC sampled after the last byte |
| `violation_then_back_to_back` | gap in (t1.5, t3.5) flags only the next character; back-to-back characters from a 2.5 % fast remote are not flagged |
| `config_changes` | frozen per character (E1↔N1↔O2, t3.5 and t1.5), live while idle, parity code 3 = none; `baud_change_between_frames` |
| `reset_mid_frame` | reset mid-character / between characters / in the t3.5 timer / in the `valid` clock / in the SOF clock: nothing after it; next frame complete |
| `power_up_without_reset` | every register deposited as 0, no reset: idle, `bus_idle` low, first frame complete |
| `cold_start_silence` | after a reset `bus_idle` is low and rises **exactly** at the T-th tick (tick16 or µs, counted from the last activity; character time, fixed and override units); a reset after the bus was quiet clears it; glitches (also one just before the end) restart the silence; a character in the middle of the wait postpones `bus_idle` to its EOF (one rise, at the EOF clock) |
| `line_low_through_reset` | line low through reset: no events, `line_low_long` at t3.5, falls when the line is high, `bus_idle` still low, next frame fine |
| `glitches` | low glitches 0.08…0.4 bit on an idle line, between characters and in the silence: no extra events; EOF later by the 9/16-bit pause (lower bound asserted); `bus_idle` low while `uart_rx` decides |
| `own_tx_latched_at_start_edge`, `overflow_in_frame` | latch point of `own_tx` (inverted after the start bit); `ev_dropped` right after SOF, in a `valid` clock, between frames |
| `line_low_long_flag` | low pulses around t3.5: exact tick count decides whether the flag rises (T−1/T coverage), falls exactly 2 clocks after the line is high; also with override |
| `rollover_collisions` (cell with `TS_W = 1`) | 120 frames with a TS_ROLLOVER every 2 µs: detector events unchanged, rollover words delivered once with consecutive epochs, ≥ 2 detector events coincided with a waiting rollover |

Cells: fast = (12 MHz, 9600), (12 MHz, 115200), (48 MHz, 38400), (100 MHz, 19200), (100 MHz, 115200) on Verilator; Icarus smoke = (12 MHz, 19200), (48 MHz, 115200); full = 1200 and 9600 baud at 12 MHz only
plus 19200 / 38400 / 115200 at all three clocks (11 cells), the volume cell (12 MHz, 115200) and the rollover cell. Heavy tests are scaled per cell (see `HEAVY`, `BIG_FRAMES` in the testbench).

## Runtimes (measured, WSL2, 12 cores, 7.5 GB; Verilator unless noted)

| Run | Time |
|---|---|
| `make test` (everything: 64 RTL tests incl. timestamp, frame_detector fast cells, Icarus smoke, rollover cell) | 107 s |
| `make mutate-timestamp` (21 mutants) | 56 s wall |
| `make mutate-frame_detector` (90 mutants, 6 in parallel) | 562 s wall |
| `make test-full` = 161 tests + `make mutate` (all 6 modules, 159 mutants), end of Phase 3 | 1348 s = 22.5 min (tests 12 min 08 s, mutation 10 min 18 s) |
| **`make test-full` = 182 tests + `prove-de` + `make mutate` (all 8 modules, 274 mutants), end of Phase 4** | **1810 s = 30.2 min** (tests 14 min 17 s, mutation 15 min 49 s; budget 35 min) |
| `make mutate-auto_de` (25 mutants) / `mutate-tx_path` (81) | 110 s / 511 s wall (inside the full run) |
| **End of Phase 5**: `make test-full` tests (196 tests incl. event_fifo, regs, rtutap_core; the 12 MHz / 1200 baud core cell alone 1094 s) | 1807 s = 30 min |
| **End of Phase 5**: `make mutate` (all 11 modules, 8 + 39 + 42 + 66 mutants more than Phase 4) | 1625 s = 27 min (frame_detector 1096 s and rtutap_core 1122 s run in parallel) |
| **Phase 5 gate in total (first, split measurement)** | ≈ 57 min against the 35 min budget: reported to the user before any trimming |
| **End-of-Phase-5 baseline, one `make test-full` end to end (1200-baud cell removed from the core matrix)** | **3321 s = 55 min 21 s**: 196 tests (prove-de, 195 pytest) 1647 s = 27.5 min, then `make mutate` 1653 s = 27.5 min (frame_detector 1134 s and rtutap_core 1149 s are the longest, 11 modules, 8 + 25 + 5 + 20 + 21 + 42 + 66 + 39 + 83 + 13 + 10 + 101 = 433 mutants all caught). Still above the 35 min budget: the cost is the mutation of the two biggest benches and the full cells of frame_detector; the user decides about trimming |

Where the time goes: the simulator runs 10 ms (100 MHz) … 100 ms (12 MHz) of simulated time per wall second, and a 1200-baud t3.5 alone is 32 ms. The exhaustive sweeps (all 6
parity/stop combos, all override cases, 1/3-unit steps plus clock-by-clock plus random probes) therefore run in the 12 MHz cells from 9600 baud up; the 1200-baud and 48 / 100 MHz cells run one
combo and the `o35`-only case (`REDUCED` in the testbench) — the logic does not depend on the clock or the baud, only its units do. The first full run (before this reduction) took 39 min; the
12 MHz / 1200 baud cell alone was 1248 s (`gap_thresholds_exact` 688 s, `register_overrides` 415 s). Memory: about 100 MB per test worker and 300 MB per Verilator build (peak 4.9 GB during the
mutation phase); `JOBS` / `MUT_JOBS` in the Makefile cap the parallelism (an unlimited `-n auto` was in use when the WSL VM stopped once during `make test-full`; the cause was not established, a power
loss is possible).

## Measured

- `start_edge` latency after the real falling edge: 2.00 … 2.99 clocks at 12 / 48 / 100 MHz (13 … 99 characters per cell; asserted `2 < latency ≤ 3`), so the stamp register (one clock later) is 3 … 4 clocks late.
- Gap counts: for every probed gap the detector's decision equals the exact tick count of the oracle, at 12 / 48 / 100 MHz and 1200 … 115200 baud, including the clock-by-clock sweeps across each flip. The count is within
  about +1 / −1 unit of the true gap (`char_end` is on the tick16 grid: up to 1/16 bit early; observed, e.g., +4 µs at 9600 baud for a µs threshold).
- Synthesis (generic Yosys `abc -lut 4`, `make synth`, CLK_HZ 100 MHz): `frame_detector` **376 LUT4 / 215 FF** (377 / 214 before the cold-start change; native Supra 437 LUT4 / 206 FF with the wrapper's observers, docs/synth_native.md) (includes its `crc16_modbus`, 41 / 16), `timestamp` **85 / 62**. Phases 1 … 3 together
  (baud_gen 85, uart_rx 51, uart_tx 54, crc16 41 inside the detector, detector 336 without it, timestamp 85) ≈ 650 LUT4, below the 1000 early-warning line for `rtutap_core` (the remaining modules are tx_path, auto_de,
  event_fifo, regs). The native Supra flow was not run for these two modules (Phase 7 gate); the generic count over-counts carry arithmetic.

## Not covered / unreachable

- A `tick16` in the same clock as `uart_rx`'s `valid` (the `CHAR_END_TICKS - 1` branch) needs ticks on adjacent clocks, i.e. `CLK_HZ < 32 · baud`; no cell of the matrix has that, so a mutant that drops the branch is equivalent there.
  It is correct by construction and kept for generality.
- The "no start stamp in the 2-clock window after `valid`" gate only differs from an ungated design for a glitch placed within two clocks of the vote tick; not driven by the tests.
- Redundancy removed instead of tested: `viol_l` has no `~ge35` term (a gap ≥ t3.5 has already cleared `in_frame` when the start edge is seen).
- Mid-frame changes of `line_cfg` / `baud_inc` are only checked for safety (one EOF per frame, nothing lost), not for meaning.

**Equivalent mutants (cannot be killed, deliberately not in the list):**
- `cold_clear_not_registered` (Phase 4.1): clearing the cold-start counters on `cold & ~rxd_s` instead of the registered `cold_clr_q`. Counting is gated by the equally delayed `cnt_en_q`, so clearing one clock earlier
  leaves the same counter value and the same `quiet` (the clear and the count are never both effective in the clock where they differ). The registered form is kept because it takes `rxd_s` off the wide clear path.
- `CHAR_END_TICKS - 1` branch: see the first bullet above.

## Phase 4.1: registered counter enable (timing)

The native Supra run of the Phase 1–4 design (docs/synth_native.md) put the worst path at `uart_rx.rx_s2` → clock-enable of the gap counters (`cnt_en = (armed | cold) & rxd_s & ~busy`, fan-out 11 + 16 flops + cold-start clear).
`cnt_en` and `cold & ~rxd_s` are therefore registered once (`cnt_en_q`, `cold_clr_q`) and the counters use the registered copies.

- **Latency:** the counters pause one clock later after the line goes low (they count a tick that is visible in that clock) and resume one clock later after `char_end` (a tick visible in the first armed clock is not counted).
  The 1-clock shifts act on tick16 (≥ 6 clocks apart in the matrix) and tick_us (12 … 100 clocks apart), so a count changes by **at most one counting unit, and only when a tick falls exactly in that clock** — inside the existing ± 1 unit quantization
  of the gap (the count is already within ±1 unit of the true gap because `char_end` is on the tick16 grid). The EOF decision (t3.5) needs `~busy`, so it still sees the count up to the old stop point; the violation decision (t1.5) is taken at `start_edge`
  and sees the count one clock later. The exact oracle (`gap_counts`) models both (`late=True` for t1.5) and the resume clock; the cold-start test expects `bus_idle` one clock later.
- **Tests:** unchanged otherwise; mutants `counter_enable_not_registered` and `counter_enable_registered_twice` (both caught by `gap_thresholds_exact`, `register_overrides`, profile `fixed`, where a tick_us comes every 12 clocks).

## Mutation check (`make mutate-frame_detector`)

99 damaged copies of the RTL (90 from Phase 3 + 9 for the cold-start rule `quiet`, Phase 4), each built into the testbench of the profile that must catch it (`char`: 12 MHz / 19200 baud; `fixed`: 12 MHz / 38400 baud; `volume`: 12 MHz / 115200, 4094 … 4100-byte frames), the
unmodified RTL through the same path first for each profile; **101/101 caught** (complete run of 2026-10-26: wall 1218 s with 6 workers inside `make test-full`; the earlier figure was 99/99, wall 927 s, 562 s for the first 90 alone). A mutant only counts if a cocotb test failed (a build error aborts the check). Survivors found while the
tests were written, fixed by strengthening the tests (the mutants were not changed): `crc_skips_bytes_with_errors` (no frame with errors had a valid CRC: the error frame now has a good CRC and must show
crc_ok = 1 together with the flags), `overflow_counted_outside_frames` (the drop pulse in the `valid` clock of a frame's first character must not count), and earlier: `eof_decided_while_receiving` was a real RTL bug
found by `config_changes` (a relatched, smaller t3.5 split the frame in the middle of the next character). `RTUTAP_ONLY_MUTANTS=name,name make mutate-frame_detector` re-checks selected mutants.

| Mutant | Caught by |
|---|---|
| `t15_factor_23` | gap_thresholds_exact, register_overrides |
| `t15_factor_25` | gap_thresholds_exact, register_overrides, config_changes |
| `t35_factor_55` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `t35_factor_57` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, reset_mid_frame, power_up_without_reset, line_low_through_reset, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `t15_ignores_character_length` | gap_thresholds_exact, register_overrides, config_changes |
| `t35_ignores_character_length` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `ge35_char_strict` | gap_thresholds_exact, register_overrides |
| `gt15_char_nonstrict` | gap_thresholds_exact, register_overrides |
| `ge35_fixed_strict` | gap_thresholds_exact, register_overrides |
| `gt15_fixed_nonstrict` | gap_thresholds_exact, register_overrides |
| `fixed_t35_1749` | gap_thresholds_exact, register_overrides, line_low_long_flag |
| `fixed_t15_751` | gap_thresholds_exact, register_overrides |
| `fixed_values_swapped` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `fixed_mode_never` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `fixed_mode_always` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `fixed_mode_includes_19200` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `fixed_mode_threshold_far_above` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `char_end_6_ticks_after_valid` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, own_tx_latched_at_start_edge |
| `override35_ignored` | register_overrides |
| `override15_ignored` | register_overrides |
| `override35_zero_is_not_auto` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `override35_strict` | register_overrides |
| `override15_nonstrict` | register_overrides |
| `override35_counted_in_tick16` | register_overrides |
| `override35_not_latched` | register_overrides, line_low_long_flag |
| `override15_not_latched` | register_overrides |
| `counters_run_while_line_low` | gap_thresholds_exact, register_overrides, errors_in_frame |
| `counters_run_while_receiving` | glitches |
| `counters_not_restarted_at_char_end` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `start_edge_clears_counters` | glitches |
| `violation_ignores_armed` | violation_then_back_to_back |
| `eof_ignores_armed` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, glitches, own_tx_latched_at_start_edge, overflow_in_frame |
| `eof_decided_while_receiving` | config_changes |
| `eof_decided_in_valid_clock` | config_changes |
| `byte_violation_stale_on_first` | gap_thresholds_exact, register_overrides, config_changes |
| `eof_gap_violation_stale_on_first` | gap_thresholds_exact, register_overrides, config_changes |
| `eof_parity_flag_not_accumulated` | errors_in_frame |
| `eof_framing_flag_not_accumulated` | errors_in_frame |
| `eof_gap_violation_not_accumulated` | register_overrides, violation_then_back_to_back |
| `eof_parity_flag_ignores_first_char` | errors_in_frame |
| `eof_framing_flag_ignores_first_char` | errors_in_frame |
| `count_not_restarted_at_sof` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, glitches, own_tx_latched_at_start_edge, overflow_in_frame |
| `count_wraps_at_4096` | long_frames_saturate |
| `count_saturates_at_4094` | long_frames_saturate |
| `too_short_at_4_bytes` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, glitches |
| `too_short_below_3` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes |
| `too_long_at_256_bytes` | frame_lengths |
| `too_long_above_257` | frame_lengths |
| `crc_never_cleared` | frames_normal, errors_in_frame, crc_wiring, baud_change_between_frames, power_up_without_reset |
| `crc_cleared_on_every_byte` | frames_normal, errors_in_frame, crc_wiring, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset |
| `crc_skips_bytes_with_errors` | errors_in_frame |
| `crc_ok_inverted` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `crc_ok_sampled_at_last_valid` | frames_normal, errors_in_frame, crc_wiring, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset |
| `sof_not_emitted` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `sof_on_every_character` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `byte_missing_after_sof` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `eof_stamped_with_start_of_last_char` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `byte_stamped_with_char_end` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `sof_stamped_with_char_end` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, own_tx_latched_at_start_edge, overflow_in_frame |
| `char_end_never_stamped` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `eof_flags_gap_and_framing_swapped` | gap_thresholds_exact, register_overrides, errors_in_frame, config_changes, violation_then_back_to_back |
| `byte_flags_parity_and_framing_swapped` | errors_in_frame |
| `byte_data_inverted` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `eof_type_wrong` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `own_tx_taken_live` | own_tx_latched_at_start_edge |
| `own_tx_latched_at_valid` | own_tx_latched_at_start_edge |
| `own_tx_sticky` | own_tx_latched_at_start_edge |
| `overflow_flag_stale_on_first` | overflow_in_frame |
| `overflow_counted_outside_frames` | overflow_in_frame |
| `overflow_never_set` | overflow_in_frame |
| `overflow_missed_in_valid_clock` | overflow_in_frame |
| `bus_idle_ignores_line` | cold_start_silence (the line goes low on a quiet bus; `line_low_through_reset` no longer sees it since `quiet` is 0 there) |
| `bus_idle_ignores_receiving` | glitches |
| `bus_idle_ignores_valid_clock` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `bus_idle_ignores_open_frame` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame |
| `line_low_long_never` | errors_in_frame, line_low_through_reset, line_low_long_flag |
| `line_low_long_sticky` | errors_in_frame, line_low_through_reset, line_low_long_flag |
| `line_low_long_ignores_line_level` | line_low_long_flag |
| `line_low_char_strict` | line_low_long_flag |
| `line_low_fixed_strict` | line_low_long_flag |
| `line_low_override_strict` | line_low_long_flag |
| `line_low_timer_kept_while_high` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, frame_lengths, crc_wiring, config_changes, baud_change_between_frames, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `config_always_live` | config_changes |
| `config_only_at_start_edge` | line_low_through_reset |
| `character_length_ignores_parity` | frames_normal, gap_thresholds_exact, register_overrides, errors_in_frame, config_changes, reset_mid_frame, power_up_without_reset, line_low_through_reset, glitches, violation_then_back_to_back, own_tx_latched_at_start_edge, overflow_in_frame, line_low_long_flag |
| `character_length_ignores_second_stop` | frames_normal, gap_thresholds_exact, errors_in_frame, config_changes |
| `parity_code_3_counts_as_parity` | config_changes |
| `reset_keeps_frame_open` | reset_mid_frame |
| `reset_keeps_pending_byte` | reset_mid_frame |
| `reset_keeps_pending_sof` | reset_mid_frame |
| `cold_quiet_set_by_reset` | line_low_through_reset, cold_start_silence |
| `cold_quiet_not_cleared_by_reset` | line_low_through_reset, cold_start_silence |
| `bus_idle_ignores_quiet` | power_up_without_reset, line_low_through_reset, cold_start_silence |
| `cold_silence_never_completes` | cold_start_silence |
| `cold_uses_t15` | cold_start_silence |
| `cold_not_restarted_by_low` | cold_start_silence |
| `cold_quiet_not_set_by_eof` | frames_normal, cold_start_silence |
| `cold_quiet_set_by_start_edge` | cold_start_silence |
| `cold_ignores_open_frame` | gap_thresholds_exact, register_overrides, config_changes, glitches, violation_then_back_to_back |
