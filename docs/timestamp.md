# timestamp

Source: `rtl/timestamp.v`. Tests: `tb/timestamp/`. Event format: [event_format.md](event_format.md) (TS_ROLLOVER).

Free-running microsecond counter, `TS_W` bits (40 in the product: 2^40 µs = 12.7 days), and the TS_ROLLOVER event.

## Interface

| Port | Meaning |
|---|---|
| `CLK_HZ` (parameter) | Clock frequency, integer, **≥ 1 MHz** (below that there would be more than one tick per clock). Default 100 MHz. |
| `TS_W`, `TS_INIT` (parameters) | Counter width (default 40; smaller values exist for tests) and its value after reset (default 0). |
| `clk`, `rst` | Synchronous, active-high reset: counter → `TS_INIT`, epoch → 0, tick phase restarts, pending event dropped. |
| `tick_us` | One-clock pulse once per microsecond on average (see below). Used by `frame_detector` for the fixed timings and overrides. |
| `ts[TS_W-1:0]` | The counter, +1 on every `tick_us`. Its origin is the reset, so only differences mean something. |
| `rollover` | One-clock pulse, in the clock where `ts` shows 0 after counting up from all ones. |
| `epoch[11:0]` | Rollovers since reset (the first one makes it 1), wrapping at 4096. It changes in the same clock as the pulse. |
| `ev_grant` (in), `ev_valid`, `ev_word[63:0]` (out) | The TS_ROLLOVER event: `type 5, flags 0, aux = epoch, timestamp 0`. Created at every rollover and held until `ev_grant` is high; `ev_valid = pending & ev_grant` (combinational), so the consumer sees it in the clock where it grants and the event is consumed by that clock's edge. |

## How the 1 µs tick is derived

A phase accumulator (Bresenham): each clock `acc += INC`; when `acc + INC ≥ MOD` the accumulator wraps (`acc -= MOD`) and `tick_us`
pulses one clock later. `INC / MOD = 1e6 / CLK_HZ` reduced by their gcd, computed at elaboration (constant functions):

| CLK_HZ | INC / MOD | Meaning |
|---|---|---|
| 12 MHz / 48 MHz / 100 MHz | 1 / 12, 1 / 48, 1 / 100 | a plain divide-by-N counter (a 4…7-bit accumulator) |
| 12.288 MHz | 125 / 1536 | 125 ticks in every 1536 clocks (12.288 clocks per µs: spacing 12 or 13) |
| 25.175 MHz | 40 / 1007 | |
| 33.333333 MHz | 1000000 / 33333333 | gcd 1: still exact on average, 26-bit accumulator |

Exact on average for every integer `CLK_HZ ≥ 1 MHz`: **any window of `MOD` consecutive clocks holds exactly `INC` ticks** (tested sliding
over 40 periods), and the spacing between two ticks is always `floor` or `ceil` of `CLK_HZ / 1e6` clocks. There is no drift. A plain
`CLK_HZ / 1e6` divider would be 2.4 % fast at 12.288 MHz.

## Event collisions (TS_ROLLOVER together with SOF / BYTE / EOF)

`ev_valid` of every producer is "valid only" (no ready): the FIFO takes one push per clock and cannot stall a producer, it drops and
counts. A producer with lower priority therefore keeps its event **pending** until the core grants it: `ev_grant = no higher-priority
event is valid in this clock` (Phase 5: priority `frame_detector` > TX_DONE (Phase 4) > TS_ROLLOVER). `frame_detector` never emits more
than one event per clock by construction. A delayed TS_ROLLOVER is harmless: the host rule in event_format.md already handles words
stamped before a wrap that arrive after the ROLLOVER word (and a stamp can never be later than its event). A second rollover while one
is pending would merge into it (newest epoch); with `TS_W = 40` that needs a grant withheld for 12.7 days.

The `fd_top` test top contains the same merge; a run with `TS_W = 1` (a rollover every 2 µs) puts rollovers on SOF / BYTE / EOF clocks:
every ROLLOVER word is delivered once, in order, with consecutive epochs, and the detector's own events are unchanged (see docs/frame_detector.md).

## `start_edge` latency and what it means for the stamps

`uart_rx` raises `start_edge` **2 to 3 clocks (exclusive 2, inclusive 3) after the real falling edge** of `rxd` (measured: 2.00 … 2.99 clocks over
13 … 99 characters per cell at 12, 48 and 100 MHz; the tests assert `2 < latency ≤ 3`): a real edge falls between two clock edges; the first edge after it samples the 1 into the first
synchronizer flop, the second into the second flop, the third sets the `start_edge` register. `frame_detector` copies `ts` one clock
later, i.e. **3 to 4 clocks after the real edge**: 0.25 … 0.33 µs at 12 MHz, 0.06 … 0.08 µs at 48 MHz, 0.03 … 0.04 µs at 100 MHz.

