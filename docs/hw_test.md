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
- Open item (resolved most likely by the soak, 6.3), see phase7b_plan.md ("Frame interval of 1.99 s"): the frame starts are 4.198, 5.196, 6.187, 7.185, 8.200, 9.212, 10.214, **12.214**, 13.202, ... s: one gap of exactly two scan periods (1.99-2.00 s) between 10.214 and 12.214 s. Not a dropped frame by anything the firmware could see at the time (there was no counter); the counters now exist (6.3).

### 6.3 Soak and stress of the ADAPTER queue (assistant, 2026-10-26, board in ADAPTER, no slave)

`scripts/adapter_soak.ps1` plays QModMaster (8-byte request in one write, no slave), `scripts/read_diag.ps1` reads the firmware counters through the debugger (no switch needed), `scripts/adapter_stress.ps1` steps the period and prints the counter deltas. The ADAPTER LED goes dark for 300 ms when a PC frame or byte is dropped.

- [x] **Soak 300 frames at 250 ms (75 s): 300 sent = `pc_frames` 300 = `frames_tx` 300 = `tx_done` 300; `frames_dropped` 0, `bytes_dropped` 0, `tx_done_bad` 0, UART0 parity / framing / break / overrun errors 0, STATUS tx_overflow / wr_rejected / mode_rejected / ev_overflow 0.** The firmware loses nothing at a Modbus-like rate; the 1.99 s gap in `2026-10-26_adapter_fixed.csv` (a single missing scan, intervals jittering +-14 ms) is therefore most likely QModMaster's own scan timer, not a firmware drop. A 60 s QModMaster capture compared with its Packets counter and `read_diag` would close it completely (owner, optional).
- [x] **Stress, same 8-byte frame, 100 frames per period (counter deltas):**

| Period (ms) | Sent | PC frames seen | On the bus | Dropped | Bytes in | TX_DONE bad | UART errors |
|---|---|---|---|---|---|---|---|
| 50 / 30 / 20 | 100 | 100 | 100 | 0 | 800 | 0 | 0 |
| 15 | 100 | 90 | 89 | 1 | 800 | 0 | 0 |
| 12 | 100 | 50 | 47 | 3 | 800 | 0 | 0 |
| 10 | 100 | 21 | 20 | 1 | 800 | 0 | 0 |
| 9 | 100 | 3 | 3 | 0 | 800 | 0 | 0 |
| 8 | 100 | 2 | 2 | 0 | 800 | 0 | 0 |

  Refinement, 200 frames per period: 20, 19, 18, **17 ms: 200 / 200 / 200, 0 dropped**; 16 ms: 194 frames seen (6 merged), 0 dropped; 15 ms: 183 seen, 181 on the bus, 2 dropped.

- **Known limit (documented, harmless for real masters): the shortest request period with every frame kept separate and nothing dropped is about 17 ms** (20 ms and more with margin). Why:
  1. One 8-byte request takes 8 x 1.146 ms = 9.17 ms on UART0 (9600 baud), and the frame is only complete after UART0 silence >= t3.5 = 4.01 ms. Two requests closer than 9.17 + 4.01 = **13.2 ms** (start to start) have less than t3.5 of silence between them: by the Modbus RTU rule they ARE one frame, and the adapter sends them as one longer frame (all bytes are kept: `Bytes in` is 800 at every period; "PC frames seen" falls, e.g. 50 at 12 ms). That is correct behaviour, not a loss.
  2. The PC side is not exact (Windows timer, USB / DAP-Link buffering: jitter of about +-3 ms): so the merging starts already at 16 ms instead of 13.2 ms.
  3. The transmitter needs 8 x 1.152 + lead + tail = 9.23 ms plus the TX_DONE hand-shake (about 9.3 ms) before it can take the next frame; the queue holds ONE waiting frame. In the nominal case frames close >= 13.2 ms apart, longer than 9.3 ms, so the queue never fills. A frame is dropped (`frames_dropped`, ADAPTER LED dark) only when jitter squeezes two frame ends closer than about 9.3 ms (15 ms and below).
  4. A real master waits for the response (and its t3.5, a minimum of 8 request + 7 response characters + turnaround) before it sends again: well above 30 ms, so the limit is never reached.
  If ever needed: a deeper queue (a second 256-byte buffer, 256 bytes RAM) would move drops down to the 13.2 ms merge limit; not done because no master can produce those rates.

