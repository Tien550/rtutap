# RTUtap

RTUtap is an open-source, FPGA-based Modbus RTU bus analyzer and USB-to-RS485 adapter implemented on the AGM AG32VF303CCT6 microcontroller (32-bit RISC-V CPU tightly coupled with embedded FPGA fabric in an LQFP-48 package) and an external 3.3 V MAX3485 transceiver. It features hardware-timed frame delineation ($t_{1.5}$ and $t_{3.5}$ timers), on-the-fly CRC-16 computation, and microsecond-precision per-byte event timestamps, combining non-intrusive passive bus monitoring with active adapter capabilities and self-test facilities.

---

## 1. What Makes RTUtap Different from Plain USB-RS485 Dongles

Commercial USB-to-RS485 converters are typically simple UART bridges (FTDI, CP2102, CH340) that delegate all packet framing and timing to host operating system drivers, introducing millisecond-level scheduling jitter, operating system buffering, and inter-character gaps. RTUtap implements protocol handling directly in FPGA hardware:

- **Hardware $t_{1.5}$ and $t_{3.5}$ Framing:** Frame boundaries are detected directly on the physical wire using hardware baud timers ($t_{3.5}$ silence detection and $t_{1.5}$ gap-violation detection), conforming strictly to the Modbus Serial Line Specification across all baud rates.
- **Per-Byte Event Timestamps:** A hardware 40-bit microsecond counter records the exact arrival of every character's start bit and the completion of every frame's stop bit, completely immune to host OS latency.
- **Exact Response-Time Measurement:** Response times ($\text{response SOF} - \text{request EOF}$) are computed directly from hardware timestamps down to 1 µs resolution.
- **Bus-Held-Low Diagnostic:** Continuous line-low conditions ($\ge t_{3.5}$) trigger hardware `line_low_long` detection, immediately warning of reversed A/B polarity, shorts, or missing fail-safe bias resistors.
- **Formally Proven Driver Enable (DE) Safety:** In monitor mode, transceiver Driver Enable (DE) is physically locked LOW and TX is held HIGH in FPGA gate logic, formally proven across all possible internal states via Yosys SAT formal verification (`make prove-de`), guaranteeing the sniffer can never disrupt bus traffic.

---

## 2. Architecture & Block Diagram

```text
       Host PC                               AGM AG32VF303CCT6 SoC                           Carrier Board          RS-485 Bus
+--------------------+                 +-------------------------------+                   +---------------+     +---------------+
|                    |                 |  RISC-V CPU Core (100 MHz)    |                   |               |     |               |
|  rtutap CLI / API  |                 |  - TinyUSB CDC (CAFE:4001)    |                   |    MAX3485    |     | Modbus Master |
|  - Frame Assembler | <=== USB CDC == |  - APB Bridge & Event Ring    |                   |  Transceiver  | <== | & Slave Nodes |
|  - Modbus Decoder  |   (Full Speed)  +---------------+---------------+                   |    (3.3 V)    |     | (120 Ω term.) |
|  - CSV/JSONL Export|                                 | APB Window (0x60000000)           |               |     +---------------+
|                    |                 +---------------+---------------+                   |               |
+--------------------+                 |  FPGA Fabric (rtutap_core)    |                   |               |
                                       |  - baud_gen, uart_rx, uart_tx | --- PIN_17 (DI) ->|               |
                                       |  - frame_detector (t1.5/t3.5) | <-- PIN_16 (RO) --|               |
                                       |  - timestamp (40-bit µs)      | --- PIN_18 (DE) ->| DE + /RE tied |
                                       |  - crc16_modbus on-the-fly    |                   +-------+-------+
                                       |  - tx_path & auto_de          |                           |
                                       |  - event_fifo & TX FIFO       |                       [1…5 kΩ]
                                       |  - mode_ctrl (safety gate)    |                           |
                                       +-------------------------------+                          GND
```

---

## 3. Operating Modes & Safety Architecture

Operating modes are selected via physical carrier board pins with internal pull-ups: PIN_21 (`MODE0`) and PIN_22 (`MODE1`), read as `{PIN_22, PIN_21}`:

