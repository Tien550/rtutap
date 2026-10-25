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

## 4. Later phases

- [ ] Loopback self-test (mode LOOPBACK, transceiver disabled).
- [ ] Sniffing a known-good ESP32 RS485 bridge <-> STM32 node: frames, CRC verdicts, response times against the analyzer.
- [ ] Event rate at 115200 baud with 4-byte frames and 256-byte frames: no `OVERFLOW`.
