# RTUtap Measured Results & Verification Evidence

This document compiles all experimental measurements, hardware captures, synthesis results, formal proofs, and test totals for RTUtap. Every number in this document is sourced directly from checked-in test logs, synthesis reports, firmware diagnostics, or logic analyzer captures in `docs/bench/`.

---

## 1. FPGA Synthesis & Resource Utilization

Native synthesis and place-and-route using Yosys and AGM Supra on target device **AGRV2KL48** (LQFP-48 package, AGM AG32VF303CCT6 microcontroller with embedded FPGA fabric). 

- **Primary Source:** [`docs/synth_native.md`](synth_native.md) §Phase 7c
- **Constraint:** `bus_clock` constrained to **100.0 MHz**
- **Hardware Gates:** LUT4 $\le 70\%$ (1478 LUT4), post-routing $F_{\max} \ge 105.0\text{ MHz}$ across 3 seeds

| Resource | Used | Available | Utilization | Margin to Gate | Source |
|---|---|---|---|---|---|
| **LUT4** | **1449** | 2112 | **68.6 %** | 29 LUT4 (gate $\le 1478$) | `docs/synth_native.md` §Phase 7c |
| **Flip-Flops (Registers)** | **988** | 2112 | **46.8 %** | 1124 FF free | `docs/synth_native.md` §Phase 7c |
| **Block RAM (M9K)** | **3** | 4 | **75.0 %** | 1 M9K free | `docs/synth_native.md` §Phase 7c, `docs/SPEC.md` §6.5 |

### Post-Routing $F_{\max}$ Across Seeds

Measured post-routing on the complete Phase 7c design including platform wrapper, AHB/APB bridge, `rtutap_core`, mode debounce, LED registers, and `USB0 device` hard macro clocking:

| Seed | Post-Routing $F_{\max}$ | Slack @ 100 MHz | Gate Requirement | Source |
|---|---|---|---|---|
| **666** (default flow) | **107.7 MHz** | +0.71 ns | Pass ($\ge 100.0\text{ MHz}$) | `docs/synth_native.md` §Phase 7c |
| **1** | **106.7 MHz** | +0.63 ns | Pass ($\ge 105.0\text{ MHz}$ min gate) | `docs/synth_native.md` §Phase 7c |
| **2** | **114.0 MHz** | +1.23 ns | Pass ($\ge 100.0\text{ MHz}$) | `docs/synth_native.md` §Phase 7c |

- **Minimum $F_{\max}$:** **106.7 MHz** (exceeds $105.0\text{ MHz}$ sign-off gate by 1.7 MHz).

### Module Resource Breakdown (Native Supra Packing)

- **Source:** [`docs/synth_native.md`](synth_native.md) §Results, §Phase 5

| Module / Block | LUT4 | FF | M9K Blocks | Function |
|---|---|---|---|---|
| `baud_gen` + `uart_rx` | 73 | 51 | 0 | 16× oversampled UART receiver with glitch filter |
| `timestamp` | 106 | 63 | 0 | 40-bit µs counter with rollover event generator |
| `frame_detector` | 437 | 206 | 0 | Hardware $t_{1.5}/t_{3.5}$ timers, on-the-fly CRC-16 |
| `tx_path` + `auto_de` | 399 | 220 | 1 | 256×8 TX FIFO, CRC-16 appender, automatic DE gate |
| `event_fifo` | 165 | 122 | 2 | 256×64 event FIFO with overflow markers |
| `regs` + `mode_ctrl` | 185 | 230 | 0 | Register file, switch debounce, safety gating |
| Bridge + platform wrapper | 84 | 96 | 0 | AHB/APB interface, reset synchronizers, pin muxing |

---

## 2. Firmware Memory Footprint

Compiled with GCC for RISC-V (`rv32imafc`, PlatformIO environment `debug` of `platform/ag32/rtutap_sniff`).

- **Primary Source:** [`docs/usb_link.md`](usb_link.md); build of 2026-10-26 after the bus-config banner change (`pio run`: Flash 66,956 B of 262,144, RAM 27,736 B of 131,072; the 66.1 kB / 27.6 kB of `phase7c_usb_plan.md` §Implementation were the build before it)

