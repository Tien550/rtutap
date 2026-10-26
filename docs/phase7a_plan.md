# Phase 7a — on-board self-test (minimal Phase 7, no external signal source)

> **Pin map note (2026-10-26):** this document uses the Phase 7a pins RX 25 / TX 26 / DE 27. They carry the board LEDs; Phase 7b moved the RS-485 pins to **RX 16 / TX 17 / DE 18** (BOARD.md §0). The results below stay valid for the logic/firmware behaviour.

Re-scoped 2026-10-26 after the board was identified (AG32VF303CCT6, LQFP-48; docs/ag32/BOARD.md §0). The first flash of the new design was approved by the owner in the same message
(via the `ag32-build-flash` skill script). Original plan (USB-serial source on PIN_66, QModMaster) is dropped: the 100-pin pin numbers do not exist on this chip.

## Goal

Prove on the real chip, with nothing connected to PIN_25/26/27: the CPU ↔ FPGA register path (AHB window, bridge, `regs`), the event stream and its timestamps, the transmitter, CRC handling, and that
DE stays low. Also measure how fast the DAP-Link virtual COM port (UART0) can run (answers OPEN_QUESTIONS E6).

## Design

| Item | Decision |
|---|---|
| Logic device / pins | `AGRV2KL48`; `rs485_rxd` PIN_25 (internal weak pull-up, `rtutap_sniff.asf`), `rs485_txd` PIN_26, `rs485_de` PIN_27; UART0 PIN_30/31. Nothing between `tx_path.de` and the pin. |
| Wrapper | `platform/ag32/rtutap_sniff/logic/rtutap_platform_ip.v`: reference `ahb2apb`, reset synchronizer, `rtutap_core` (CLK_HZ 100 MHz), `local_int[1:0] = irq`, `slave_ahb_hready = 1`. Tested by `tb/platform` (3 cocotb tests, mutants in `test_platform.py`). |
| Is LOOPBACK able to transmit with DE low? | **Yes.** `tx_path` runs in LOOPBACK, its TXD feeds the receiver inside the FPGA, `rs485_de = de_core & (mode == ADAPTER)` is 0 (core tests `rtutap_core`, SAT proof `make prove-de`, wrapper test: DE sampled every clock). No RTL change was needed. |
| Firmware | `platform/ag32/rtutap_sniff/src/`: `main.c` (schedule, polling, non-blocking console ring), `rtutap_fmt.c/.h` (event → text line, pure C, golden-tested on the PC by `test/test_fmt.py`), `rtutap_regs.h`. No interrupts: polling (the IRQ path is covered by the wrapper test). |
| Phases (repeat) | SNIFF 6 s (RX pin only; expects no frame; a jumper PIN_25–GND gives `line_low_long`) → LOOPBACK 20 s of 200 ms cycles at **9600 8E1**: request `01 03 00 00 00 01`+CRC (`84 0A`), TX_DONE, 20 ms, response `01 03 02 12 34`+CRC, every 5th cycle 20 ms later a frame with a bad CRC (`DE AD`, append off). LOOPBACK is not able to see the RX pin (the mux selects the transmitter), hence the separate SNIFF phase. |
| Console | one line per frame / TX_DONE / OVERFLOW / status edge on UART0 (COM17, 115200), e.g. `[0.012345] len=8 CRC=OK TX gap=- ...  01 03 00 00 00 01 84 0A`; statistics every 10 s. Keys on UART0: `B` = baud sweep, `S` = statistics. |
| Baud sweep | firmware announces `BAUDTEST <b> start` at 115200, waits 600 ms, switches UART0 to `b`, sends 200 numbered 64-byte lines, returns to 115200 (`... end`). The PC script re-opens the port at `b` and checks every line (`scripts/baud_sweep.ps1`). Bauds: 230400, 460800, 921600, 1 M, 1.5 M, 2 M, 3 M. |

## Pass criteria (checked by `scripts/check_selftest.py` on a captured log)

