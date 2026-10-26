# auto_de

Source: `rtl/auto_de.v` (instantiated by `tx_path`, next to `uart_tx`). Tests: `tb/auto_de/` (`auto_de_top.v` = baud_gen + uart_tx + auto_de, the
bench plays `tx_path`). Context: [tx_path.md](tx_path.md) (bus safety, the pin gate), [SPEC.md](SPEC.md) section 3 item 7.

Automatic driver-enable for the RS-485 transceiver: DE goes high before the first start bit, stays high for the whole frame, and falls after the
last stop bit. The pin-level gate (`DE pin = de_core & mode == ADAPTER`) is **not** here, it is in `tx_path`.

## Interface

| Port | Meaning |
|---|---|
| `clk`, `rst`, `tick16` | Clock, synchronous active-high reset, `baud_gen`'s 16× tick. **Every register resets to 0 and 0 is the idle state (DE off)**: an FPGA that powers up with all registers 0 and no reset pulse has DE low. |
| `lead[7:0]`, `tail[7:0]` | DE lead / tail time in **tick16 units (1/16 bit)**, 0 … 255 (up to 15.9 bit times). Like STM32 USART DEAT / DEDT. |
| `req` | From `tx_path`: "I am going to transmit". Raised at the decision, held until the last character has been **accepted** by `uart_tx`. |
| `busy` | `uart_tx.busy` (a character is on the line, or waiting for its tick16). |
| `de_core` | The internal DE. |
| `lead_done` | DE is on and the lead has elapsed: `tx_path` may present the first character. |

`auto_de` does not know the character length: "hold DE for one character after the last start bit" falls out of `uart_tx.busy` for every parity /
stop-bit combination, and it cannot drop mid-character whatever the data.

## Behaviour

- `req` rises (DE off): `de_core` rises **at the sampling edge of `req`** and the lead starts: `lead` is loaded into a down-counter that
  counts `tick16` pulses; `lead_done` rises in the clock after the `lead`-th `tick16` that is visible at or after the DE rise (`lead = 0`: with DE).
- `tx_path` presents the first character in that clock; `uart_tx` accepts it and **starts it on the next `tick16`**. So **DE rise → start bit is
  `lead` … `lead + 1` ticks** (exactly: `lead + 1` tick16 pulses lie between the two for `lead ≥ 1`; for `lead = 0` one or two, depending on whether a
  pulse falls on the DE-rise clock). The lead is quantized to one tick because the DE rise is asynchronous to the tick grid.
- DE stays high while `req` **or** `busy`: between the characters of a frame (back-to-back, one tick apart, or with gaps because the FIFO or the CPU was
  slow) it cannot fall.
- When `req` and `busy` are both low **after at least one character was sent** (`used`), the tail runs: DE falls `tail` tick16 after the end of the last
  stop bit (`busy` falls at that tick16): **exactly** `tail` pulses later, +1 clock (`tail = 0`: the clock after the end of the last stop bit).
- If `req` is withdrawn before any character was sent (back-off in the lead, abort in the lead) DE falls **at the sampling edge of the withdrawal**, no tail.
- `lead` is taken when `req` rises; `tail` is latched then too: a register change takes effect at the next frame.
- A new `req` during the tail keeps DE high (no glitch), cancels the tail and **skips the lead** (DE is already on). `tx_path` never does this
  (it waits for `bus_idle`, i.e. t3.5, and for DE to fall), the bench pins the behaviour down anyway.

## Defaults: lead 1, tail 0 (decision D5, 2026-10-25) and why

The RTL ports have no defaults (the safety state is all-zero); **the Phase 5 register `DE_TIMING` resets to lead = 1, tail = 0.**

- **lead = 1 tick** (0.54 µs at 115200 baud, 6.5 µs at 9600, 52 µs at 1200; DE rise → start bit is 1 … 2 ticks): the **driver-enable time of the
  transceiver**. When DE rises the MAX3485 driver needs some time to enable and the bus to settle before the first start bit; a lead of 0 would
  start the bit at the same instant as DE. One tick is the smallest non-zero step. **[U]** The datasheet enable / disable times of the MAX3485
  were looked up on 2026-10-26 (MAX3485: enable 45 ns typ / 90 ns max, disable 40 / 80 ns; docs/ag32/OPEN_QUESTIONS.md B8, firmware rule lead = max(1, ceil(150 ns / tick16))): one tick (0.54 µs at 115200) is enough up to 230400 baud with the 150 ns margin (up to 460800 against the bare 90 ns maximum); raise `lead` if one tick (0.54 µs at 115200) is less
  than the enable time.