| Mode | Pins `{22, 21}` | Hardware Action | Safety Guarantee |
|---|---|---|---|
| **SNIFF** | `11` (Default / Open) | Passive monitor: every bus character generates an event word. | DE is forced to 0; TX pin idles high; transmitter disabled. |
| **ADAPTER** | `01` (PIN_22 to GND) | USB-RS485 adapter: transmits host frames with automatic DE. | Transmitter active; echo checked via RO; DE asserted only during transmission. |
| **LOOPBACK** | `10` (PIN_21 to GND) | Internal self-test: TX routes to RX inside FPGA fabric. | Transceiver disabled; DE forced to 0; external TX pin idles high. |
| **SOFTWARE** | `00` (Both grounded) | Mode selected by software `CTRL.mode` register. | Follows safety rules of chosen mode. |

### LOOPBACK Test Modes (jumper PIN_21 to GND; keys are sent over the USB CDC port, or UART0 / COM17, SW2 = key `T`)

| Key | Test | What it does | Result shown |
|---|---|---|---|
| `T` or SW2 | **Self-test** | 10 cycles inside the FPGA: request, response 20 ms later, and every 5th cycle a frame with a wrong CRC; the judge checks bytes, CRC flags, response time (20.3 ms) and the TX-done events. Needs the default bus configuration 9600 8E1 (otherwise `SELFTEST SKIPPED`). | `SELFTEST PASS` / `SELFTEST FAIL ... WRONG: ...` line, and the LED verdict: PASS = 4 LEDs blink 3 times, FAIL = 4 LEDs blink once |
| `F` | **Fault injection** | The same self-test, but the wrong-CRC frame is sent with a VALID CRC. The judge must report FAIL: it proves the whole verdict path (judge, log, LEDs), not only the display. | `SELFTEST FAULT INJECTION` line, then `SELFTEST FAIL`, 4 LEDs blink once |
| `L` | **LED test** | 11 steps of 3 s drive PIN_25 … PIN_28 through all patterns (the pin levels are printed); checks LED polarity and order on a new board. | `LEDTEST step NN: PIN_25=H ...` lines |

`?` prints the status (mode, bus configuration, counters) in every mode. On the UART0-as-data-port build (`pio run -e debug_uart0`) there are two more service keys: `B` (DAP-Link baud sweep) and `D` (DAP-Link COM bridge check). Details and the hardware results: [`docs/hw_test.md`](docs/hw_test.md) §6, §7.8; the LED test: `docs/ag32/BOARD.md`.

### LED Indication (PIN_25 … PIN_28, active-low, driven by the firmware)

