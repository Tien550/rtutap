# Phase 7b — hardware mode switches, TX idle rule, and a firmware that behaves like a converter

Requested 2026-10-26. **Approved by the owner 2026-10-26 (D1-D6 as proposed, D4 with the fallback rule, D7 changed), flash approved for the session.**
**Changes after approval (owner):** (1) the board LEDs are on PIN_25..28 and button SW2 on PIN_29, so the RS-485 pins moved to **RX = PIN_16 (pull-up), TX = PIN_17, DE = PIN_18** (no on-board loads); mode switches stay PIN_21 / PIN_22; every `PIN_25/26/27` below means 16/17/18 now. (2) LEDs are not skipped: one LED per effective mode, one blinks per received frame; polarity/order from a 3 s per-pin test (key `L`). (3) SW2 input only; in LOOPBACK a debounced press runs the self-test. (4) KiCad notes: external pull-ups + RC filter on PIN_21/22. (5) STATUS also carries `[26]` = SW2 pressed (my addition for (3)). Order: step 1 DAP-Link check (done: docs/phase7b_dlcheck.md), step 2 LED test, step 3 FPGA, step 4 firmware.
Original text of the plan (touches bus safety, the register map and SPEC):  Flash for this session is approved by the owner once the plan is approved.
Order stays: 7a (done) → **7b (this)** → Phase 6 (host package, software control through `CTRL.mode`) → full Phase 7 (USB CDC).

## 1. Change 1 — FPGA

### 1.1 Pins and decode

`PIN_21 = MODE0`, `PIN_22 = MODE1`, inputs with internal weak pull-up (`.asf`, like PIN_25), switch/jumper to GND. Read as `sw = {PIN_22, PIN_21}` (open = 1):

| sw | mode | note |
|---|---|---|
| `11` | SNIFF | nothing connected = default = safest |
| `01` (PIN_22 low) | ADAPTER | |
| `10` (PIN_21 low) | LOOPBACK | |
| `00` | software control | `CTRL.mode` decides (Phase 6). For any other `sw`, `CTRL.mode` is ignored (read-back unchanged) |

### 1.2 New module `rtl/mode_ctrl.v` (not under `core_rst`: it keeps running with `run = 0`; reset only by `rst`)