### 6.4 Still to do (owner)

- [ ] Logic-analyzer power-up / flashing trigger check (PIN_18 rising edge must never fire, with the 5 k pull-down fitted).
- [ ] MAX3485 enable / disable times (B8): datasheet looked up and compared (OPEN_QUESTIONS B8: 90 ns max enable, 1 tick16 = 6.5 us at 9600 / 0.54 us at 115200 is enough); bench verification (first bit of a frame undistorted at the highest baud rate in use) waits for the modules.

## 7. Phase 7c: the USB1 data port (CDC), bench checklist (plan: phase7c_usb_plan.md section 7, modules: usb_link.md)

Tools: `host/.venv/Scripts/python.exe scripts/usb_bench.py <command>` (finds the port by VID:PID CAFE:4001; `ports` lists it), `scripts/read_diag.ps1` (counters through the debugger), the logic analyzer on PIN_17 (TXD) / PIN_18 (DE) with `scripts/bench_analyze.py`,
QModMaster on the CDC port (any line coding), UART0 / COM17 = the debug log (115200 8N1, `scripts/reset_run_uart.ps1` or any terminal). The port number follows the serial string (COM21 on the development PC).

- [x] **Enumeration and LOOPBACK over USB** (jumper PIN_21): `usb_bench.py loopback-check` -> PASS (2026-10-26, `SELFTEST PASS ... rsp_ms=20.299..20.345`, `@CFG` round trip, self-test refused at 19200 and PASS again at 9600 8E1).
- [x] **SNIFF over USB** (switches open): `usb_bench.py sniff-check` -> PASS 2026-10-26 (banner on open, `?` once even with CR LF, junk ignored, `@CFG` ok/err answers, restore to 9600 8E1). Still open: `rtutap sniff --port COM21` against a real bus with traffic (no traffic was on the bus; the tool ran 6 s without error).
- [ ] **ADAPTER over USB, one request:** QModMaster (9600 8E1) on the CDC port, request `01 03 00 00 00 01 84 0A`: analyzer shows one DE pulse, 8 bytes at 1152 us spacing, lead / tail per the baud rule (as in phase7b_plan.md); bytes of the slave's answer reach QModMaster.
- [ ] **Byte-by-byte writer** (`usb_bench.py adapter-send --bytewise`, 8 / 25 / 100 bytes): ONE DE pulse and one contiguous frame on the bus (the 3 ms idle rule), counters `pc_frames` +1.
- [ ] **Line coding walk:** `usb_bench.py line-coding` (9600 8E1 -> 19200 8N2 -> 115200 8O1 -> 300 baud / 1.5 stop refused -> 115200 8N1 -> 9600 8E1): the analyzer decodes each supported frame with the right baud / parity / stop; the refused steps put nothing on the bus, the ADAPTER LED blinks at 5 Hz and UART0 logs "USB line coding not supported".
- [ ] **Soak and stress** (`usb_bench.py adapter-soak --count 300 --period 250`, then `adapter-stress`): UART baseline was 300 / 300 / 300 with 0 dropped and a loss limit at about 17 ms; over USB expect `pc_frames == frames_tx == sent`, `frames_dropped = 0`, back-pressure (`uf_stalls`) only at periods below the bus frame time (about 9.3 ms), never a lost or merged frame.
- [ ] **Frames of 25 / 64 / 100 / 256 bytes** (`adapter-soak --size N`): one frame each on the analyzer (64 and 128 have no ZLP: the idle rule closes them).
- [ ] **USB-C cable only** (DAP-Link unplugged, USB1 only): power-up, SNIFF banner, LOOPBACK self-test, an ADAPTER frame with the analyzer. The firmware does not wait for UART0.
- [ ] **Unplug / replug** USB1 while the board runs in each mode (and while a frame is going out): the board keeps running, the port comes back with the same number, `rt_diag.usb_umounts` / `usb_mounts` count it.
- [ ] **Reset the board (NRST / flash cycle) while the host tool holds the port:** the port disappears and returns; `rtutap` reconnects (host task list 1). *Unplug / replug case done, see 7.7; NRST and flash cycle with the host tool not run.*
- [ ] **DE during USB events** (analyzer trigger on a PIN_18 rising edge): never fires on plug, unplug, enumeration, port open / close, line-coding change or reset (the 5 k pull-down stays fitted).

