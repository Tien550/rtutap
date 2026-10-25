# event_fifo

Source: `rtl/event_fifo.v`. Tests: `tb/event_fifo/` (`evf_top.v` = the FIFO with its own clock and its internal state exposed, `tb_event_fifo.py` = the tests with a cycle-exact Python model).
Event words: [event_format.md](event_format.md); register view: [registers.md](registers.md); core: [rtutap_core.md](rtutap_core.md); plan: [phase5_plan.md](phase5_plan.md).

256 × 64-bit events in block RAM (**2 M9K**, measured: FPGA_RESOURCES §1a), one push per clock, drop counting and the OVERFLOW event.

## Interface

| Port | Meaning |
|---|---|
| `clk`, `rst` | Synchronous active-high reset. Every register resets to 0 and 0 is the empty FIFO (power-up without reset is an empty FIFO). |
| `in_v`, `in_word[63:0]` | The merged event of the core (at most one per clock; the merge is in `rtutap_core`). Registered inside (`pv`, `pw`): the RAM write and the full / drop decision use the registers, so nothing combinational from the event sources reaches the memory. |
| `ts[39:0]` | Timestamp of the OVERFLOW event (the µs counter of the clock the marker is written in). |
| `pop`, `head[63:0]`, `nonempty` | `pop` (one clock) discards the head when the FIFO is not empty (a pop of an empty FIFO changes nothing). `head` is the RAM read register of the read address: valid whenever `nonempty` is 1, except in the clock after a `pop`. `nonempty` is `count != 0` delayed by one more clock so that `head` is already valid when it rises. |
| `dropped` | One-clock pulse, one clock after a push was dropped (`frame_detector.ev_dropped`: sets `EOF.overflow_in_frame`). |
| `drop_count[15:0]`, `drop_clr` | Events dropped since `drop_clr`, **saturating at 65535**. |

## Behaviour (per clock, decided on the registered push `pv`)

- Not full and no hole pending: the event is written.
- Full, or a hole is pending (`drop_run != 0`): the event is **dropped**: `drop_run` (12 bit, saturating at 4095, flag `sat` when it clipped) and `drop_count` count it, `dropped` pulses.
- A hole is pending and there is room: the **OVERFLOW event** (type 4, flags bit0 = `sat`, aux = `drop_run`, timestamp = `ts` of that clock) is written first; `drop_run` and `sat` restart. An event that arrives in exactly that clock is dropped and starts the next
  hole (count 1): nothing is reordered and no marker is lost. Events after the marker are pushed normally.
  Consequence: the marker takes the slot that a pop freed, so the FIFO is full again right after it: one more pop is needed before the next event is stored.
- Order of the stream = order of pushes. The marker sits exactly where the hole is: words before it are the last delivered events, the words after it are the first events pushed after the space returned.

Depth: 256 events = 22 ms of worst-case traffic at 115200 baud (SPEC §6 Phase 5); the long buffer for host stalls is the CPU RAM ring.

## Tests (`make test-event_fifo`)

| Test | What it checks |
|---|---|
| `push_pop_order_and_latency` | order and content of 7 events; the first cycle with `nonempty` already shows the event on `head` |
| `overflow_marker_sequence` | fill to 256, 5 dropped (`drop_count`, `drop_run`); one pop: the marker (type, flags, aux 5, timestamp) is written right after the 256th event and before the next pushed event; the FIFO is full again after the marker |
| `saturation` | 4095 + n drops: `drop_run` clips with the saturated flag in the marker; `drop_count` saturates at 65535 (70000 drops), clears with `drop_clr` and counts again |
| `pop_on_empty_and_reset` | pop of an empty FIFO; reset part filled (write pointer ≠ read pointer) and reset full with a hole pending and `sat` set: everything back to empty, the first event after the reset is read back |
| `stress_against_model` | 40 000 random cycles (fill / drain / steady / burst-at-full phases, random clears, random words) against the cycle-exact model: `nonempty`, `dropped`, `drop_count`, count, `drop_run`, `sat` every clock and `head` whenever valid; coverage asserted (markers, collisions, drops while full, pop on empty, push + pop in one clock) |
| `power_up_without_reset` | every register deposited as 0, no reset: empty, works |

Icarus runs the same tests with fewer cycles (smoke).

## Mutation check (`make mutate-event_fifo`)

**42/42 caught (wall 149 s, 6 workers)**.

| Mutant | Caught by |
|---|---|
| `full_at_255` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `never_full` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `marker_written_while_full` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `marker_only_when_empty` | overflow_marker_sequence, saturation, stress_against_model |
| `marker_type_wrong` | overflow_marker_sequence, saturation, stress_against_model |
| `marker_saturated_flag_missing` | saturation |
| `marker_saturated_flag_in_bit1` | saturation |
| `marker_count_off_by_one` | overflow_marker_sequence, saturation, stress_against_model |
| `marker_timestamp_zero` | overflow_marker_sequence, saturation, stress_against_model |
| `marker_not_stored` | overflow_marker_sequence, saturation, stress_against_model |
| `event_overtakes_marker` | stress_against_model |
| `collision_event_not_counted` | stress_against_model |
| `marker_keeps_saturated_flag` | saturation |
| `hole_drops_not_counted` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `drop_run_wraps` | saturation, pop_on_empty_and_reset |
| `saturated_flag_never_set` | saturation, pop_on_empty_and_reset |
| `drop_run_saturates_at_4094` | saturation, pop_on_empty_and_reset |
| `drop_count_wraps` | saturation |
| `drop_count_saturates_at_65534` | saturation |
| `drop_clr_ignored` | saturation, stress_against_model |
| `drop_clr_loses_to_drop` | stress_against_model |
| `dropped_pulse_missing` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `dropped_pulse_for_marker` | overflow_marker_sequence, saturation, stress_against_model |
| `pop_on_empty_moves_pointers` | pop_on_empty_and_reset, stress_against_model |
| `pop_on_empty_moves_read_pointer` | pop_on_empty_and_reset, stress_against_model |
| `read_pointer_not_advanced` | all 6 tests |
| `marker_does_not_advance_write_pointer` | overflow_marker_sequence, stress_against_model |
| `count_ignores_pop` | all 6 tests |
| `count_ignores_marker` | overflow_marker_sequence, saturation, stress_against_model |
| `nonempty_stays_after_last_pop` | all 6 tests |
| `nonempty_misses_first_write` | all 6 tests |
| `nonempty_not_delayed` | all 6 tests |
| `head_reads_write_address` | all 6 tests |
| `push_register_stuck` | all 6 tests |
| `push_valid_stuck` | all 6 tests |
| `write_pointer_not_reset` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `read_pointer_not_reset` | overflow_marker_sequence, saturation, pop_on_empty_and_reset, stress_against_model |
| `count_not_reset` | pop_on_empty_and_reset, stress_against_model |
| `nonempty_flag_not_reset` | pop_on_empty_and_reset |
| `hole_not_reset` | pop_on_empty_and_reset |
| `saturated_not_reset` | pop_on_empty_and_reset, stress_against_model |
| `drop_count_not_reset` | saturation, pop_on_empty_and_reset, stress_against_model |

## Synthesis

Generic Yosys: see `make synth`; native (Supra) numbers with the whole core: [synth_native.md](synth_native.md). The memory is inferred as one `reg [63:0] mem [0:255]` with a registered read → 2 M9K.