- 2-FF synchronizer per pin; **debounce**: the synchronized value must be stable for 20 ms (own counter, `CLK_HZ / 50` clocks, ~21 FF) before it becomes `sw_db`. Until the first stable value after reset the applied mode is SNIFF.
- `desired = (sw_db == 00) ? CTRL.mode : decode(sw_db)` (mode `11` of `CTRL` = SNIFF), forced to SNIFF while `run = 0` (as today).
- **`mode_applied`** (2 flops) is the only mode the rest of the core sees (tx_path gate, LOOPBACK mux, TX hold). Update rule:
  - desired == applied: nothing.
  - applied != ADAPTER → any: switch at once (nothing to quiesce).
  - applied == ADAPTER → other: **quiesce**: pulse `abort` into `tx_path` (OR with `TX_CTRL.abort`), keep ADAPTER applied until `tx_path` is idle (it stops exactly at a character boundary, sends the tail, DE falls: docs/tx_path.md §6), then switch. Hard timeout 50 ms → switch anyway (then `tx_path`'s existing "mode leaves ADAPTER" immediate abort is the backstop).
  - Entering ADAPTER only through a debounced value; **leaving ADAPTER starts on the first synchronized change of the pins, without the 20 ms debounce** (proposal D1; the owner's text debounces first — flag below).
- Outputs also to STATUS (§1.5).

### 1.3 Hardware-enforced idle (independent of CTRL and firmware)

- `rs485_de = de_core & (mode_applied == ADAPTER)` — as today, the gate input is now `mode_applied` (already `run`-gated).
- **New:** `rs485_txd = tx_txd | (mode_applied != ADAPTER)` (one OR; 1 LUT). The internal path stays: `rx_in = (mode_applied == LOOPBACK) ? tx_txd : rs485_rxd` uses the raw `tx_txd`, so LOOPBACK still works and PIN_26 stays high (the LED/analyzer sees no activity in SNIFF or LOOPBACK).
- Cost of "quiesce at the character boundary": DE can stay on for at most one character + tail (~1.2 ms at 9600) after a switch; the owner asked for exactly this (cleaner bus). The pin is never driven in a non-ADAPTER *applied* mode.

### 1.4 Proofs (`make prove-de`, extended; mutants of the gate go through it)

- **P1 (all states, SAT, `sat -seq 1`, every flop free):** `mode_applied != ADAPTER ⇒ rs485_de = 0 ∧ rs485_txd = 1`, for every `CTRL` register value (run, mode) and every pin value. Non-vacuity: ADAPTER can drive both.
- **P2 (combinational, on `mode_ctrl`):** `mode_applied_next == ADAPTER ⇒ mode_applied == ADAPTER ∨ desired == ADAPTER`, and `desired == ADAPTER ⇒ (sw_db == 01 ∨ (sw_db == 00 ∧ CTRL.mode == 01 ∧ run))`.
- Not provable by SAT (time-based): debounce length, sync, quiesce timing → cocotb tests + mutants. So the proof is "pins vs applied mode" (all states) plus "applied mode follows pins/CTRL" (P2 + simulation); I will state this exactly in the docs rather than claim "for every raw switch value" as one combinational statement.

### 1.5 Registers (docs/registers.md, normative → approval)

`STATUS` currently has `[31:21] = 0`. New read-only bits: `[22:21]` = `sw_db` (debounced `{PIN_22, PIN_21}`), `[24:23]` = `mode_applied` (the effective mode), `[25]` = `mode_pending` (desired != applied or debounce running). Everything else unchanged; `CTRL` unchanged. Firmware waits ≥ 30 ms after reset before trusting the mode.

### 1.6 Tests, mutants, gates

- New `tb/mode_ctrl/` (cocotb): decode table, debounce (glitches < 20 ms ignored, ≥ 20 ms accepted, leaving ADAPTER not debounced), quiesce (abort at a character boundary, TX_DONE `aborted`, DE falls after the tail, 50 ms timeout), power-up SNIFF, `CTRL.mode` ignored unless `sw = 00`, reset. Mutants (~20): wrong table row, swapped pins, no sync, debounce off-by-one/too short/not reset by a glitch, leaving debounced, quiesce skipped/never ends, no timeout, `desired` ignores `run`, applied updates early, STATUS bits misplaced.
- `tb/rtutap_core` (new ports `mode_sw[1:0]`; existing tests keep `sw = 00` = software control so they stay valid) + new tests: TXD high in SNIFF/LOOPBACK for every register value, switch beats `CTRL.mode`, ADAPTER by switch, switch during a frame. Mutants for the TX hold and the applied-mode wiring. `tb/regs`: STATUS bits + mutants. `tb/platform`: PIN_21/22 wiring + mutants.
- Gates: `make test`; `make mutate-mode_ctrl`, `-regs`, `-rtutap_core`, `-platform` (changed modules only; the full `test-full` stays for the first push); `make prove-de`; native synthesis, 3 seeds: LUT4 ≤ 1478, min Fmax ≥ 105 MHz.
- **LUT budget risk:** now 1400 (headroom 78). Estimate for 7b: sync 4 FF, debounce counter ~21 FF / ~25 LUT, decode + quiesce FSM ~15 LUT, TX hold 1, STATUS 3 FF + mux ~3 → 45–55 LUT. If the gate is exceeded: share `tick_us` for the debounce, then (owner's rule) report before trimming anything else.

## 2. Change 2 — firmware (`platform/ag32/rtutap_sniff` → keeps the name; `src/`)

Common: boot reads STATUS (waits 30 ms), starts the core with the **effective mode**, **never runs the self-test by itself**. A change of the effective mode at run time (switch) re-initialises: `run = 0`, reconfigure, `run = 1`, UART0 re-set. In mode `sw = 00` the firmware uses SNIFF until Phase 6 (D2). Ctrl-flow stays polling. LEDs: see §2.5.

UART0 settings follow the mode (D4): **SNIFF / LOOPBACK: 115200 8N1 text**; **ADAPTER: the bus config (default 9600 8E1), raw bytes.** After a switch the PC has to reopen COM17 with the other settings.

### 2.1 SNIFF — text monitor
One line per frame `[t] len=N CRC=OK|BAD  <bytes>` (as now, without the TX-only fields), `rsp=+x.xxx ms` appended to the second frame of a request/response pair (same address, function equal or `|0x80`, within 1 s: response SOF − request EOF), warning lines for `line_low_long` (assert/clear), gap violation (`ERR=gap` stays in the frame line plus a `WARN`), `ev_overflow`/OVERFLOW, break. **Bytes received on COM17 are ignored except `?`.**

### 2.2 ADAPTER — transparent converter
- PC → bus: UART0 RX bytes collected into a frame; the frame ends after **UART0 silence ≥ t3.5** (of the bus config; 4.01 ms at 9600 8E1) → bytes to `TX_FIFO`, `TX_CTRL = send` **without** `append_crc` (QModMaster adds the CRC). Max frame 256 bytes (TX FIFO); longer → the excess is dropped and counted (status LED/`?` not available in ADAPTER).
- Bus → PC: BYTE events without `own_tx` are written raw to UART0 TX (ring buffer; 9600 on both sides); SOF/EOF/TX_DONE/OVERFLOW are consumed silently. Bytes with a parity/framing error are forwarded too (the PC's CRC check rejects the frame). **No text output at all** in ADAPTER.
- `echo_check` **default OFF** (`CTRL.echo_off = 1`; the module ties DE and /RE to one EN pin). Build flag `-DRT_ECHO_CHECK=1` for runs with a PIN_26 → PIN_25 jumper (D3: no runtime command, a command would corrupt the transparent stream).

### 2.3 LOOPBACK
Idle; `T` on COM17 runs the self-test (10 cycles request/response, one bad-CRC cycle), prints its lines and a final `SELFTEST PASS|FAIL` line decided **in the firmware** (frames, CRC flags, gap 20 ± 1.5 ms, TX_DONE flags); the PIN_26 stays high. `B` = baud sweep as now (D5).

### 2.4 `?`
In every mode except ADAPTER: switch value, effective mode, pending flag, line config, STATUS bits, DROP_COUNT, counters.

### 2.5 LEDs
Board LEDs LED2–LED5 (mode indicator + blink per frame): their LQFP-48 pins are **not** in docs/ag32/BOARD.md (the LED1–4 = PIN_34…31 there belong to the SDK's 100-pin reference board and collide with UART0/USB/SWD pins on this chip). **Skipped; open question B4a added to OPEN_QUESTIONS** (needs the schematic or a continuity check). The two LEDs on PIN_26/PIN_27 are TX/DE indicators and will now be steady in SNIFF/LOOPBACK.

### 2.6 Firmware structure and tests (PC-hosted, gcc + ASan)
New pure-C modules, tested like `rtutap_fmt`: `rtutap_adapter.c` (frame collector with silence timer, event → raw-byte forwarder; fake clock and event streams), `rtutap_pair.c` (request/response pairing) or inside `rtutap_fmt`, plus the existing golden tests extended. Hardware glue stays in `main.c`.

## 3. Risks to check early (step 1 below)

1. **DAP-Link COM bridge:** does it pass parity (8E1) and keep a PC write of a whole frame contiguous on UART0 (no extra gaps ≥ 4 ms)? The ADAPTER framing by silence depends on it. [U] → a firmware-only probe (count UART0 parity errors and inter-byte gaps for PC-written frames) before writing ADAPTER.
2. Module without echo: our own frame produces no SOF/BYTE events, only TX_DONE; the bus-idle holdoff then comes from received frames only (fine for master use).
3. MAX3485 module EN floats at power-up/FPGA configuration → possible bus glitch; 10 kΩ EN→GND (hardware note below). The bench check cannot be replaced by anything in the firmware.

## 4. Steps and what I report

1. DAP-Link probe check (firmware only, small flash) → result in docs. 2. `mode_ctrl` + core + regs + proofs + tests + mutants (report: tests, mutants, prove-de). 3. Wrapper + pins + 3-seed synthesis (report LUT/Fmax; stop if a gate fails). 4. Firmware + PC unit tests. 5. Board check of all three modes on COM17 (SNIFF text with the PIN_25 jumper/line_low_long; LOOPBACK `T`; ADAPTER with a PC script that plays QModMaster on COM17 and the PIN_26 → PIN_25 jumper; with the real module + QModMaster only if wired). 6. Docs, local commits, short report.

## 5. Hardware notes (recorded in docs/ag32/BOARD.md and docs/hw_test.md §6; pin numbers updated to the final map)

- **RS-485 module:** MAX3485 with pins EN, VCC, RXD, TXD, GND / A, B, GND. Wiring: +3.3 V -> VCC, GND -> GND, **PIN_17 -> module DI**, **PIN_16 <- module RO**, **PIN_18 -> EN**. Powered from **3.3 V only** (AG32 IO abs max 3.6 V). Check what the module's RXD/TXD labels mean before wiring; remove its 120 ohm if the node is mid-bus; if EN rises at power-up, add 10 k EN -> GND. External pull-ups + a small RC filter on PIN_21/22.
- **Bench procedure per mode** (logic analyzer D0 = PIN_17 decoded 9600 8E1, D1 = PIN_18, D2 = PIN_16): SNIFF/LOOPBACK: D1 always low, D0 always high. ADAPTER with QModMaster (slave 1, read holding register addr 0, count 1): D0 decodes `01 03 00 00 00 01 84 0A`, D1 rises before the first start bit, falls right after the last stop bit, never drops mid-frame; frames separated by >= t3.5. Power-up and flash: trigger on D1 rising edge, must never fire.

## 6. Decisions I need from you (everything else follows your text)

- **D1** Leaving ADAPTER starts on the first synchronized pin change (no 20 ms debounce), quiesce at the character boundary; entering ADAPTER after the 20 ms debounce. (Your text: debounce, then quiesce. Mine keeps DE from staying up 20 ms after you flip to SNIFF.)
- **D2** `sw = 00` (software control) behaves as SNIFF until the Phase 6 PC protocol exists.
- **D3** `echo_check` is a build flag only (no runtime command in the transparent stream).
- **D4** UART0 text modes at 115200 8N1; ADAPTER at the bus config; the PC reopens COM17 after a switch.
- **D5** Keep the baud sweep (`B`) in LOOPBACK mode only.
- **D6** STATUS bits `[22:21]` switch, `[24:23]` applied mode, `[25]` pending.
- **D7** LEDs skipped, open question B4a.

## Results (2026-10-26)

### Step 1 — DAP-Link COM check: [phase7b_dlcheck.md](phase7b_dlcheck.md)
Parity reaches UART0, no gaps in PC writes up to 256 bytes: ADAPTER uses UART0 at the bus config (9600 8E1), the 115200 fallback is not needed.

### Step 2 — LEDs
The LED register (platform window `0x60000040`, write only) and the key `L` of the LOOPBACK mode (3 s steps, pin levels printed) are in the firmware; **polarity and order are still to be reported by the owner** (BOARD.md). `LED_ACTIVE_HIGH` and the `LED_BIT_*` map in `main.c` are placeholders until then.

### Step 3 — FPGA
- **Design:** `rtl/mode_ctrl.v` ([mode_ctrl.md](mode_ctrl.md)), TX hold and `mode_applied` in `rtutap_core`, STATUS `[26:21]`, platform window (LED register) in the wrapper, new pins in the `.ve` (RX 16 / TX 17 / DE 18, MODE 21 / 22, LEDs 25..28, SW2 29, pull-ups in the `.asf`).
- **Proofs (`make prove-de`, all PROVEN):** P1 per applied mode / run: `rs485_de = 0` and `rs485_txd = 1` for every internal state (non-vacuity: DE can be 1 and TXD can be 0 with ADAPTER applied and `run = 1`); P2: the applied mode becomes ADAPTER only through the debounced desired mode.
- **Tests / mutants:** `make test` green (mode_ctrl 10 cocotb tests + Icarus smoke + P2, regs, core 15 tests x cells, platform 8 tests). Mutation: mode_ctrl **45/45**, regs **74/74**, rtutap_core **52/52**, platform **34/34** (table below). Changed STATUS fields, TX hold, switch decode, debounce, quiesce, wrapper wiring are all covered; survivors found on the way were fixed in the tests (never in the mutants): `applied_not_reset` (reset test now starts with ADAPTER applied), `debounce_parameter_dropped` (new test measures the acceptance window), `core_re_not_gated` (new test reads the platform window alias of EVENT_HI), `status_pending_not_connected` (core test checks `pending` during a debounce).
- **Native synthesis (AGRV2KL48, `run_synth.ps1 -Seeds 666,1,2`) — the gates were NOT met at first and the design was changed twice** (the first two attempts are kept here because the sign-off rule asks for honesty about them):

| Version | LUT4 (Supra) | Fmax post-route seed 666 / 1 / 2 | Gate (<= 1478 LUT4, all seeds, min >= 105 MHz) |
|---|---|---|---|
| Phase 7a design (reference) | 1400 | 118.9 / 117.0 / 116.6 | met |
| mode_ctrl with a 21-bit debounce counter + comparator | **1482** | 105.8 / **77.3** / **routing failed** (19 overflows) | not met |
| LFSR prescaler + 7-bit stable counter | 1478 | 102.5 / 103.7 / 114.2 | LUT at the limit, min 102.5 < 105: not met |
| + `abort_req` registered (the worst path was `u_mc.s2 -> u_txp.state`) | **1449** (68.6 %) | **107.3 / 111.1 / 115.7** | **met** |

  3 of 4 M9K, 988 registers. The step from 1478 to 1449 LUT4 is not explained by the one flop alone (P&R packing); the next change can move it again, the sign-off applies to the bitstream that is flashed.

Mutants of the platform wrapper (`make mutate-platform`):

**34/34 caught (wall 472 s, 6 workers)**

| Mutant | Caught by |
|---|---|
| `we_in_access_phase` | loopback_request_response, platform_window_reads_do_not_reach_core |
| `re_in_access_phase` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `we_ignores_pwrite` | ahb_register_access |
| `addr_shifted` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `addr_byte_bits` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `wdata_zero` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `pready_stuck_high` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `prdata_zero` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `irq_swapped` | sniff_rx_pin_irq_and_line_low |
| `irq_on_upper_lines` | sniff_rx_pin_irq_and_line_low |
| `irq_not_connected` | sniff_rx_pin_irq_and_line_low |
| `slave_hready_low` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, debounce_parameters_reach_mode_ctrl, platform_window_reads_do_not_reach_core |
| `bridge_reset_polarity` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `core_reset_never_asserted` | ahb_register_access, led_register_platform_window |
| `core_reset_inverted` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, debounce_parameters_reach_mode_ctrl, platform_window_reads_do_not_reach_core |
| `clk_hz_wrong` | ahb_register_access |
| `mode_pins_swapped` | mode_switch_pins_and_button, debounce_parameters_reach_mode_ctrl |
| `mode_pins_not_connected` | mode_switch_pins_and_button, debounce_parameters_reach_mode_ctrl |
| `mode_pins_stuck_sniff` | loopback_request_response, mode_switch_pins_and_button, debounce_parameters_reach_mode_ctrl, platform_window_reads_do_not_reach_core |
| `button_not_connected` | mode_switch_pins_and_button |
| `debounce_parameter_dropped` | debounce_parameters_reach_mode_ctrl |
| `rxd_tied_high` | sniff_rx_pin_irq_and_line_low |
| `pslverr_stuck` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `core_we_not_gated` | led_register_platform_window |
| `core_re_not_gated` | platform_window_reads_do_not_reach_core |
| `led_window_any_address` | led_register_platform_window |
| `led_window_low_half` | led_register_platform_window |
| `led_not_reset` | led_register_platform_window |
| `led_reset_high` | led_register_platform_window |
| `led_bits_shifted` | led_register_platform_window |
| `led_order_swapped` | led_register_platform_window |
| `led_one_pin_stuck` | led_register_platform_window |
| `de_through_logic` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, platform_window_reads_do_not_reach_core |
| `txd_inverted` | ahb_register_access, loopback_request_response, sniff_rx_pin_irq_and_line_low, led_register_platform_window, mode_switch_pins_and_button, debounce_parameters_reach_mode_ctrl, platform_window_reads_do_not_reach_core |

### Step 4 — firmware (`platform/ag32/rtutap_sniff/src`)
- `main.c` mode manager (follows STATUS[24:23] with a 50 ms hysteresis, re-initialises the core and UART0 on a change), non-blocking console ring (text lines in SNIFF/LOOPBACK, raw bytes in ADAPTER; `con_line()` prints nothing in ADAPTER), LEDs, SW2 (30 ms debounce; a press in LOOPBACK = `T`), service keys (`B` baud sweep, `L` LED test, `D` DAP-Link check) in LOOPBACK only, `?` status in SNIFF/LOOPBACK.
- `rtutap_fmt.c`: frame lines `[t] len=N CRC=OK|BAD  <bytes>`, `rsp=` for request/response pairs, WARN lines (gap violation, OVERFLOW, line_low_long, ev_overflow); `rtutap_adapter.c`: the transparent converter (frame end = UART0 silence >= t3.5 = 4010 us at 9600 8E1, one frame queued while the transmitter is busy, bytes without `own_tx` forwarded raw); `rtutap_selftest.c`: the judge of the LOOPBACK self-test (`SELFTEST PASS|FAIL ...`, 10 cycles, response time 19.5 .. 21.5 ms).
- **PC tests (gcc, ASan/UBSan, `make test`):** `test_fmt.py` (golden lines, pairing rules), `test_adapter_selftest.py` (framing by silence, busy transmitter, long frames, wrap of the 32-bit time, forwarding rules, 9 self-test failure cases).
- **echo_check:** build flag `RT_ECHO_CHECK` (default 0); `RT_FORWARD_OWN` (default 0) forwards our own echo for a PIN_17 -> PIN_16 jumper test.

### Board checks (docs/hw_test.md §6)
- **SNIFF (switches open = 11):** done on the board: banner, `== mode SNIFF`, `?` shows switch 3 / applied mode 0 / STATUS 0x00700008 (run, bus_idle, switch 11), junk bytes from the PC change nothing (`scripts/mode_check.ps1 -Mode SNIFF`).
- **LOOPBACK and ADAPTER need a jumper on the switch pins** (LOOPBACK: PIN_21 to GND, ADAPTER: PIN_22 to GND) and for ADAPTER a bus partner: **not done yet** (see the report). The logic-analyzer checks of §6 are the owner's.

## Bench findings of 2026-10-26 and their fixes

Evidence: `docs/bench/*.csv` (owner), `scripts/bench_analyze.py` (decodes TX 9600 8E1, lists DE pulses, lead, tail, spacing); numbers in docs/hw_test.md §6.1.

### 1. LEDs (step 2 closed)
Active-low (pin low = LED on), confirmed by the 10-step LEDTEST; map in BOARD.md (B4a closed). `LED_ACTIVE_HIGH` is 0 in `main.c`; mode LEDs PIN_25 / 26 / 27 (SNIFF / ADAPTER / LOOPBACK), frame LED PIN_28.

### 2. Reset / boot DE hazard (hardware)
All pins are pulled high internally in reset and until the FPGA is configured: without a pull-down DE was high about 1.64 s around a reset (this also explains the 631 ms pulse seen earlier). With 5 k PIN_18 -> GND: DE low, TX high, RX high through the reset window. **A 1 k ... 5 k DE pull-down is mandatory** (10 k gives 0.83 V with a 30 k pull-up, above the MAX3485 VIL 0.8 V); written into BOARD.md, hw_test.md, SPEC.md, tx_path.md, OPEN_QUESTIONS B7. DE safety = `make prove-de` (configured) + the pull-down (reset / boot). PIN_21 / PIN_22 read 11 = SNIFF in reset (good; never pull them down).

### 3. ADAPTER bug: root cause (firmware, not RTL)
Findings in all three captures (64 frames): (a) 7 DE pulses per scan, one character each; (b) `0A` missing in 64 of 64; (c) character start-to-start 1361-1367 us instead of 1146; (d) DE lead 105-110 us and tail 104.3 us.

- **(a), (c) and (b), one cause: a time-ordering bug in the firmware loop.** `main.c` read `now = UTIL_GetUSec()` at the top of the loop iteration, then `drain()` and `service_uart_rx()` stamped the bytes it read from UART0 with a LATER clock reading (`last_us`), then `rt_ad_poll(&ad, now)` computed `(uint32_t)(now - last_us)`: whenever a byte arrived in that iteration the difference is negative, i.e. about 4.29e9 as unsigned, which is >= t3.5 (4010 us): **the frame was declared finished at once, after every single byte.** Each byte was therefore handed to the transmitter as a 1-byte frame (own DE pulse: lead + 1146 us character + tail; period = 1146 + 2 x 104.3 + a few us = 1361-1367 us, matches (a) and (c)). The transmitter (1360 us per byte) is slower than the PC (1146 us per byte), so a byte waits in the one-frame queue; the 8th byte arrived while the 7th still waited, the queue was full and the 8th was **dropped** (`frames_dropped`), which is (b) and why it is exactly the last one, 64 of 64.
- **Evidence:** a host model of `main.c` at real timing (`replay` in `platform/ag32/rtutap_sniff/test/test_adapter_selftest.py`, `realtime_frame()`: bytes 1146 us apart, loop of about 23 us, `now` taken before the bytes are stamped, transmitter busy for 209 + n x 1146 us) reproduces the bench exactly on the old code: hand-overs `01 03 00 00 00 01 84`, spacing 1360 +- 5 us, `dropped_frames=1`. The same test failed even for 2-byte frames. It passed the earlier unit tests because those called the adapter with consistent timestamps.
- **RTL is fine, proved with the firmware's exact register sequence:** `adapter_firmware_frame_is_one_transaction` (tb/rtutap_core: flush, N bytes, send without CRC append, echo off, no echo on the pins, DE_TIMING 1/1 and 16/16): one DE pulse, N bytes, start-to-start = one character + one tick16 (docs/tx_path.md), lead / tail as programmed, one TX_DONE. And through the AHB window at the pins (`adapter_frame_through_the_window`, tb/platform): ADAPTER by the switch pins, 8 bytes, one DE pulse, TXD pitch 11.0625 bit.
- **Fix:** `rt_ad_poll()` treats a stamp newer than `now` as zero elapsed time (signed difference); `main.c` takes the time after the bytes are stamped. Regression: `adapter_realtime()` (2, 8, 25, 100, 256 bytes x 6 loop jitters: exactly ONE hand-over with all bytes, none dropped, handed over >= t3.5 after the last byte); it fails on the old code and passes now.

### 4. DE lead / tail: units
`DE_TIMING` = `[7:0]` lead, `[15:8]` tail in **tick16 = 1/16 bit** (docs/registers.md). The firmware wrote `0x1010` = 16 ticks = one whole bit = 104.2 us at 9600 baud (measured 105-110 and 104.3 us) - the comment said "1 bit" but a bit is the wrong size for a driver enable (the reset default is lead 1, tail 0). Now `DE_LEAD_TICKS = DE_TAIL_TICKS = 1` (6.5 us at 9600 baud, 0.54 us at 115200); `DE_TIMING` is a register-level fact, not an RTL bug (RTL tests sweep 1/1 and 16/16). The MAX3485 enable / disable times are still B8 (owner): raise the constants if the first bit is distorted.

### 5. Gates after the fix
No RTL changed. Re-run after the fix: `make test` **92 passed + host 1 passed**, `make lint` OK (26 files + platform_top), `make prove-de` all PROVEN incl. non-vacuity, no new mutation run needed for the RTL modules (rtl/ untouched); the firmware logic has its PC tests (`adapter`, `adapter_realtime`, `selftest`, `fmt`) in `make test`. The firmware was re-flashed through the skill (guard OK).

## Bench results after the fix (owner, 2026-10-26)

- **ADAPTER re-test: PASS** (`docs/bench/2026-10-26_adapter_fixed.csv`, 12 frames, confirmed with `scripts/bench_analyze.py --tx 0 --de 1`): 8 of 8 bytes, one DE pulse of 9.23 ms per frame, lead 8.7-11.2 us, tail 6.6-6.7 us, start-to-start 1152 us, RX idle high. **Fast-out: PASS** (visual). **LOOPBACK: PASS** (self-test verdict above). Recorded in docs/hw_test.md §6.2.
- **Frame interval of 1.99 s.** The DE rises are at 4.198, 5.196, 6.187, 7.185, 8.200, 9.212, 10.214, 12.214, 13.202, 14.215, 15.212, 16.202 s: intervals 0.998, 0.991, 0.998, 1.014, 1.013, 1.001, **2.000**, 0.988, 1.012, 0.997, 0.990 s. The ADAPTER can lose a PC frame in exactly one way in the code: the one-frame queue is full (`frames_dropped`; a frame ends while the previous one is still waiting for the transmitter). With a 9.23 ms frame and a 1 s scan that cannot happen unless the transmitter did not become idle again, and the firmware counted nothing, so the capture alone cannot tell a dropped frame from a QModMaster scan that was skipped (the gap is exactly two periods and the other intervals jitter by +-14 ms like a Qt timer). **Added so that it can be decided:** counters `rt_diag` in the firmware (PC bytes / frames closed by silence, frames handed to the transmitter, frames and bytes dropped, TX_DONE and TX_DONE with a flag, UART0 parity / framing / break / overrun errors, STATUS tx_overflow / wr_rejected / mode_rejected / ev_overflow seen in ADAPTER), kept over mode changes, printed by `?` in SNIFF / LOOPBACK, read from the running board through the debugger by `scripts/read_diag.ps1` (no switch needed), and the ADAPTER LED goes dark for 300 ms on a dropped frame or byte. `scripts/adapter_soak.ps1` plays QModMaster (no slave needed). Procedure: hw_test.md §6.3. **Status: open until the soak / 60 s capture is compared.**
- Firmware flashed with the counters (32 444 bytes); LOOPBACK re-run on that build: PASS; `read_diag.ps1` reads the counters of a running board (all 0 in LOOPBACK, `loops` 370 304 after 2 s).

## Soak, queue limit and MAX3485 timing (2026-10-26)

- **Soak (300 frames, 250 ms):** sent 300 = PC frames seen 300 = on the bus 300 = TX_DONE 300, 0 dropped, 0 UART errors, 0 STATUS flags: the firmware loses nothing at Modbus-like rates; the 1.99 s gap of `2026-10-26_adapter_fixed.csv` is therefore most likely the QModMaster scan timer (optional owner check: 60 s capture vs the Packets counter). Table and the stress sweep in docs/hw_test.md §6.3.
- **Queue limit:** 17 ms request period (200 frames per step, 0 dropped, none merged); below that frames merge (silence < t3.5, correct) and from 15 ms a few are dropped by host jitter. Explanation (9.17 ms on UART0 + 4.01 ms t3.5 = 13.2 ms; transmitter 9.3 ms; one waiting frame): hw_test.md §6.3. Not a problem for real masters.
- **B8:** MAX3485 enable 90 ns max, disable 80 ns max (datasheet, typ 45 / 40); lead 1 tick16 is enough up to 230400 baud with the 150 ns margin; the firmware now derives the lead from the baud rate (`rt_de_lead_ticks`, 150 ns rule; 1 at 9600). Bench verification waits for the modules (OPEN_QUESTIONS B8).
- **Process note:** the Phase 6 host tool is being built by a second agent in the worktree `..\rtutap-host` on branch `phase6-host` (touches only `host/` and `docs/host_*.md`, no hardware); main does not edit `host/` meanwhile; review and merge later on the owner's request.