- **tail = 0**: DE falls one clock after the end of the last stop bit. The stop bit is the idle level, so a driver that releases the bus a few ns
  later only *extends* the stop bit, it never truncates it. A tail of 1 … 2 ticks is the safe setting for a transceiver with a slow output
  disable; tune it with the logic analyzer (docs/hw_test.md).
- The SPEC requirement "DE low within 1 bit time after the final stop bit" holds for tail ≤ 16.

## Tests (`make test-auto_de`; cells = (CLK_HZ, baud): fast = (12 MHz, 115200), (12 MHz, 9600), (48 MHz, 38400), (100 MHz, 115200) on Verilator, smoke = (12 MHz, 115200) on Icarus, full adds (12 MHz, 1200), (48 MHz, 115200), (100 MHz, 19200))

The bench drives `req` and feeds `uart_tx` like `tx_path` does. Every expected time is derived from the observed `tick16` pulses and the sampling edges
of the driven inputs, so the timing checks are **exact equalities**, not tolerances.

| Test | What it checks |
|---|---|
| `lead_timing` | lead ∈ {0,1,2,3,16,255} × the phase of the request against the tick grid swept: DE rises at the sampling edge of `req`; the first character is accepted at the `lead`-th tick pulse + 2 clocks and its start bit is the next pulse + 1 clock; DE-rise → start bit has `lead + 1` pulses between |
| `tail_timing` | tail ∈ {0,1,2,3,16,255} × all 6 parity/stop combos: DE falls exactly `tail` pulses (tail 0: one clock) after the last `char_done`; DE high whenever `uart_tx` is busy or txd is low |
| `never_low_mid_character` | data 0x00 / 0xFF / 0x55 / 0xAA / random, characters back to back, one tick apart, and with gaps while `req` is held (all 6 combos): DE continuity, exactly one DE rise and one fall per frame |
| `rerequest_during_tail` | one DE pulse for two frames, no lead on the second (lead 255 programmed), the second frame's tail exact |
| `withdraw_before_character` | `req` withdrawn in the lead / after it, before any character: DE falls at the withdrawal edge, no tail, txd stays high; next frame exact |
| `config_latched_per_frame` | `lead`/`tail` changed right after `req` rises or during the frame: no effect on this frame, the next frame uses them |
| `reset_mid_frame` | reset in the lead / a character / the tail: DE low at the sampling edge of the reset, idle afterwards, next frame exact |
| `power_up_without_reset` | every register deposited 0, no reset: DE low, txd high, first frame exact |

## Mutation check (`make mutate-auto_de`)

The RTL is damaged on purpose; each mutant must fail a cocotb test (12 MHz / 115200). **25/25 caught (wall 110 s, 4 workers)**.

| Mutant | Caught by |
|---|---|
| `lead_plus_1` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_minus_1` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_ends_one_tick_early` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_ignored` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_counts_clocks` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_done_ignores_lead` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_counter_not_loaded` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `lead_counter_7_bit` | lead_timing, config_latched_per_frame |
| `tail_plus_1` | all 8 tests |
| `tail_minus_1` | all 8 tests |
| `tail_ignored` | all 8 tests |
| `tail_zero_runs_256_ticks` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame |
| `tail_counts_clocks` | all 8 tests |
| `tail_not_latched` | config_latched_per_frame |
| `tail_counter_not_loaded` | all 8 tests |
| `tail_counter_7_bit` | tail_timing, config_latched_per_frame, reset_mid_frame |
| `de_drops_in_gaps_between_characters` | lead_timing, tail_timing, never_low_mid_character, rerequest_during_tail, withdraw_before_character, config_latched_per_frame |
| `de_released_while_character_on_line` | all 8 tests |
| `withdrawn_request_keeps_de` | withdraw_before_character |
| `used_never_set` | all 8 tests |
| `rerequest_in_tail_ignored` | rerequest_during_tail |
| `rerequest_in_tail_restarts_lead` | rerequest_during_tail |
| `de_rises_with_req_combinational` | lead_timing, tail_timing, never_low_mid_character, withdraw_before_character, config_latched_per_frame, reset_mid_frame, power_up_without_reset |
| `de_not_reset` | reset_mid_frame |
| `de_high_after_reset` | never_low_mid_character, rerequest_during_tail, reset_mid_frame |

One mutant is **equivalent** and therefore not in the list: `tail_run_not_reset` (the `tail_run` flop is not reset). `tail_run` is cleared when a request
starts and `lead_done` is gated with `de_r`, so a stale `tail_run` while DE is off cannot be seen by any test. The flop is reset anyway (all-zero hygiene).

## Synthesis (generic Yosys `abc -lut 4`, `make synth`)

`auto_de` **54 LUT4 / 20 FF**. Native Supra numbers: [synth_native.md](synth_native.md).