### 7.1 Rule: SWD / COM17 dead -> check the AG32 through the independent path before any power cycle (owner, 2026-10-26)
Case on 2026-10-26: after the QModMaster session `read_diag.ps1` failed ("cannot read IDR", also at 1 MHz) and UART0 did not answer `?`, yet a frame written to the USB port still produced the right DE pulse on the analyzer and the ADAPTER LED stayed on: the probe link had failed, the AG32 had not.
Escalation order: (1) test the AG32 through the other path (USB data port with a known frame, `?` in SNIFF / LOOPBACK, mode LEDs) and note the result; (2) replug the DAP-Link only (reseat SWD) and retry `read_diag.ps1`, which does not reset the CPU (the counters survive); (3) only then power-cycle everything.
The same text is in the `ag32-build-flash` skill, section 5. After the DAP-Link replug the counters were intact (`loops` 74 M, `usb_mounts` 1): the board had not been reset.

### 7.2 Results, ADAPTER over USB (assistant + owner, 2026-10-26, COM21, jumper PIN_22, no slave on the bus)
- **QModMaster** (owner capture `docs/bench/2026-10-26_usb_adapter_qmodmaster.csv`, analysed with `bench_analyze.py --tx 0 --de 1`): 49 frames = 49 DE pulses (one per frame), 483 characters, 0 parity/stop errors; FC03 count 1/3/7/8/9/10 (8 bytes) and FC16 x3 registers (15 bytes) each one contiguous frame; **lead 6.8 .. 13.0 us, tail 6.6 .. 6.7 us**, character pitch 1152 us, longest DE-high 17.3 ms (15 bytes). This also settles the open point of the plan: QModMaster FC03 count 10 and FC16 arrive as one write, **T_idle = 3 ms stays**.
- **Byte-by-byte writer** (one `write()` per byte, 8 / 25 / 64 / 100 / 256 bytes, 3 repetitions each, 9600 8E1): `pc_frames` = `frames_tx` = 3, 0 dropped, 0 discarded, `tx_done_bad` 0, bytes counted exactly. The short-packet rule would have split every one of these.
- **One write of 8 / 25 / 64 / 100 / 128 / 256 bytes** (x3 each): one frame each, counters exact (64 and 128 have no ZLP: closed by the idle rule).
- **Stress** (`usb_bench.py adapter-stress`, 100 frames of 8 bytes per step, read_diag deltas; counters exact, `tx_done_bad` 0 everywhere, 0 `frames_dropped`, 0 bytes lost):

