# Hardware test checklist (RTUtap on the real carrier board)

Created in Phase 4 with the bus-safety checks; extended by the later phases (loopback self-test, sniffing a known-good bridge). Nothing here has been run yet:
**everything below is unverified until the board exists.** Needed: oscilloscope or logic analyzer (≥ 4 channels, ≥ 20 MS/s), a second RS-485 node (USB-RS485 adapter),
the DAP-Link probe (flashing rules: CLAUDE.md, `ag32-build-flash` skill).

## 1. DE safety (before anything is connected to a real bus)

Measure with the A/B pair **disconnected** from other nodes and a scope on the transceiver's DE pin and on A/B.

- [x] DE has a pull-down of **1 k … 5 k** (not 10 k, see section 6) and DI (`txd`) idles high (internal pull-up during reset; an external pull-up is optional) — done on the bench 2026-10-26 with 5 k; the PCB must carry it (schematic check).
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
PIN_18 -> EN with **1 k … 5 k EN -> GND (mandatory: the AG32 pulls PIN_18 high during reset)**. 3.3 V only. Remove the module's 120 ohm if the node is not at the end of the bus. EN joins DE and /RE: no echo while transmitting (`echo_check` off).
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

### 6.1 Bench results 2026-10-26 (owner; Saleae CSV, 16 MS/s, in `docs/bench/`; analysed with `scripts/bench_analyze.py`)

| File | Channels | What it shows |
|---|---|---|
| `2026-10-26_adapter_1.csv` | Ch1 = PIN_17 TX, Ch2 = PIN_18 DE | ADAPTER + QModMaster, no pull-down: 20 scans; 7 DE pulses of 1.355 ms per scan, one character each (`01 03 00 00 00 01 84`, parity OK, `0A` missing); lead 105-110 us, tail 104.3 us; start-to-start 1361-1367 us. One 631.5 ms DE pulse at t = 89.0 s (a reset / boot) |
| `2026-10-26_adapter_reset_nopulldown.csv` | Ch1 = TX, Ch2 = DE | same, around a reset: DE high about 1.64 s (about 1 s reset hold + about 0.63 s boot / configuration), no TX activity |
| `2026-10-26_adapter_reset_5k.csv` | Ch0 = TX, Ch1 = DE, Ch2 = RX | with 5 k PIN_18 -> GND: in the reset window (22.17-24.15 s) DE low, TX high, RX high; longest DE-high of the capture 1.36 ms; ADAPTER drives DE for every frame (24 of 24) and resumes after the reset |

Results: (1) **IO state in reset = internal pull-up on all pins -> DE pull-down 1 k ... 5 k mandatory** (BOARD.md, OPEN_QUESTIONS B7). (2) **ADAPTER bug found and fixed in firmware** (docs/phase7b_plan.md, "ADAPTER bug"): the DE and byte pattern above was one frame per byte, a lost last byte and a DE lead / tail of 16 tick16 = one whole bit. (3) The earlier 631 ms DE pulse was a reset, not a firmware fault.

### 6.2 After the ADAPTER fix (owner, 2026-10-26) — PASS on hardware

Capture `docs/bench/2026-10-26_adapter_fixed.csv` (16 MS/s; Ch0 = PIN_17 TX, Ch1 = PIN_18 DE, Ch2 = PIN_16 RX; 5 k PIN_18 -> GND fitted; PIN_22 -> GND, QModMaster COM17 RTU 9600 8E1, slave 1, read holding register addr 0, count 1, scan 1000 ms). Confirmed with `python scripts/bench_analyze.py docs/bench/2026-10-26_adapter_fixed.csv --tx 0 --de 1 --rx 2`:

- [x] **12 of 12 frames: 8 bytes `01 03 00 00 00 01 84 0A`, parity OK, exactly ONE DE pulse per frame** of 9.23 ms (never drops between the bytes), lead 8.7-11.2 us (1 tick16 = 6.5 us + quantisation of the pin), tail 6.6-6.7 us, character start-to-start 1152 us (11 bits + 1 tick16, as designed); PIN_16 (RX) idle high throughout.
- [x] **Fast out** (PIN_22 jumper pulled while QModMaster was scanning; visual check on the analyzer, no CSV): DE never rose again, TX stayed high, the board left ADAPTER.
- [x] **LOOPBACK** (PIN_21 -> GND, PIN_22 open, `scripts/mode_check.ps1 -Mode LOOPBACK -Log loopback.log`, run by the assistant): `SELFTEST PASS cycles=10 req=10 resp=10 bad=2 other=0 tx_done=22 rsp_ms=20.117..20.182`, `check_selftest.py` PASS (the earlier checker failure was a UTF-8 BOM written by PowerShell, fixed).
- Open item, see phase7b_plan.md ("Frame interval of 1.99 s"): the frame starts are 4.198, 5.196, 6.187, 7.185, 8.200, 9.212, 10.214, **12.214**, 13.202, ... s: one gap of exactly two scan periods (1.99-2.00 s) between 10.214 and 12.214 s. Not a dropped frame by anything the firmware could see at the time (there was no counter); the counters now exist (6.3).

### 6.3 Repeat / soak for a missing frame (owner and assistant)

- [ ] Board in ADAPTER (PIN_22 -> GND), PuTTY / QModMaster closed: `.\scriptsdapter_soak.ps1 -Count 300 -PeriodMs 250` (plays QModMaster; 75 s) then `.\scriptsead_diag.ps1` (reads the firmware counters through the debugger without touching the switches): `pc_frames` must equal the number sent, `frames_tx` the same, `frames_dropped`, `bytes_dropped`, `tx_done_bad`, `uart_pe/fe/oe`, the STATUS flags all 0. Also visible: the ADAPTER LED goes dark for 300 ms whenever a PC frame or byte is dropped.
- [ ] 60 s capture with QModMaster: compare the number of DE pulses with QModMaster's Packets counter and with `read_diag` (`pc_frames`, `frames_tx`).
- [ ] The same counters are printed by `?` after the switch is moved to SNIFF (they survive mode changes).

### 6.4 Still to do (owner)

- [ ] Logic-analyzer power-up / flashing trigger check (PIN_18 rising edge must never fire, with the 5 k pull-down fitted).
- [ ] MAX3485 enable / disable times (B8) against lead / tail = 1 tick16.