| Memory Region | Used | Total Capacity | Utilization | Notes |
|---|---|---|---|---|
| **Flash** | **67.0 kB** | 256 kB | **25.5 %** | Sits below FPGA bitstream at `0x80027000` (156 kB) |
| **SRAM** | **27.7 kB** | 128 kB | **21.2 %** | Includes TinyUSB (2 KB + 2 KB CDC FIFOs, endpoint buffers), the 8 KB console ring and the 8 x 256-byte ADAPTER frame queue (event FIFO and TX FIFO are FPGA block RAM, not CPU SRAM) |

---

## 3. Hardware Timing & Logic Analyzer Measurements

Measurements taken on real AGM AG32 hardware using a logic analyzer (Saleae CSV export, **16 MS/s**; model not recorded).

- **Primary Sources:** [`docs/hw_test.md`](hw_test.md) §6.1, §6.2, §7.2, §7.5; captures in [`docs/bench/`](bench/)

### 3.1 Driver Enable (DE) Lead & Tail Timing

| Parameter | Baud Rate | Configured Value | Measured Window | Specification / Notes | Source File & Capture |
|---|---|---|---|---|---|
| **DE Lead** | 9600 | 1 tick16 (6.5 µs) | **6.8 … 13.0 µs** | 1 tick16 + pin synchronization / jitter | `docs/hw_test.md` §7.2; `2026-10-26_usb_adapter_qmodmaster.csv` |
| **DE Tail** | 9600 | 1 tick16 (6.5 µs) | **6.6 … 6.7 µs** | Driver remains asserted through stop bit | `docs/hw_test.md` §7.2; `2026-10-26_usb_adapter_qmodmaster.csv` |
| **DE Lead** | 115200 | 1 tick16 (0.54 µs) | **0.8 … 0.9 µs** | 1.5 … 1.6 tick16 (the 9600 baud steps of the same walk: 6.8 … 12.4 µs = 1.0 … 1.9 tick16) | `docs/hw_test.md` §7.2; `2026-10-26_usb_linecoding.csv` |
| **DE Tail** | 115200 | 1 tick16 (0.54 µs) | **0.57 … 0.58 µs** | 1.0 … 1.1 tick16 at 115200 baud | `docs/hw_test.md` §7.2; `2026-10-26_usb_linecoding.csv` |
| **Character Pitch** | 9600 8E1 | 11.0 bits + 1 tick16 | **1152 … 1153 µs** | Exactly 11 bits (1145.8 µs) + 1 tick16 (6.5 µs) | `docs/hw_test.md` §6.2, §7.5; `2026-10-26_adapter_fixed.csv` |
| **Character Pitch** | 115200 8N1 | 10.0 bits nominal | **10.06 bits** | Verified on logic analyzer | `docs/hw_test.md` §7.2; `2026-10-26_usb_linecoding.csv` |
| **Character Pitch** | 115200 8O1 | 11.0 bits nominal | **11.06 bits** | Verified on logic analyzer | `docs/hw_test.md` §7.2; `2026-10-26_usb_linecoding.csv` |

### 3.2 Hardware Reset Safety & DE Pull-Down Behavior

- **Measured Phenomenon:** During chip reset and until the FPGA is configured, every AG32 pin sits at its internal pull-up (measured: DE HIGH for $\approx 1.64\text{ s}$ around a reset = $\approx 1\text{ s}$ hold + $\approx 0.63\text{ s}$ boot / configuration), pull-ups ($30\dots 50\text{ k}\Omega$). Without an external pull-down DE is HIGH for that whole time (digital capture; no voltage was measured). A $10\text{ k}\Omega$ pull-down would only reach $\approx 0.83\text{ V}$ (calculated), above the MAX3485 $V_{IL} \le 0.8\text{ V}$.
- **Mitigation:** Mandatory external $1\text{ k}\Omega \dots 5\text{ k}\Omega$ pull-down from PIN_18 (DE) to GND holds DE $\le 0.47\text{ V}$ (calculated worst case for $5\text{ k}\Omega$ with a $30\text{ k}\Omega$ internal pull-up; the capture only shows the digital level LOW).