| period (ms) | 50 | 20 | 12 | 10 | 9.5 | 9 | 8 | 5 | 0 (back to back) |
|---|---|---|---|---|---|---|---|---|---|
| frames on the bus (of 100) | 100 | 100 | 100 | 100 | 100 | 100 | 92 | 44 | 4 |
| back-pressure episodes (`uf_stalls`) | 0 | 0 | 0 | 0 | 0 | 0 | 21 | 24 | 0 |

  Every byte arrives (800 of 800) but from about 9 ms (the bus frame time, 9.2 ms) down the host's writes pile up in the USB FIFO behind the busy bus and the framer pulls several of them out within 3 ms of each other: **they merge into one longer frame** (documented limit of the rule: a master that pipelines faster than the bus can carry is outside the contract; UART baseline lost frames above 60 requests/s, here none is lost but merged). At 9 ms and above (every real master, which waits for the response) 1:1 without exception.
  Possible later improvement if wanted: remember the arrival time of each USB packet in the FIFO so that frames written apart stay apart under back-pressure.
- **Line coding walk** (`usb_bench.py line-coding`): 9600 8E1 -> 19200 8N2 -> 115200 8O1 -> 9600 8E1 -> 300 baud (refused) -> 9600 8E1.5 (refused) -> 115200 8N1 -> 9600 8E1: 8 requests, `frames_tx` +6, `lc_rejected_events` +2, `usb_refused_bytes` +16, `uf_discarded_frames` 0: the two unsupported settings put nothing on the bus. **Analyzer (owner capture `docs/bench/2026-10-26_usb_linecoding.csv`, `scripts/bench_linecoding.py`): PASS** - the six DE pulses decode with their own settings (9600 8E1, 19200 8N2, 115200 8O1, 9600 8E1, 115200 8N1, 9600 8E1) to `01 03 00 00 00 01 84 0A`, 0 parity/stop errors, pitch 11.06 bits (10.06 for 8N1), lead 0.8 .. 12.4 us (1.0 .. 1.9 tick16), tail 1.0 .. 1.1 tick16 (0.57 us at 115200); the two refused steps: no TX edge outside a DE pulse. LED blink at 5 Hz during the refused steps: owner to confirm.

### 7.3 Cable, reset and text-mode checks (owner, 2026-10-26; analyzer D0 = PIN_17, D1 = PIN_18, D2 = PIN_16, DE rising-edge trigger armed in each; 5 k DE pull-down fitted)
- [x] **USB1 unplugged ~3 s and replugged** (ADAPTER, DAP-Link kept in): ADAPTER LED stayed on the whole time, COM21 disappeared and came back, DE trigger did not fire.
- [x] **NRST pressed while the host held the port:** DE trigger did not fire; the mode LED went off while NRST was held and came back after the release; COM21 came back.
- [x] **USB-C only** (DAP-Link unplugged, board powered from USB1): the ADAPTER frame decoded correctly on the analyzer; then SNIFF (both jumpers open) and LOOPBACK (PIN_21 -> GND): the DE trigger never fired in either, no bus activity. (The firmware does not wait for UART0 or the debugger.)
- [x] **LOOPBACK, PC junk bytes:** QModMaster on COM21 sending Modbus frames in LOOPBACK: PIN_17 flat high and PIN_18 flat low (timer capture); nothing reaches the bus pins. (The self-test did not run: a request frame contains no 0x54 = 'T'.)
- [x] **LOOPBACK, self-test on the pins:** 15 s timer capture with the self-test started by SW2 and by 'T' on COM21: PIN_17 flat high, PIN_18 flat low. This is the expected result: in LOOPBACK the core transmits internally (the frames are visible in the event stream) and the pin gate holds `rs485_txd` high and `rs485_de` low (`make prove-de`: proven for every state; here confirmed on the pins).
  **Judgement:** the TX-idle-high / DE-low gate is **confirmed on hardware for LOOPBACK and for SNIFF** (flat pins during the self-test, during PC junk, and in all three modes on USB-C-only power). What this capture does not show is the self-test verdict seen by the owner (PuTTY text left blank in the report); the verdict itself was read by `usb_bench.py loopback-check` (`SELFTEST PASS ... rsp_ms=20.299..20.345`, run 2026-10-26 on the same firmware).
- [ ] **Open:** the 5 Hz ADAPTER LED blink on refused line codings (re-run only the two refused steps with the owner watching); `rtutap sniff` against real bus traffic; 1-hour random-size soak.