**Decision: not compensated, documented.** (1) It is a constant for every start-bit stamp (only the ±1 clock phase jitter differs), so it cancels in
every difference the host computes: SOF − SOF, BYTE − BYTE, response time = response SOF − request EOF (the EOF stamp is another counter value
captured on the same time base). (2) The origin of `ts` is the reset: an absolute offset of a fraction of a microsecond is unobservable.
(3) It is below the 1 µs quantum of the counter. Compensating would need a sub-µs phase register for no observable gain. The tests
check the stamp against the true time with a tolerance of one µs quantum plus 6 clocks.

## Tests (`make test-timestamp`)

- `tick_period_exact`: pulse width, spacing floor/ceil, exactly `INC` ticks in every window of `MOD` clocks (or cumulative drift for the
  gcd-1 clock), first tick at the analytically expected clock after reset. CLK_HZ 12, 12.288, 25.175, 33.333333, 48, 100 MHz.
- `counts_from_init_and_wraps_at_40_bits`: `TS_INIT = 2^40 − 5`: `ts` after reset, +1 per tick, the wrap over all 40 bits, `rollover`
  one clock wide exactly when `ts` shows 0, epoch 0 → 1 in the same clock, the exact event word, valid exactly once.
- `epoch_counts_and_wraps` (1 MHz, `TS_W = 2`: a rollover every 4 µs): 4200 rollovers, 12-bit epoch wraps 4095 → 0, every event word exact.
- `pending_event_waits_for_grant`: grant low for random times: `ev_valid` stays low, rollovers merge, the pending event is delivered once, in
  the clock the grant returns, with the newest epoch; with the grant high every rollover is valid in its own clock.
- `reset_restores_everything`: `ts`, epoch, tick phase and the pending event after a reset in the middle of a run (including a stale
  event being consumed in the first clock after reset).
- Icarus runs the same tests (both profiles) as a cross-simulator check.

## Mutation check (`make mutate-timestamp`)

21 damaged copies of the RTL; each must fail a cocotb test in the profile named for it (`main`: 12.288 MHz, `TS_W = 40`, `TS_INIT = 2^40 − 5`;
`small`: 1 MHz, `TS_W = 2`). **21/21 caught**, wall time 48 s with 4 workers. One mutant (`pending_not_reset`) **survived the first version of the
tests**: the reset test sampled `ev_valid` one clock too late (the first edge after reset had already cleared the stale flag), the test was
strengthened (the mutant was not changed) to sample the clock right after reset release.

| Mutant | Caught by |
|---|---|
| `period_floor_divider` (CLK_HZ / 1e6 instead of the fraction) | tick_period_exact, reset_restores_everything |
| `wrap_strictly_greater` | tick_period_exact |
| `remainder_off_by_one` | tick_period_exact |
| `accumulator_not_reset` | reset_restores_everything |
| `ts_top_bit_stuck` (39-bit counter) | counts_from_init_and_wraps_at_40_bits |
| `ts_carry_lost_bit_21` | counts_from_init_and_wraps_at_40_bits |
| `ts_init_ignored` | counts_from_init_and_wraps_at_40_bits, reset_restores_everything |
| `rollover_pulse_missing` | counts_from_init_and_wraps_at_40_bits |
| `rollover_one_tick_early` | counts_from_init_and_wraps_at_40_bits |
| `rollover_twice` | counts_from_init_and_wraps_at_40_bits |
| `epoch_not_incremented` | counts_from_init_and_wraps_at_40_bits |
| `epoch_not_reset` | counts_from_init_and_wraps_at_40_bits, reset_restores_everything |
| `pending_not_reset` | reset_restores_everything |
| `event_type_wrong` | counts_from_init_and_wraps_at_40_bits |
| `event_epoch_in_wrong_field` | counts_from_init_and_wraps_at_40_bits |
| `event_flags_set` | counts_from_init_and_wraps_at_40_bits |
| `epoch_11_bits` | epoch_counts_and_wraps |
| `valid_ignores_grant` | pending_event_waits_for_grant |
| `pending_not_held` | pending_event_waits_for_grant |
| `pending_never_cleared` | epoch_counts_and_wraps, pending_event_waits_for_grant |
| `pending_not_set` | reset_restores_everything, epoch_counts_and_wraps, pending_event_waits_for_grant |

## Synthesis (generic Yosys `abc -lut 4`, `make synth`)

See the table in docs/frame_detector.md (filled in at the end of Phase 3).