| Condition | Pull-Down | Reset Window Duration | Longest DE High Pulse in Reset | Bus Impact | Source File & Capture |
|---|---|---|---|---|---|
| **NRST Held** | None | 1.64 s | **1.64 s (631 ms pulse post-boot)** | Bus jammed by floating DE | `docs/hw_test.md` §6.1; `2026-10-26_adapter_reset_nopulldown.csv` |
| **NRST Held** | **5.0 kΩ** | 1.98 s (22.17 … 24.15 s) | **0.0 µs (flat LOW)** | **Safe: zero bus glitches** | `docs/hw_test.md` §6.1; `2026-10-26_adapter_reset_5k.csv` |

### 3.3 Verified Frame Lengths on Hardware

Continuous DE assertion without mid-frame dropouts verified on Saleae analyzer across all tested frame lengths:

| Frame Length | Mode / Tool | Number of DE Pulses | Total DE High Duration | Errors / Dropouts | Source File & Capture |
|---|---|---|---|---|---|
| **8 bytes** | QModMaster (FC 03) | 36 pulses | 9.23 ms each | 0 errors | `docs/hw_test.md` §7.2; `2026-10-26_usb_adapter_qmodmaster.csv` |
| **15 bytes** | QModMaster (FC 16) | 13 pulses | 17.3 ms each | 0 errors | `docs/hw_test.md` §7.2; `2026-10-26_usb_adapter_qmodmaster.csv` |
| **25 bytes** | Soak generator | 5 pulses | 28.8 ms each | 0 errors | `docs/hw_test.md` §7.5; `2026-10-26_usb_soak_slice.csv` |
| **64 bytes** | Soak generator | 6 pulses | 73.7 ms each | 0 errors | `docs/hw_test.md` §7.5; `2026-10-26_usb_soak_slice.csv` |
| **100 bytes** | Soak generator | 6 pulses | 115.2 ms each | 0 errors | `docs/hw_test.md` §7.5; `2026-10-26_usb_soak_slice.csv` |
| **128 bytes** | Soak generator | 7 pulses | 147.5 ms each | 0 errors | `docs/hw_test.md` §7.5; `2026-10-26_usb_soak_slice.csv` |
| **256 bytes** | Soak generator | 5 pulses | **295.0 ms** each | 0 errors | `docs/hw_test.md` §7.5; `2026-10-26_usb_soak_slice.csv` |

---

## 4. Throughput, Soak & Stress Benchmarks

### 4.1 ADAPTER Mode Soak Testing (UART0 Link)

- **Source:** [`docs/hw_test.md`](hw_test.md) §6.3
- **Test:** 300 requests of 8 bytes transmitted at 250 ms period (75.0 s runtime) with no attached slave.
- **Diagnostics:** Read directly from hardware registers via SWD debugger (`scripts/read_diag.ps1`).

| Diagnostic Counter | Value | Expected | Verdict |
|---|---|---|---|
| `pc_frames` (received from host) | 300 | 300 | PASS |
| `frames_tx` (queued to FPGA) | 300 | 300 | PASS |
| `tx_done` (completed on wire) | 300 | 300 | PASS |
| `frames_dropped` | **0** | 0 | PASS |
| `bytes_dropped` | **0** | 0 | PASS |
| `tx_done_bad` | **0** | 0 | PASS |
| UART errors (parity, framing, overrun) | **0** | 0 | PASS |
| Status errors (`tx_overflow`, `ev_overflow`) | **0** | 0 | PASS |

### 4.2 ADAPTER Stress & Request Frequency Limits

- **Sources:** [`docs/hw_test.md`](hw_test.md) §6.3 (UART), §7.2 (USB CDC)

