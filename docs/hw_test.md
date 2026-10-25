# Hardware test checklist (RTUtap on the real carrier board)

Created in Phase 4 with the bus-safety checks; extended by the later phases (loopback self-test, sniffing a known-good bridge). Nothing here has been run yet:
**everything below is unverified until the board exists.** Needed: oscilloscope or logic analyzer (≥ 4 channels, ≥ 20 MS/s), a second RS-485 node (USB-RS485 adapter),
the DAP-Link probe (flashing rules: CLAUDE.md, `ag32-build-flash` skill).

## 1. DE safety (before anything is connected to a real bus)

Measure with the A/B pair **disconnected** from other nodes and a scope on the transceiver's DE pin and on A/B.

- [ ] DE has a pull-down (10 k … 47 k) and DI (`txd`) a pull-up on the PCB (schematic check).
- [ ] DE during **power-on**, during the **CPU boot / FPGA configuration**, during a **reset** (NRST) and while **flashing** the logic and the firmware: stays low every time (record any glitch with amplitude and duration). This is the one thing the RTL cannot guarantee (OPEN_QUESTIONS B7).
- [ ] DE stays low with the FPGA configured and mode = SNIFF while the host sends every TX command (`rtutap send` must be refused / ignored in SNIFF).
- [ ] DE in LOOPBACK mode stays low.
- [ ] Mode switch ADAPTER -> SNIFF during a long frame (lead 255 / a 200-byte frame): DE falls at once.

## 2. DE timing (ADAPTER mode, logic analyzer on DI, DE, A/B, RO)

- [ ] DE rises `lead` ticks before the start bit (lead 1 = 1 … 2 ticks = 0.54 … 1.1 µs at 115200 baud): compare with the transceiver's driver-enable time (MAX3485 datasheet: **[U], to be read by the owner**, OPEN_QUESTIONS B8); raise `lead` if the first bit is distorted.
- [ ] DE falls `tail` ticks after the end of the last stop bit; the last stop bit is complete on A/B. Set `tail` to 1 … 2 if the driver releases the bus too early, and check the bus is back in the idle state before the next frame.
- [ ] Look at the lowest and highest supported baud rate (1200, 115200) and at all six parity / stop combinations used.
- [ ] Echo: with `/RE` low, RO shows every transmitted character (the tap hears itself): `TX_DONE` has no `echo_missing`. Loop delay (DI -> RO) measured: it must be well below 0.3 bit.
- [ ] A board with `/RE` tied to DE needs `echo_check = 0`: with 1 the first character gives `echo_missing` and the frame is aborted after it.

## 3. Collisions and the bus

- [ ] A second node transmits while RTUtap waits for the bus: RTUtap starts only t3.5 after the other frame (check the gap on the analyzer).
- [ ] The second node starts during RTUtap's lead (set lead 255): RTUtap backs off (`backed_off`, DE falls, nothing sent).
- [ ] The second node transmits on top of an RTUtap frame: `collision`, the frame stops after that character, DE falls after the tail.
- [ ] Stuck-low bus (A/B swapped, no bias): `line_low_long` / the host warning (Phase 5), RTUtap does not transmit.

## 5. Phase 7a on-board self-test (rtutap_sniff firmware; nothing connected to PIN_25/26/27)

Status 2026-10-26: the firmware self-test passed on the board (phase7a_plan.md); the logic-analyzer items below and the jumper test are **still open**.

Plan and pass criteria: [phase7a_plan.md](phase7a_plan.md). Results are recorded there (Results section).

**Voltage warning: the AG32VF303CCT6 pins are NOT 5 V tolerant (IO absolute maximum 3.6 V).** Never connect a 5 V signal, a 5 V USB-serial adapter or an RS-485 transceiver output powered from 5 V
to any header pin; only 3.3 V logic (a transceiver on 3.3 V, like the MAX3485, is fine).

Bench check for the owner (the firmware cannot see these; **logic analyzer / scope, GND connected**):

- [ ] Channels: PIN_27 (`rs485_de`) and PIN_26 (`rs485_txd`). Trigger on any edge of PIN_27, capture at >= 10 MS/s over: (a) **power-up** (unplug and re-plug the POWER Type-C), (b) **FPGA configuration** (flash the logic with the skill script, `build_flash.ps1 -Logic -Flash`), (c) **firmware flashing / reset** (`reset_run_uart.ps1`).
  Expected: **PIN_27 low in every case** (record any glitch: amplitude and duration; OPEN_QUESTIONS B7), **PIN_26 idle high** outside the LOOPBACK phase (during LOOPBACK it carries the 9600-baud frames: it is only the internal loop, but the pin toggles too).
- [ ] During the LOOPBACK phase PIN_26 shows `01 03 00 00 00 01 84 0A` at 9600 8E1 (compare with the UART0 log) and PIN_27 stays low.
- [ ] Optional: jumper PIN_25 to GND (a header GND pin) during a SNIFF phase: the log shows `line_low_long ASSERTED` (and one break frame line after removing it, then `line_low_long CLEARED`). With PIN_25 open the weak pull-up keeps the line idle: no frame lines in the SNIFF phases.
- [x] Baud sweep (`scripts/baud_sweep.ps1`), done 2026-10-26: all 200 lines intact at every rate up to 3 Mbaud (the maximum was not found); see phase7a_plan.md (Results).

## 4. Later phases

- [ ] Loopback self-test (mode LOOPBACK, transceiver disabled).
- [ ] Sniffing a known-good ESP32 RS485 bridge <-> STM32 node: frames, CRC verdicts, response times against the analyzer.
- [ ] Event rate at 115200 baud with 4-byte frames and 256-byte frames: no `OVERFLOW`.