### 7.4 Back-pressure and merged frames (decision of the owner, 2026-10-26: no per-packet timestamps)
Frames written faster than the bus can carry them merge on any real RS-485 adapter as well, and real masters wait for the response. So the firmware does not try to keep them apart; it makes the situation visible instead:
- counter `uf_stalls` = back-pressure episodes (the frame queue was full while bytes waited in the USB FIFO); in `rt_diag` (`scripts/read_diag.ps1`), in the `?` status ("USB frame queue stalls") and in the 10-second ADAPTER line of the UART0 log;
- the ADAPTER LED goes dark for 100 ms at every new episode (same indication as a dropped frame, shorter).
Reading the stress table of 7.2 with this in mind: from 8 ms to 5 ms the merges come with stalls (the bus is the bottleneck: 21 / 24 episodes); at 0 ms (back to back) the writes are less than the 3 ms idle time apart, so the framer merges them without any back-pressure (0 stalls). A merge is therefore **not always announced by the counter**: only the queue-full case is. Bytes are never lost (800 of 800 in every step); a merged frame is a longer frame that the slave sees as invalid.
Verified after the change (firmware re-flashed): stress at 8 ms -> 91 of 100 frames on the bus, 21 stalls (LED effect: owner to confirm); at 0 ms -> 4 frames, 0 stalls.

### 7.5 Soak waveform evidence (owner capture during the 1-hour random-size soak, `docs/bench/2026-10-26_usb_soak_slice.csv`, 7.5 s, analysed with `bench_analyze.py --tx 0 --de 1`)
36 DE pulses = 36 frames (one DE pulse each; sizes 8 x7, 25 x5, 64 x6, 100 x6, 128 x7, 256 x5 characters), 3341 characters, 0 parity / stop errors, **lead 6.6 .. 12.4 us, tail 6.6 .. 6.7 us**, character pitch 1152 .. 1153 us, no merged or split frame; the 256-byte frames hold DE high for 295.0 ms without dropout.
The counters of the whole hour (`usb_bench.py soak-random`, firmware deltas) follow below once the run has finished.

**1-hour soak result (`usb_bench.py soak-random --seconds 3600 --seed 8`, 2026-10-26, ADAPTER, 9600 8E1, no slave):** 16023 frames (sizes 8 / 25 / 64 / 100 / 128 / 256, every 10th frame written byte by byte, next frame only after the previous one left the bus), 1,556,726 bytes in 3601 s. Firmware deltas: `pc_frames` = `frames_tx` = `tx_done` = **16023**, `pc_bytes` = 1,556,726 (exact), `frames_dropped` 0, `bytes_dropped` 0, `tx_done_bad` 0, `uf_stalls` 0, `uf_discarded_frames` 0, `st_*` flags 0, `console_dropped` 0, `lc_rejected_events` 0; `loops` 119 M. **PASS.**
(An earlier first run with seed 7 was aborted at ~450 s / 2000 frames when the board was reset by the bench wiring work; its counters were lost, the waveform slice of 7.5 allowed no conclusion either way and the full hour was repeated from scratch.)