1. Every LOOPBACK request line shows `len=8 CRC=OK TX` with bytes `01 03 00 00 00 01 84 0A`, every response `len=7 CRC=OK TX` `01 03 02 12 34 <crc>`; every 5th cycle one `len=7 CRC=BAD TX`.
2. Request → response gap (the `gap=` field of the response line) ≈ the firmware delay: 20 ms + one frame time of jitter-free polling (accept 19.0 … 21.5 ms: the firmware waits with the SDK's 1 ms tick `UTIL_GetMSec`, so a nominal 20 ms wait can end up to 1 ms early — measured 19.78 ms; a µs timer would remove it).
3. TX_DONE lines `bytes=8 flags=none` / `bytes=7 flags=none`; no `collision`, `echo_missing`, `OVERFLOW`, `ev_overflow`, `stream_errors`, `console_dropped_lines`.
4. SNIFF phases: no frame line while PIN_25 is idle (pull-up).
5. With the optional jumper PIN_25 → GND: `line_low_long ASSERTED` during the SNIFF phase, `CLEARED` after removing it (and one break frame line).
6. DE (PIN_27) and TXD (PIN_26) on a logic analyzer during power-up, FPGA configuration and flashing: DE low, TXD idle high — **bench check by the owner** (docs/hw_test.md §5); the firmware cannot see it.

## Sign-off before the first flash (CLAUDE.md)

Build only passed (AGRV2KL48: 1400 LUT4 = 66 %, 3/4 M9K, pins bound). Gates for the real wrapper: 3-seed native synthesis (`run_synth.ps1 -Seeds 666,1,2`): all seeds meet 100 MHz, min Fmax ≥ 105 MHz,
LUT4 ≤ 1478. If not met: stop and report (fallback: lower SYSCLK, docs/synth_native.md).

Flash policy: the owner approved the first flash of this design (2026-10-26); re-flashing the trial projects' logic + firmware through the skill stays allowed for this session. The skill script checks the narrow
`pio -t logic` exception (address 0x80027000, board agrv2k_103, no option-byte text); anything else: stop and ask. If UART0 is dead after the flash, restore `ag32_probe` through the skill and report.

## Results

### Wrapper simulation (`make test-platform`, 2026-10-26)

3 cocotb tests on `rtutap_platform_ip` + reference `ahb2apb` + `rtutap_core` (AHB master model, TXD pin decoded as 8E1 UART independently, `rs485_de` and `slave_ahb_hready` / `local_int[3:2]` checked in every clock):
`ahb_register_access` (VERSION, CLK_HZ, CTRL/LINE read-back, TS counter advances, asynchronous `resetn` clears everything), `loopback_request_response` (request/response/bad-CRC frames as the firmware sends them,
bytes on PIN_26 = register writes, own_tx on every character, TX_DONE counts 8/7/7, gap ≈ firmware delay, DE low), `sniff_rx_pin_irq_and_line_low` (frame on PIN_25, `local_int[0]` = event irq, `local_int[1]` = fault irq,
`line_low_long` follows the pin and a held-low line gives one break frame, no spurious frame with the pin idle, nothing transmitted in SNIFF). Plus `test_firmware_formatter` (the firmware's `rtutap_fmt.c` built on the PC with
ASan/UBSan against golden lines: frames, ERR flags, TX_DONE flags, OVERFLOW, stream errors, TS rollover, > 256-byte frames, restart).

Mutation check (`make mutate-platform`, wall 250 s): **20/20 caught** (Phase 7a figure; the wrapper has 34 mutants since Phase 7b, 34/34 caught in the complete run of 2026-10-26, wall 1312 s). Not covered by a mutant (and so by nothing in simulation): the reset synchronizer's release timing (async assert / sync release is identical in a cycle simulation) —
it is covered by the timing analysis of the real flow only.

| Mutant (wrapper) | Caught by |
|---|---|
| `we_in_access_phase` | loopback_request_response |
| `re_in_access_phase` | all 3 tests |
| `we_ignores_pwrite` | ahb_register_access |
| `addr_shifted` | all 3 tests |
| `addr_byte_bits` | all 3 tests |
| `wdata_zero` | all 3 tests |
| `pready_stuck_high` | all 3 tests |
| `prdata_zero` | all 3 tests |
| `irq_swapped` | sniff_rx_pin_irq_and_line_low |
| `irq_on_upper_lines` | sniff_rx_pin_irq_and_line_low |
| `irq_not_connected` | sniff_rx_pin_irq_and_line_low |
| `slave_hready_low` | all 3 tests |
| `bridge_reset_polarity` | all 3 tests |
| `core_reset_never_asserted` | ahb_register_access |
| `core_reset_inverted` | all 3 tests |
| `clk_hz_wrong` | ahb_register_access |
| `rxd_tied_high` | sniff_rx_pin_irq_and_line_low |
| `pslverr_stuck` | all 3 tests |
| `de_through_logic` | all 3 tests |
| `txd_inverted` | loopback_request_response |

### Native synthesis of the complete design (`platform/ag32/rtutap_sniff/run_synth.ps1 -Seeds 666,1,2`, device AGRV2KL48, build only)

| | Result | Gate |
|---|---|---|
| LUT4 (Supra) / generic (Yosys map) | **1400** (66.3 % of 2112) / 1393 | <= 1478 (70 %) -> met |
| Registers | 948 (44 %) | – |
| Block RAM | 3 of 4 | – |
| Fmax post-route, seed 666 / 1 / 2 | **118.9 / 117.0 / 116.6 MHz** (worst path `u_fd.gus[2]` -> `u_fd.in_frame`, slack 1.59 ns at 100 MHz, seed 666) | all seeds >= 100 MHz, min >= 105 MHz -> **met** |

### Hardware: flash and self-test (2026-10-26, AG32VF303CCT6 on the carrier board)

- **Flash** through the skill (`build.ps1 -Logic -Flash`): logic written + verified at `0x80027000` (99944 bytes), firmware 20.7 KB verified. The skill's option-byte guard first stopped the run on PlatformIO's banner line
  ``Verbose mode can be enabled via `-v, --verbose` option`` (the word "option"); after the owner's approval only that exact full line is exempt, `scripts/test_flash_guard.ps1` proves the guard still fails on an injected
  `option byte complement error` / `Warn :` line, a changed banner and a missing `wrote` line. The next flashes passed the guard (`guard OK`).
- **Register path works on the real chip** (first thing seen after the logic flash, with the old probe firmware still running: `VERSION=0x00010001`; then the new firmware: `VERSION OK`, `CLK_HZ=100000000 OK`).
- **Self-test log** (`docs/phase7a_selftest_log.txt` = excerpt; `scripts/check_selftest.py` on a 45 s capture): **PASS, criteria 1-5**: 164 requests `01 03 00 00 00 01 84 0A` (`len=8 CRC=OK TX`), 164 responses
  `01 03 02 12 34 B5 33` (`len=7 CRC=OK TX`), 32 bad-CRC frames (`... DE AD`, `CRC=BAD`), every TX_DONE `bytes=8/7 flags=none`, 0 frames in the SNIFF phases (PIN_25 pull-up works), no OVERFLOW / `ev_overflow` /
  `stream_errors` / dropped console lines, `drop_count=0`. A first 70 s capture (previous firmware revision) gave 259/259/51 with the same result.
  Request -> response gap (response SOF - request EOF, hardware timestamps in µs): **20.306 … 20.345 ms** with the µs timer (nominal 20 ms + ~0.3 ms firmware latency: draining/formatting the frame's events before the wait starts).
  The first revision used the SDK's 1 ms tick (`UTIL_GetMSec`) and gave 19.78 ms (up to 1 ms early); the firmware now uses `UTIL_GetUSec` for the schedule.
- **Not done:** the optional PIN_25-to-GND jumper test (criterion 5 was checked only as "no `line_low_long` without a jumper"); the **logic-analyzer bench check on PIN_27 / PIN_26** (criterion 6, docs/hw_test.md §5): the owner's analyzer was not
  reported as connected. DE low / TXD idle during power-up, configuration and flashing is therefore **still unverified on the bench**.

### UART0 baud sweep of the DAP-Link COM port (`scripts/baud_sweep.ps1`, OPEN_QUESTIONS E6 of the Phase 5 plan)

200 numbered 64-byte lines per rate, firmware UART0 8N1 FIFO16, PC .NET `SerialPort` on COM17 (ELTIMA virtual ports are not involved):

| Baud | Good lines | Bad | Missing |
|---|---|---|---|
| 230400 / 460800 / 921600 / 1 000 000 / 1 500 000 / 2 000 000 / **3 000 000** | 200 each | 0 | 0 |

**The DAP-Link COM port carried every tested rate up to 3 Mbaud without a single error (one 13 KB burst per rate); the sweep stopped at 3 Mbaud, the maximum was not found.** For the event stream (92 kB/s at 11.5 k events/s)
UART0 at 1 Mbaud (100 kB/s of payload capacity, 10 bit/byte) is too tight, 2 Mbaud (200 kB/s) or 3 Mbaud (300 kB/s) is enough: Phase 7a++/Phase 6 can use 2 Mbaud for the raw event stream. Caveats: a single burst per rate,
no long-run or two-way test, USB host-side buffering of this PC only.
**Finding:** `UART_SetBaudRate()` of the SDK writes only `IBRD` / `FBRD`; as on the PL011 the new divisor is taken only after a write to `LCR_H`. The first sweep run did not change the rate at all until the firmware rewrote
`LCR_H` (`uart0_set_baud()` in `main.c`).