#### UART Link Stress Results (100 frames of 8 bytes per step @ 9600 baud)
- **Period $\ge 17\text{ ms}$:** 200 / 200 frames seen, 200 / 200 on bus, **0 dropped**.
- **Period 16 ms:** 194 frames seen (6 merged), 0 dropped.
- **Period 15 ms:** 183 seen, 181 on bus, 2 dropped.
- **Theoretical Merge Limit:** 8 bytes transmission ($8 \times 1.146\text{ ms} = 9.17\text{ ms}$) + $t_{3.5}$ ($4.01\text{ ms}$) = **13.18 ms**. Closer requests have $< t_{3.5}$ silence and are legally merged under Modbus RTU rules.

#### USB CDC Stress Results (`usb_bench.py adapter-stress`, 100 frames of 8 bytes per step @ 9600 baud)

| Step Period (ms) | Frames Sent | Frames on Bus | Back-Pressure Stalls (`uf_stalls`) | Bytes Delivered | Frames Dropped |
|---|---|---|---|---|---|
| **50 ms** | 100 | 100 | 0 | 800 / 800 | 0 |
| **20 ms** | 100 | 100 | 0 | 800 / 800 | 0 |
| **12 ms** | 100 | 100 | 0 | 800 / 800 | 0 |
| **10 ms** | 100 | 100 | 0 | 800 / 800 | 0 |
| **9.5 ms** | 100 | 100 | 0 | 800 / 800 | 0 |
| **9.0 ms** | 100 | 100 | 0 | 800 / 800 | 0 |
| **8.0 ms** | 100 | 92 (8 merged) | 21 | 800 / 800 | 0 |
| **5.0 ms** | 100 | 44 (56 merged) | 24 | 800 / 800 | 0 |
| **0.0 ms** (back-to-back) | 100 | 4 (96 merged) | 0 | 800 / 800 | 0 |

- **Conclusion:** Over native USB CDC, **zero bytes and zero frames are ever dropped**. When host write rate exceeds wire capacity ($< 9.2\text{ ms}$ per 8-byte frame), frames queue safely in the USB FIFO and merge into larger contiguous transactions.

### 4.3 Line-Coding Negotiation Walk

- **Source:** [`docs/hw_test.md`](hw_test.md) §7.2; capture [`docs/bench/2026-10-26_usb_linecoding.csv`](bench/2026-10-26_usb_linecoding.csv)

| Step | Requested Configuration | Supported | Hardware Action | Analyzer Verification |
|---|---|---|---|---|
| 1 | 9600 baud, 8 data bits, Even parity, 1 stop bit | Yes | Configures FPGA line registers | DE pulse decoded: `01 03 00 00 00 01 84 0A` |
| 2 | 19200 baud, 8 data bits, None parity, 2 stop bits | Yes | Configures FPGA line registers | DE pulse decoded: `01 03 00 00 00 01 84 0A` |
| 3 | 115200 baud, 8 data bits, Odd parity, 1 stop bit | Yes | Configures FPGA line registers | DE pulse decoded: `01 03 00 00 00 01 84 0A` |
| 4 | 9600 baud, 8 data bits, Even parity, 1 stop bit | Yes | Configures FPGA line registers | DE pulse decoded: `01 03 00 00 00 01 84 0A` |
| 5 | **300 baud** (out of supported range $1200\dots 115200$) | **No** | **Rejected**: line unchanged | **0 bytes on wire; no DE pulse** |
| 6 | **9600 baud, 1.5 stop bits** (unsupported framing) | **No** | **Rejected**: line unchanged | **0 bytes on wire; no DE pulse** |
| 7 | 115200 baud, 8 data bits, None parity, 1 stop bit | Yes | Configures FPGA line registers | DE pulse decoded: `01 03 00 00 00 01 84 0A` |
| 8 | 9600 baud, 8 data bits, Even parity, 1 stop bit | Yes | Configures FPGA line registers | DE pulse decoded: `01 03 00 00 00 01 84 0A` |

---

## 5. Formal Verification & Safety Proofs

### 5.1 Yosys SAT Formal Safety Proof (`make prove-de`)

- **Tool:** Yosys formal verification suite (`sat -seq 1 -prove`)
- **Primary Source:** [`docs/mode_ctrl.md`](mode_ctrl.md) §Pin safety; [`docs/tx_path.md`](tx_path.md) §Bus safety