### 7.6 Live-bus SNIFF cross-check with the ESP32 traffic generator (assistant, 2026-10-26; ESP32 GPIO17 TX, 3.3 V TTL, direct to PIN_16, common GND, no transceiver; SNIFF over USB COM21)
- **Method:** ESP32 console on COM22: `gen on 1000` for 60 s, its own log of every emitted frame with timestamps (GEN REQ / GEN RSP / GEN BAD_CRC) against `rtutap sniff --port COM21 --bus-baud 9600 --bus-parity E --bus-stop 1 --jsonl` (the host tool sends `@CFG`, prints `Bus configuration: CFG OK 9600 8E1`).
- **Result (first time the host decoder sees real frames): PASS.** ESP32 emitted **133** frames, RTUtap decoded **133**, the sequence is identical **byte for byte and in order**; the CRC=BAD frames are exactly the 12 BAD_CRC frames of the ESP32 (every 11th frame = every 5th cycle); 60 REQ->RSP pairs, `rsp` measured 9.78 .. 10.85 ms (the generator sends the response 20 ms after the START of the request; the request itself takes 9.2 ms, so about 10.8 ms after the request END -- not 20 ms); no warnings, no spurious frame while the line was idle (60.00 s from first to last frame), no dropped event.
- **Trap found on the way (not a firmware bug):** the first attempt showed 77 of 77 frames as `00 00 ...` with framing errors: the bus configuration of the board was **115200 8N1**. In ADAPTER the bus config follows the host's line coding, and the config persists when the switch moves to SNIFF (decision D3): the last port open before the switch had been at 115200 8N1. The mode line (`== mode SNIFF ... bus 115200 8N1 ==`) and `?` show it. Cure = `@CFG` / `rtutap sniff --bus-baud ...` (what the option is for). Worth a line in the host docs: **always give --bus-* (or send @CFG) before sniffing a bus whose settings you know.**
- **`--bus-*` end to end:** ESP32 `line 19200 N 2`, `rtutap sniff --port COM21 --bus-baud 19200 --bus-parity N --bus-stop 2` -> `Bus configuration: CFG OK 19200 8N2`, 56 frames emitted = 56 decoded identical (rsp 14.67 .. 15.42 ms; at 19200 8N2 the request takes 5.7 ms, 20 ms after the request start), CRC=BAD at the 5 expected places. One extra 1-byte frame (`00`, framing error) at the very end is the ESP32 re-configuring its UART back to 9600 8E1 while RTUtap was still at 19200 (test artifact). Both sides restored to 9600 8E1 (`@CFG 9600 E 1` answered `CFG OK 9600 8E1`, ESP32 `Line configured: 9600 baud, 8E1`).
- **Follow-up (owner request, 2026-10-26):** the device now prints `BUS CONFIG <baud> 8<P><S> (source: boot default | USB line coding in ADAPTER | @CFG; change with @CFG ...)` in the banner when the port opens (verified on the board: `source: boot default`, then `source: @CFG` after `@CFG 19200 N 2`), and `rtutap sniff` shows it with the mode line as `[device] ...` (docs/host_tool.md). Note on the numbers above: the generator sends the response 20 ms after the START of the request, so the measured gap after the request END is ~10.8 ms at 9600 8E1 (request 9.2 ms) and ~15 ms at 19200 8N2 (request 5.7 ms); that is correct, not an error.

### 7.7 Host-tool reconnect on hardware (owner, 2026-10-26)
ESP32 generator running, `rtutap sniff --port COM21 --bus-baud 9600 --bus-parity E --bus-stop 1`, USB1 unplugged for ~5 s and replugged: **the tool reconnected by itself and resumed decoding frames without restarting the command. PASS.** (Host task 1 of docs/phase7c_usb_plan.md; the unit tests use a fake transport.) Not covered: NRST while the tool holds the port, and a flash cycle; whether the `@CFG` was re-applied was not read from the screen (the tool is written to re-send it, and the decode after the replug was correct).