| LED | Pin | Meaning |
|---|---|---|
| LED0 | PIN_25 | SNIFF mode applied |
| LED1 | PIN_26 | ADAPTER mode applied (dark for 300 ms after a dropped frame, 100 ms after a back-pressure episode; blinks at 5 Hz while the host's line coding is refused) |
| LED2 | PIN_27 | LOOPBACK mode applied |
| LED3 | PIN_28 | Frame / activity (40 ms pulse per frame) |

**LOOPBACK self-test verdict (no PC needed; started by `T` or SW2):** PASS = all four LEDs blink together 3 times (400 ms on / 400 ms off), FAIL = all four LEDs blink together ONCE; then the normal mode display resumes in both cases. The verdict is the judge's own result (`rt_st_result`), nothing else sets it. Service key `F` runs a real self-test with an injected fault (the wrong-CRC frame is sent with a valid CRC), which must end in FAIL: it checks the whole verdict path.

### Safety Rules
1. **Hardware-Enforced Pin Gating:** `rs485_de = de_core & (mode_eff == ADAPTER)` and `rs485_txd = tx_txd | (mode_eff != ADAPTER)`. Formally verified for all possible states by `make prove-de`.
2. **Slow In, Fast Out:** Entering ADAPTER requires 20 ms debounced pin stability; leaving ADAPTER releases DE immediately at the next character boundary.
3. **Mandatory 1 kΩ .. 5 kΩ DE Pull-Down Resistor:** AG32 pins sit at their internal pull-ups ($30\dots 50\text{ k}\Omega$) during power-up, chip reset, and before FPGA bitstream load; without a pull-down DE was HIGH for $\approx 1.64\text{ s}$ around a reset (measured: $\approx 1\text{ s}$ reset hold + $\approx 0.63\text{ s}$ boot / configuration). A $5\text{ k}\Omega$ pull-down (bench value) from PIN_18 (DE) to GND holds DE to $\le 0.47\text{ V}$ (calculated worst case with a $30\text{ k}\Omega$ internal pull-up; below MAX3485 $V_{IL} \le 0.8\text{ V}$; $10\text{ k}\Omega$ would give 0.83 V and is NOT enough), preventing bus disruption during resets (`docs/hw_test.md` §6.1).

---

## 4. Measured Results Summary

All figures are cited from project documentation and Saleae logic analyzer captures (16 MS/s). The complete evidence table is cataloged in [`docs/results.md`](docs/results.md).

| Metric | Measured Value | Requirement / Target | Source Document & Section |
|---|---|---|---|
| **FPGA Logic (LUT4)** | **1449 / 2112 (68.6 %)** | $\le 1478$ (70.0 % sign-off gate) | `docs/synth_native.md` §Phase 7c |
| **FPGA Registers (FF)** | **988 / 2112 (46.8 %)** | 2112 maximum | `docs/synth_native.md` §Phase 7c |
| **FPGA Block RAM** | **3 / 4 M9K (75.0 %)** | 4 max (1 TX + 2 Event FIFO) | `docs/synth_native.md` §Phase 7c |
| **Post-Routing Clock $F_{\max}$** | **106.7 … 114.0 MHz** | $\ge 105.0\text{ MHz}$ across 3 seeds | `docs/synth_native.md` §Phase 7c |
| **Firmware Flash / RAM** | **67.0 kB (25.5 %) / 27.7 kB (21.2 %)** | 256 kB Flash / 128 kB SRAM | `docs/usb_link.md` (build of 2026-10-26: 66,956 B flash of 262,144, 27,736 B RAM of 131,072) |
| **DE Lead Timing (9600 baud)** | **6.8 … 13.0 µs** | 1 tick16 nominal (6.5 µs) | `docs/hw_test.md` §7.2 (`2026-10-26_usb_adapter_qmodmaster.csv`) |
| **DE Tail Timing (9600 baud)** | **6.6 … 6.7 µs** | 1 tick16 nominal (6.5 µs) | `docs/hw_test.md` §7.2 (`2026-10-26_usb_adapter_qmodmaster.csv`) |
| **DE Lead / Tail (115200 baud)** | **0.8 … 0.9 µs / 0.57 … 0.58 µs** | 1 tick16 nominal (0.54 µs) | `docs/hw_test.md` §7.2 (`2026-10-26_usb_linecoding.csv`) |
| **Character Pitch (9600 8E1)** | **1152 … 1153 µs** | 11 bits + 1 tick16 (1152.3 µs) | `docs/hw_test.md` §6.2 (`2026-10-26_adapter_fixed.csv`) |
| **Reset DE level with 5 kΩ** | **DE digital LOW for the whole 1.98 s reset window (0.0 µs high)** | $\le 0.47\text{ V}$ (calculated; no analog measurement) | `docs/hw_test.md` §6.1 (`2026-10-26_adapter_reset_5k.csv`) |
| **Verified Frame Sizes** | **8, 15, 25, 64, 100, 128, 256 bytes** | Continuous DE; 295.0 ms for 256B | `docs/hw_test.md` §7.5 (`2026-10-26_usb_soak_slice.csv`) |
| **ADAPTER Soak (UART)** | **300 / 300 frames (0 dropped)** | 300 requests @ 250 ms period | `docs/hw_test.md` §6.3 |
| **Loss-Free Stress Rate** | **$\ge 17\text{ ms}$ (UART) / $\ge 9\text{ ms}$ (USB)** | Merges below wire frame time | `docs/hw_test.md` §6.3, §7.2 |
| **LOOPBACK Self-Test** | **PASS: 10 cycles, 22 frames, 20.3 ms rsp** | $20.299\dots 20.345\text{ ms}$ response | `docs/hw_test.md` §7 (`usb_bench.py loopback-check`) |

---

## 5. Verification Approach

RTUtap enforces a multi-tiered verification methodology across hardware, firmware, and host software:

1. **Formal SAT Verification (`make prove-de`):**
   - Yosys formal verification (`sat -seq 1 -prove`) formally proves property **P1** (DE locked to 0 and TX held at 1 in all non-ADAPTER modes across all possible flop states) and property **P2** (mode state machine safety).
2. **Exhaustive Mutation Testing (100 % Kill Rate):**
   - **591 out of 591 mutants caught** across the 12 RTL modules (491 mutants), the AG32 platform wrapper (34 mutants) and the firmware USB-link logic (66 mutants); verified by a complete `make test-full` / `make mutate` run on 2026-10-26.
   - Module breakdown: `baud_gen` (5/5), `uart_rx` (13/13), `uart_tx` (10/10), `crc16_modbus` (20/20), `timestamp` (21/21), `auto_de` (25/25), `tx_path` (83/83), `frame_detector` (101/101), `event_fifo` (42/42), `regs` (74/74), `mode_ctrl` (45/45), `rtutap_core` (52/52), platform wrapper `rtutap_platform_ip.v` (34/34), and `rtutap_usb.c` (66/66).
3. **Unit & Integration Test Suites:**
   - **RTL:** 204 tests in `make test-full` (plus 16 mutation-test functions) using cocotb, Verilator, and Icarus Verilog covering clock/baud variations, error injections, and volume transactions.
   - **Host Tool:** 56 unit tests in `pytest host/tests` covering Modbus decoding, CRC-16, COBS framing, CLI, and auto-reconnect.
   - **ESP32 Simulator:** 12 C++ unit tests in `tools/esp32_modbus_slave/test` verifying slave responses, fault injection, and generator frames.
4. **Physical Bench Verification:**
   - 7 Saleae logic analyzer datasets (16 MS/s) in `docs/bench/` verifying DE pulses, lead/tail, character pitch, line coding walk, and reset safety.

---

## 6. Quick Start

### Prerequisites
- **Simulation & Lint (Linux / WSL2):** OSS CAD Suite (Yosys, Verilator, Icarus Verilog), Python $\ge 3.10$.
- **Firmware & FPGA Build:** PlatformIO with AGM AG32 support.
- **Host Tool:** Python $\ge 3.10$ with `pip`.

### Building and Testing RTL
```bash
# Verify toolchain, run lint, and check SAT safety proof:
make lint
make prove-de

# Run fast everyday test set:
make test
```

### Building & Flashing Target Firmware
```bash
# Build USB CDC firmware and native FPGA bitstream:
pio run -d platform/ag32/rtutap_sniff -e debug      # or: .\platform\ag32\rtutap_sniff\build.ps1 -Logic (-Flash writes the board; see the ag32-build-flash skill)
```

### Hardware Carrier Wiring
| Signal | AG32 Pin | Transceiver Pin | Requirement / Notes |
|---|---|---|---|
| **RO (RX)** | **PIN_16** | MAX3485 `RO` | 3.3 V logic level from transceiver receiver output |
| **DI (TX)** | **PIN_17** | MAX3485 `DI` | 3.3 V logic level to transceiver driver input |
| **DE (Enable)** | **PIN_18** | MAX3485 `DE` + `/RE` | **Mandatory pull-down to GND, 1 kΩ … 5 kΩ (5 kΩ tested on the bench)** |
| **MODE0** | **PIN_21** | Jumper / Switch to GND | Mode bit 0 (open = 1, grounded = 0) |
| **MODE1** | **PIN_22** | Jumper / Switch to GND | Mode bit 1 (open = 1, grounded = 0) |
| **Power** | **3.3 V Rail** | MAX3485 `VCC` | **Do NOT connect 5 V: AG32 I/O max is 3.6 V** |

### Host Tool Usage (`rtutap`)
```bash
# 1. Install host tool in editable mode:
pip install -e "host[test]"

# 2. Detect connected serial ports and RTUtap device (VID:PID CAFE:4001):
rtutap ports

# 3. Live sniff on USB CDC port COM21 (or UART0 COM17):
rtutap sniff --port COM21 --bus-baud 9600 --bus-parity E --csv capture.csv --jsonl capture.jsonl

# 4. Send Modbus request in ADAPTER mode and decode response:
rtutap send --port COM21 --baud 9600 --parity E --slave 1 --fc 03 --addr 0 --count 2

# 5. Offline replay of captured log or simulation dump:
rtutap replay capture.csv

# 6. Decode a logic-analyzer CSV (Saleae export) into frames with DE lead / tail and character pitch:
rtutap analyze docs/bench/2026-10-26_usb_adapter_qmodmaster.csv --tx 0 --de 1 --baud 9600 --parity E --stop 1
```

Further reading: [`docs/reproduce.md`](docs/reproduce.md) (how to reproduce every headline number), [`docs/modbus_timing.md`](docs/modbus_timing.md) (t1.5 / t3.5, DE lead / tail, response time), [`docs/troubleshooting.md`](docs/troubleshooting.md), and [`examples/`](examples/) (small sample captures).

---

## 7. Repository Layout

```text
rtutap/
├── rtl/                        # Synthesizable Verilog-2005 modules (rtutap_core)
├── tb/                         # Cocotb testbenches, simulation runners, bus model
├── platform/ag32/              # APB wrapper, firmware (TinyUSB CDC), pin constraints
├── host/                       # Python host package (rtutap), CLI, decoders, tests
├── tools/esp32_modbus_slave/   # ESP32 Modbus RTU slave simulator with fault injection
├── examples/                   # Small sample captures for the host tool (see examples/README.md)
├── docs/                       # Specifications, register maps, hardware logs, results
│   ├── SPEC.md                 # Project specification v1.1
│   ├── results.md              # Detailed experimental evidence and measurement catalog
│   ├── reproduce.md            # Commands that reproduce each headline number
│   ├── modbus_timing.md        # Modbus RTU timing, DE lead / tail, response time
│   ├── troubleshooting.md      # Symptoms, causes, fixes
│   ├── host_tool.md            # Host tool installation and CLI guide
│   ├── esp32_slave.md          # ESP32 slave wiring, commands, and scenarios
│   └── bench/                  # Logic analyzer CSV captures and timing analyses
├── scripts/                    # Helper scripts for analysis and bench testing
├── Makefile                    # Simulation, lint, SAT proof, and test entry points
└── .github/workflows/ci.yml    # Continuous Integration pipeline
```

---

## 8. Hardware Verification Status

- **Verified on Real AG32 Hardware:**
  - Native FPGA synthesis and timing sign-off ($F_{\max} \ge 105.0\text{ MHz}$).
  - Native USB CDC full-speed enumeration (VID:PID `CAFE:4001`) with 128-bit flash unique ID serial string (`313550411634383851A4CD007883024C`).
  - Logic analyzer verification of DE lead/tail, character pitch, frame lengths from $8\dots 256$ bytes, and zero inter-character gaps.
  - Reset window DE suppression verified (DE digital LOW through NRST with the 5 kΩ pull-down; logic analyzer, no analog voltage measured).
  - Physical mode switches (20 ms debounce, fast character-boundary exit).
  - Internal LOOPBACK self-test execution over both UART0 and USB CDC.
  - Live SNIFF decode of an ESP32 traffic generator over a direct TTL connection: 133 / 133 frames identical byte for byte (`docs/hw_test.md` §7.6); ADAPTER over USB 1-hour soak, 16,023 frames, counters exact (§7.5).
  - Line-coding walk across supported rates and clean rejection of unsupported modes.
  - Unplug/replug and board reset survival: the COM port returns with the same number, and `rtutap sniff` reconnects by itself and resumes decoding (USB1 unplugged ~5 s with the ESP32 generator running, 2026-10-26; the NRST case is not repeated with the host tool).
- **NOT Yet Verified on Real Hardware:**
  - **Live multi-drop RS-485 bus with attached MAX3485 transceiver and physical slave nodes:** Bench verification to date has been conducted on digital pins using a Saleae-format logic analyzer (CSV export; analyzer model not recorded) and direct TTL slave simulation; physical testing on a differential cable with multiple commercial PLC/slave devices is pending transceiver module arrival.
  - **MAX3485 hardware propagation delay:** Verification of transceiver enable/disable times ($t_{ZH} \le 90\text{ ns}$) against wire distortion at 115200 baud on a loaded cable.

---

## License

This project is licensed under the MIT License - see the LICENSE file for details.