| Property | Proof Command | Statement Proven Across All Flop States | Non-Vacuity Check | Verdict |
|---|---|---|---|---|
| **P1: Pin Gating** | `prove_de.sh core` | For every internal state, if `mode_eff != ADAPTER` or `run == 0`: **`rs485_de == 0` AND `rs485_txd == 1`** | When `mode_eff == ADAPTER` and `run == 1`, DE can be 1 and TXD can be 0 | **PROVEN** |
| **P2: Mode State Machine** | `prove_de.sh mode` | ADAPTER mode cannot be entered unless debounced switch inputs or validated `CTRL.mode` command select ADAPTER | Switching states are reachable | **PROVEN** |

---

## 6. Test Suite & Mutation Testing Totals

### 6.1 Mutation Testing Coverage (100 % Kill Rate)

Every design module was subjected to intentional single-point RTL/C source damage (inverted branches, incorrect polynomials, altered bit shifts, off-by-one constants). A mutant is only scored as caught if unit tests fail (compilation failures do not count).

- **Primary Sources:** [`docs/uart.md`](uart.md), [`docs/crc16.md`](crc16.md), [`docs/timestamp.md`](timestamp.md), [`docs/auto_de.md`](auto_de.md), [`docs/tx_path.md`](tx_path.md), [`docs/frame_detector.md`](frame_detector.md), [`docs/event_fifo.md`](event_fifo.md), [`docs/registers.md`](registers.md), [`docs/mode_ctrl.md`](mode_ctrl.md), [`docs/rtutap_core.md`](rtutap_core.md), [`docs/usb_link.md`](usb_link.md)

| Target Domain | Module | Mutants Evaluated | Mutants Caught | Kill Rate | Primary Source |
|---|---|---|---|---|---|
| **FPGA RTL** | `baud_gen` | 5 | 5 | 100.0 % | `docs/uart.md` §60 |
| **FPGA RTL** | `uart_rx` | 13 | 13 | 100.0 % | `docs/uart.md` §99 |
| **FPGA RTL** | `uart_tx` | 10 | 10 | 100.0 % | `docs/uart.md` §60 |
| **FPGA RTL** | `crc16_modbus` | 20 | 20 | 100.0 % | `docs/crc16.md` §42 |
| **FPGA RTL** | `timestamp` | 21 | 21 | 100.0 % | `docs/timestamp.md` §77 |
| **FPGA RTL** | `auto_de` | 25 | 25 | 100.0 % | `docs/auto_de.md` §71 |
| **FPGA RTL** | `tx_path` | 83 | 83 | 100.0 % | `docs/tx_path.md` §134 |
| **FPGA RTL** | `frame_detector` | 101 | 101 | 100.0 % | `docs/frame_detector.md` (mutant table) |
| **FPGA RTL** | `event_fifo` | 42 | 42 | 100.0 % | `docs/event_fifo.md` §45 |
| **FPGA RTL** | `regs` | 74 | 74 | 100.0 % | `docs/registers.md` §77 |
| **FPGA RTL** | `mode_ctrl` | 45 | 45 | 100.0 % | `docs/mode_ctrl.md` §51 |
| **FPGA RTL** | `rtutap_core` | 52 | 52 | 100.0 % | `docs/rtutap_core.md` §62 |
| **Firmware** | `rtutap_usb.c` | 66 | 66 | 100.0 % | `docs/usb_link.md` §45 |
| **Platform wrapper** | `rtutap_platform_ip.v` | 34 | 34 | 100.0 % | `docs/phase7a_plan.md`, `tb/platform/test_platform.py` (`MUTANTS`) |
| **Total** | **12 RTL modules (491) + platform wrapper (34) + firmware (66)** | **591** | **591** | **100.0 %** | Composite total; complete run of 2026-10-26 (`make test-full`, then the two runner timeouts re-run: `baud_gen` 5/5, `tx_path` 83/83) |

### 6.2 Test Suite Execution Summary