### 7.8 Self-test verdict on the LEDs (owner request 2026-10-26, revised the same day; `main.c` `vd_state`, mapping and pattern in `rtutap_selftest.c`: `rt_vd_from_result`, `rt_vd_pattern`; PC-tested)
After a LOOPBACK self-test, started by `T` (over the CDC or UART0) or by SW2:
- **PASS:** all four LEDs blink together **3 times**, 400 ms on / 400 ms off (2.4 s), then the normal mode display resumes (LED2 for LOOPBACK).
- **FAIL:** all four LEDs blink together **once** (800 ms), then the normal mode display resumes. (First version: LED3 solid for FAIL; replaced at the owner's request.)
- The blink is non-blocking and replaces the mode display while it runs. A new self-test, a press of SW2 or a mode change cancels a running pattern. The LEDs are active-low; the pattern is in logical levels and goes through `led_write()`.
- **The verdict is derived only from the judge's own result:** `vd_state = rt_vd_from_result(rt_st_result(...))`; no other code path sets it.
- **Bug report 2026-10-26 (owner, by eye): "pressing F also gives the 3-blink PASS pattern".** The first `F` only forced the FAIL *display* (it injected no failure and ran no test). Investigation: on the same firmware, `F` over COM21 left `vd_state` = 2 (FAIL) with LED2 + LED3 lit for 5+ s (read through the debugger, `scripts/vd_probe.ps1`), and `T` gave `vd_state` = 1 (PASS) with the blink, so the firmware did not show PASS for `F` in that reproduction; the cause of what was seen on the bench was **not found** (a still-running PASS blink of an earlier `T` or SW2 press within the same 2.4 s, or an SW2 bounce starting a test, are the candidates). Either way an indicator that cannot be trusted had to be made verifiable, so:
  - `F` is now a **real fault injection**: it runs the full self-test with the wrong-CRC frame sent with a VALID CRC (`send_frame(RT_ST_BAD, ..., inject_fault)`); the real judge reports `SELFTEST FAIL ... WRONG: ...` and only then does the LED pattern follow. The UART0 / CDC log shows `SELFTEST FAULT INJECTION: ...` and the `SELFTEST FAIL` line, so the pattern can be checked against the printed verdict.
  - **Regression tests** (`test_adapter_selftest.py`): (1) the mapping verdict -> LED verdict is asserted for EVERY PASS / FAIL case of the self-test judge (`VD 1` if and only if the result line is `SELFTEST PASS`): a failing test can never map to the PASS pattern; (2) the pattern of both verdicts at the phase boundaries (PASS: on 0-399,999 us, off, on from 800,000, ... over from 2,400,000; FAIL: on 0-399,999, off 400,000-799,999, over from 800,000; no verdict: left alone; the two verdicts differ at 1.0 s and 1.8 s); (3) fail-first: with `rt_vd_from_result` forced to PASS the test fails (`VD 1` next to `SELFTEST FAIL`), with the FAIL pattern forced to the PASS pattern it fails at 800,000 us.
- Hardware check (owner, by eye), board in LOOPBACK (PIN_21 -> GND):
  - [x] **PASS** by SW2 and by `T`: all four LEDs blink 3 times, then LED2 steady. (owner, by eye, 2026-10-26: as described)
  - [x] **FAIL** by `F` (the test takes about 2.3 s, then the pattern): all four LEDs blink ONCE, then LED2 steady; the log shows `SELFTEST FAIL`. Send `T` right after: 3 blinks. (owner, by eye, 2026-10-26: as described; the earlier report of a 3-blink pattern after `F` did not occur again with the real fault injection)
  - [x] Nothing else changes the mode display afterwards. (owner, by eye)

### 7.9 The three LOOPBACK test modes (summary, 2026-10-26)
`T` / SW2 self-test (PASS, hardware result 7.8 and `usb_bench.py loopback-check`: `SELFTEST PASS cycles=10 req=10 resp=10 bad=2 other=0 tx_done=22 rsp_ms=20.299..20.345`), `F` fault injection (real judge FAIL, `SELFTEST FAIL cycles=10 req=10 resp=10 bad=0 other=2 tx_done=22 ... WRONG: bad-CRC frames, unexpected frames`, LEDs blink once), `L` LED test (LED map and active-low polarity measured by the owner, `docs/ag32/BOARD.md`). The table with the keys is in the README ("LOOPBACK Test Modes"). Bench status: `T` and `F` confirmed by eye and in the log; `L` done on 2026-10-26 in Phase 7b (UART0 firmware) and **repeated by the owner with the USB firmware** (reported 2026-10-26: done, OK; the printed pin-level log was not kept).
