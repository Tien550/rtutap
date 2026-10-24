# UART blocks (baud_gen, uart_rx, uart_tx)

Source: `rtl/baud_gen.v`, `rtl/uart_rx.v`, `rtl/uart_tx.v`. Tests: `tb/baud_gen/`, `tb/uart_rx/`, `tb/uart_tx/` (tx + TX→RX loopback).

## Configuration

- **Baud:** `baud_inc = round(16 · baud · 2^32 / CLK_HZ)` (formula in `tb/common/baud.py`; firmware / host compute it,
  BAUD_CFG holds it; a read-only CLK_HZ register is planned for Phase 5). `baud_inc = 0` stops the ticks.
- **Line config:** `line_cfg[2:0]`, bit-compatible with the future LINE_CFG register. `[1:0]` parity: 0 none, 1 even,
  2 odd (3 = none); `[2]` 1 = two stop bits. 8 data bits, fixed. Latched per character.

## uart_rx behaviour

- 3-sample majority (ticks 7, 8, 9 after the start edge) per bit; `valid` at the centre of the last stop bit; re-arms
  immediately (0.5 bit of margin to the next start edge).
- `start_edge` (≈3 clocks after the falling edge, for timestamps) fires **only while idle**, never inside a character.
  It is unqualified: a glitch < ½ bit also fires it and yields no `valid`. A real start edge within ~9/16 bit after
  such a glitch is missed.
- Start detection is edge-triggered, so after reset, a framing error or a break nothing more happens until the line
  has been high again. Break: one `valid` with `brk=1, framing_err=1, data=0, parity_err=0`.
- After a framing error the next character is only found after the line returned high (a low stop bit directly
  followed by a start bit loses that start).
- The input synchronizer is not reset (see the comment in `uart_rx.v`).

## uart_tx behaviour

- Handshake `in_valid` / `in_ready`: one holding register, `in_ready` high while it is empty. The holding register empties
  when its character starts, so the whole character time is available to supply the next one and characters then
  follow with **zero idle bits**. `line_cfg` and the data are latched at accept.
- Start bits begin on a `tick16`; every bit is exactly 16 ticks (edges within ±2 clocks of the ideal grid).
- `busy`: high from accept to the end of the last stop bit; it rises **at least one clock before `txd` falls**
  (auto_de, Phase 4, relies on this). `char_done`: one-clock pulse at the end of the last stop bit.
- All registers reset to 0 and 0 is the idle state (`txd` is stored inverted), so a design that powers up with every
  register 0 and no reset pulse has an idle line. Same for uart_rx: tested with all registers deposited as 0.
- `baud_inc = 0` stops the ticks: an accepted character waits (busy high) and is sent once ticks start.

## Measured (simulation, `make test-full`)

- baud_gen: tick-rate error ≤ 0.02 % (limited by the measurement window; the increment itself < 1e-5), spacing is
  always floor/ceil of 2^32/`baud_inc`.
- uart_rx remote baud offset, back-to-back characters, all 6 parity/stop combos, 12/48/100 MHz, 9600/38400/115200:
  first failing offset **−4.0 … −4.5 % (remote faster)** and **+4.5 … +5.5 % (remote slower)**. Requirement: ±2.5 %.
  Reports are written to `$RTUTAP_CACHE/reports/uart_rx_offset_*.txt` by the sweep test.
- Synthesis estimate (generic Yosys LUT4): baud_gen 83 LUT4 / 33 FF, uart_rx 51 LUT4 / 41 FF, uart_tx 54 LUT4 / 34 FF.

## Mutation checks

**None yet for baud_gen, uart_rx or uart_tx**: the mutation check (`make mutate`, see docs/crc16.md for the pattern) was
introduced with crc16_modbus in Phase 2. There is no mutant table for the Phase 1 modules to record here until those
checks are written.

## Real synthesis (native AG32 flow: Yosys 0.61 + Supra, build only, 2026-10-24)

`platform/ag32/trial/ag32_uart_synth/run_synth.ps1` builds five variants of a throwaway IP (probe bridge + a register file
that keeps all outputs observable) through the `ag32-build-flash` skill without `-Flash`. A module's cost is the
difference to its baseline; the read-back mux / sticky flags of its outputs are included (rx about 12-15 LUT4 and 14 FF,
tx about 3-4 LUT4 and 1 FF, baud_gen about 1 LUT4 and 1-3 FF), so the "module only" column is an estimate.

| Variant | LUT4 | FF | Fmax (100 MHz constraint) |
|---|---|---|---|
| 0 bridge + registers (baseline) | 69 | 132 | 164.6 MHz |
| 1 + baud_gen | 104 | 168 | 171.0 MHz |
| 3 + baud_gen + uart_rx | 168 | 222 | 130.5 MHz |
| 5 + baud_gen + uart_tx | 154 | 203 | 163.5 MHz |
| 7 all three | 227 | 257 | 126.2 MHz |

| Module | generic Yosys (`make synth`) | native, differential | native, module only (est.) | native / generic |
|---|---|---|---|---|
| baud_gen | 83 LUT4 / 33 FF | 35 / 36 | about 34 / 35 | 0.41 (LUT4), 1.06 (FF) |
| uart_rx | 51 / 41 | 64 / 54 | about 50 / 40 | about 1.0 |
| uart_tx | 54 / 34 | 50 / 35 | about 46 / 34 | about 0.85 |
| all three | 188 / 108 | 158 / 125 | about 135 / 108 | 0.84 incl. interface, 0.72 net |

- The native flow maps the 32-bit adder of baud_gen onto the carry chain (1 LUT4 per bit); the generic `abc -lut 4`
  estimate does not, so it over-counts arithmetic (counters, the 40-bit timestamp) by 2x or more and is about equal for
  control logic (FSMs, mux). Overall the generic number is conservative.
- Supra's packing report for the 7-variant design: 232/2112 LUTs, 257/2112 registers, 345/2112 logic cells, 0/4 block
  RAMs, 1/1 PLL, 5/128 pins (device AGRV2KL100). These are the first device totals (previously **[U]**).