| Test Suite | Environment / Framework | Test Count | Status | Scope |
|---|---|---|---|---|
| **RTL Verification** | WSL2 / cocotb + Verilator + Icarus | 204 tests (`make test-full`) + 16 mutation-test functions | **All Pass** | Clock/baud matrix, volume runs, error injection |
| **Formal Safety** | WSL2 / Yosys SAT solver | 11 proven statements + 3 non-vacuity checks in 3 proof scripts (`make prove-de`: tx_path 3, core 7, mode 1) | **PROVEN** | DE pin force-low and mode state machine |
| **Firmware USB** | Python 3 + gcc (ASan / UBSan) C harness | 6 test groups in `test_usb.py` (framer, line coding, `@CFG`, command parser, identity / flash-UID guard, baud divisor) | **All Pass** | `@CFG` parser, line coding, descriptor rules |
| **Host Tool** | Windows & Linux / `pytest host/tests` | 56 unit tests | **All Pass** | CRC vectors, COBS, event words, pairing, CLI, reconnect |
| **ESP32 Simulator** | WSL2 / standalone C++ test runner | 12 unit tests (`test_modbus_core`) | **All Pass** | Modbus slave core, fault engine, traffic generator |

---

## 7. Hardware & Board Level Verification Status

### 7.1 What is Fully Verified on Physical Hardware
1. **AG32VF303CCT6 Microcontroller & FPGA Fabric:** Bitstream programming, clock tree generation ($100\text{ MHz}$ core, $60\text{ MHz}$ USB), AHB-to-APB bridge transactions.
2. **Native USB CDC (Phase 7c):** Full-speed enumeration, serial string read from 128-bit factory flash unique ID (`313550411634383851A4CD007883024C`), the COM port returns with the same number after unplug/replug and reset; `rtutap sniff --port COM21 --bus-baud 9600 --bus-parity E --bus-stop 1` (ESP32 generator running) reconnected by itself after USB1 was unplugged for ~5 s and resumed decoding without restarting the command (owner bench, 2026-10-26).
3. **Logic Analyzer Waveform Accuracy:** DE lead and tail timing, character pitch, back-to-back transmission without $t_{1.5}$ gaps across $8\dots 256$ byte frames.
4. **Mandatory 5 kΩ DE Pull-Down Resistor:** Elimination of reset glitches: DE stays digital LOW through the NRST window (logic analyzer; no analog voltage was measured).
5. **Physical Mode Switches:** 20 ms debounce, fast-out character-boundary release, hardware-enforced DE low outside ADAPTER.
6. **LOOPBACK Self-Test:** Execution and pass verdict over UART0 and USB CDC.
7. **Live SNIFF decode (TTL, ESP32 traffic generator wired to PIN_16, 2026-10-26):** 133 frames emitted = 133 decoded, identical byte for byte and in order, CRC=BAD exactly on the 12 deliberately corrupt frames, 60 request / response pairs with `rsp` 9.78 … 10.85 ms (measured from the request END; the generator starts the response 20 ms after the request START), no spurious frame; `--bus-baud 19200 --bus-parity N --bus-stop 2` round trip 56 / 56 (`docs/hw_test.md` §7.6).
8. **ADAPTER over USB, 1-hour soak (2026-10-26):** 16,023 random-size frames (8 … 256 bytes, every 10th written byte by byte), 1,556,726 bytes; firmware counters exact, 0 dropped, 0 discarded, 0 bad TX-done (`docs/hw_test.md` §7.5).

### 7.2 What is NOT Yet Verified on Physical Hardware
1. **Differential RS-485 Transceiver & Live Bus:** Testing has been conducted via Saleae logic analyzer on digital pins (RO, DI, DE) and direct TTL connections; operation on a multi-drop physical cable with MAX3485 transceiver modules and third-party PLC/slave hardware is pending transceiver delivery.
2. **MAX3485 Hardware Propagation Times:** Physical verification of transceiver driver enable propagation time ($t_{ZH} \le 90\text{ ns}$ from datasheet) against bus bit distortion at 115200 baud.
3. **Host-tool reconnect across a board reset (NRST) and a flash cycle:** only the USB1 unplug / replug case has been run with `rtutap sniff` (see 7.1).

