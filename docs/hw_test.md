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

## 5. Phase 7a on-board self-test (rtutap_sniff firmware, old pin map) — superseded by section 6

Pins in Phase 7a were RX 25 / TX 26 / DE 27, which carry the board LEDs: see section 6 for the current map and bench checks. Status 2026-10-26: the firmware self-test passed on the board (phase7a_plan.md); the baud sweep
(`scripts/baud_sweep.ps1`) delivered all 200 lines intact at every rate up to 3 Mbaud. **Voltage warning, always: the AG32VF303CCT6 pins are NOT 5 V tolerant (IO absolute maximum 3.6 V).** Only 3.3 V logic; the MAX3485 module on 3.3 V.


## 4. Later phases

- [ ] Loopback self-test (mode LOOPBACK, transceiver disabled).
- [ ] Sniffing a known-good ESP32 RS485 bridge <-> STM32 node: frames, CRC verdicts, response times against the analyzer.
- [ ] Event rate at 115200 baud with 4-byte frames and 256-byte frames: no `OVERFLOW`.

## 6. Phase 7b: mode switches, TX idle rule, RS-485 module (pins RX 16 / TX 17 / DE 18, MODE0 21, MODE1 22, LEDs 25..28, SW2 29)

Module (BOARD.md): MAX3485 module EN, VCC, RXD, TXD, GND / A, B, GND. +3.3 V -> VCC, GND -> GND, PIN_17 -> module DI (the module's driver input; check what its "RXD" label means), PIN_16 <- module RO (its "TXD"),
PIN_18 -> EN. 3.3 V only. Remove the module's 120 ohm if the node is not at the end of the bus; if EN is high at power-up add 10 k EN -> GND. EN joins DE and /RE: no echo while transmitting (`echo_check` off).
Switches: PIN_21 / PIN_22 to GND via jumper or switch; open = SNIFF.

Logic analyzer: D0 = PIN_17 (TX, decoded 9600 8E1), D1 = PIN_18 (DE), D2 = PIN_16 (RX).

- [ ] **Power-up and flashing** (all modes): trigger on a **rising edge of D1**; it must never fire during power-up, FPGA configuration, firmware flashing and reset. Record glitches (OPEN_QUESTIONS B7).
- [ ] **SNIFF and LOOPBACK (switch 11 and 10):** D1 always low, D0 always high (also while `T` runs the LOOPBACK self-test on COM17: the frames stay inside the FPGA).
- [ ] **ADAPTER (switch 01) with QModMaster** (COM17, 9600 8E1, slave 1, read holding register addr 0, count 1): D0 decodes `01 03 00 00 00 01 84 0A`; D1 rises before the first start bit, falls right after the last stop bit and never
  drops in the middle of the frame; consecutive frames are separated by >= t3.5 (4.01 ms at 9600 8E1).
- [ ] **Switching while sending:** with a long frame on the wire move the switch from 01 to 11: D1 falls after the current character plus the tail, D0 shows only complete characters, then idles high.
- [ ] **Switch bounce:** 11 -> 01 takes 20 ms to become ADAPTER (STATUS `[24:23]` / the LED); 01 -> 11 reacts at once.
- [ ] Optional: jumper PIN_16 to GND during a SNIFF phase: `line_low_long ASSERTED`; removing it clears it (and one break frame line).
- [ ] LEDs (BOARD.md): the polarity/order test (key `L`) and the mode/frame indication.
- [ ] SW2 in LOOPBACK runs the self-test (same as `T`).
