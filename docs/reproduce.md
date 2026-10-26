# RTUtap Reproduction Guide

This document lists the exact files, datasets, and reproduction commands for every headline metric and measurement cited in [`README.md`](../README.md) and [`docs/results.md`](results.md).

---

## 1. Physical Bench Measurements (Saleae Logic Analyzer Captures)

All timing measurements were captured at 16 MS/s with a Saleae logic analyzer on physical AG32 and MAX3485 pins. The raw CSV captures are stored under [`docs/bench/`](bench/).

### 1.1 DE Lead & Tail Timing at 9600 Baud (6.8 … 13.0 µs / 6.6 … 6.7 µs)
- **Claim:** DE lead = 6.8 … 13.0 µs (1 tick16 nominal = 6.5 µs); DE tail = 6.6 … 6.7 µs (1 tick16 nominal = 6.5 µs).
- **Source File:** [`docs/bench/2026-10-26_usb_adapter_qmodmaster.csv`](bench/2026-10-26_usb_adapter_qmodmaster.csv)
- **Reproduction Command (`rtutap analyze`):**
  ```bash
  rtutap analyze docs/bench/2026-10-26_usb_adapter_qmodmaster.csv \
      --tx 0 --de 1 --baud 9600 --parity E --stop 1
  ```
- **Alternative Script:**
  ```bash
  python scripts/bench_analyze.py docs/bench/2026-10-26_usb_adapter_qmodmaster.csv --tx 0 --de 1 --baud 9600
  ```
- **Output:** Decodes 49 frames; displays DE lead min/max (`6.8 .. 13.0 us`) and tail min/max (`6.6 .. 6.7 us`), 0 parity/stop errors.

---

### 1.2 Character Pitch at 9600 8E1 (1152 … 1153 µs)
- **Claim:** Character pitch = 1152 … 1153 µs (11 bits @ 9600 baud = 1145.8 µs + 1 tick16 margin = 1152.3 µs nominal).
- **Source File:** [`docs/bench/2026-10-26_adapter_fixed.csv`](bench/2026-10-26_adapter_fixed.csv)
- **Reproduction Command (`rtutap analyze`):**
  ```bash
  rtutap analyze docs/bench/2026-10-26_adapter_fixed.csv \
      --tx 0 --de 1 --rx 2 --baud 9600 --parity E --stop 1
  ```
- **Output:** 12 frames decoded, pitch range = 11.1 .. 11.1 bit times (1152 .. 1153 µs), DE lead = 8.1 .. 11.8 µs, DE tail = 6.6 .. 6.7 µs.

---

### 1.3 DE Lead / Tail Timing Across Line-Coding Walk (115200 Baud: 0.8–0.9 µs / 0.57–0.58 µs)
- **Claim:** At 115200 baud, DE lead = 0.8 … 0.9 µs, DE tail = 0.57 … 0.58 µs (1 tick16 nominal = 0.54 µs).
- **Source File:** [`docs/bench/2026-10-26_usb_linecoding.csv`](bench/2026-10-26_usb_linecoding.csv)
- **Reproduction Command:**
  ```bash
  python scripts/bench_linecoding.py docs/bench/2026-10-26_usb_linecoding.csv --tx 0 --de 1 \
      --expect 9600:E:1 19200:N:2 115200:O:1 9600:E:1 115200:N:1 9600:E:1
  ```
- **Output:** Reports per-pulse configuration, lead/tail times, and exact bit timings for 115200 baud pulses (0.8 .. 0.9 µs lead, 0.57 .. 0.58 µs tail).

---

### 1.4 Reset DE Safety: 5 kΩ Pull-Down vs No Pull-Down (0.0 µs vs 1.64 s High)
- **Claim:** With 5 kΩ pull-down on DE (PIN_18), DE stays digital LOW (0.0 µs high) for the entire 1.98 s reset window. Without pull-down, DE floats HIGH for 1.64 s during chip reset and boot.
- **Source Files:**
  - With pull-down: [`docs/bench/2026-10-26_adapter_reset_5k.csv`](bench/2026-10-26_adapter_reset_5k.csv)
  - Without pull-down: [`docs/bench/2026-10-26_adapter_reset_nopulldown.csv`](bench/2026-10-26_adapter_reset_nopulldown.csv)
- **Reproduction Command:**
  ```bash
  # 5 kΩ capture: Channel 0 = TX, Channel 1 = DE, Channel 2 = RX. The file also holds normal ADAPTER frames before and after the reset, so look only at the reset window 22.17 .. 24.15 s
  python -c "from rtutap.analyze import load_csv, extract_edges; _, r = load_csv('docs/bench/2026-10-26_adapter_reset_5k.csv'); e = extract_edges(r, 1); print('5k DE edges inside the reset window:', len([x for x in e if 22.17 <= x[0] <= 24.15]), '| DE level entering it:', [x for x in e if x[0] < 22.17][-1][1])"

  # no-pull-down capture: Channel 1 = TX, Channel 2 = DE (the channel order differs per file, see docs/hw_test.md 6.1)
  python -c "from rtutap.analyze import load_csv, extract_edges; _, r = load_csv('docs/bench/2026-10-26_adapter_reset_nopulldown.csv'); e = extract_edges(r, 2); highs = [(e[i+1][0]-e[i][0]) for i in range(len(e)-1) if e[i][1]==1]; print('No-pulldown max DE high: %.3f s' % max(highs))"
  ```
- **Output:**
  - `5k DE edges inside the reset window: 0 | DE level entering it: 0` (DE stays LOW through the window).
  - `No-pulldown max DE high: 1.639 s`.

---

### 1.5 Verified Large Frame Sizes (Up to 256 Bytes Continuous DE)
- **Claim:** Continuous DE assertion without glitching for frame sizes 8, 15, 25, 64, 100, 128, and 256 bytes (295.0 ms for 256 B at 9600 baud).
- **Source File:** [`docs/bench/2026-10-26_usb_soak_slice.csv`](bench/2026-10-26_usb_soak_slice.csv)
- **Reproduction Command:**
  ```bash
  python scripts/bench_analyze.py docs/bench/2026-10-26_usb_soak_slice.csv --tx 0 --de 1 --baud 9600
  ```
- **Output:** Decodes multi-size frames, with longest continuous DE pulse at 295.0 ms for the 256-byte frame.

---

## 2. FPGA Synthesis & Resource Utilization

- **Claims:**
  - Logic (LUT4): 1449 / 2112 (68.6 %)
  - Registers (FF): 988 / 2112 (46.8 %)
  - Block RAM: 3 / 4 M9K (75.0 %)
  - Post-Routing Clock $F_{\max}$: 106.7 … 114.0 MHz (3 seeds)
- **Source Document:** [`docs/synth_native.md`](synth_native.md) §Phase 7c
- **Reproduction Command (requires AGM AG32 vendor toolchain / Supra):**
  ```powershell
  cd platform/ag32/rtutap_sniff
  .\build.ps1 -Logic
  ```
- **Three-seed gate run and log location:** `.\platformg32
tutap_sniff
un_synth.ps1 -Seeds 666,1,2` (build only, never flashes); the summary and the Supra reports are written to `platform/ag32/rtutap_sniff/build_logs/` (`summary.txt`, `supra_pnr_seed*.log`, `map_core.log`; not tracked).

---

## 3. Firmware Memory Footprint

- **Claims:**
  - Flash: 66,956 B / 262,144 B (25.5 %, ~67.0 kB)
  - RAM: 27,736 B / 131,072 B (21.2 %, ~27.7 kB)
- **Source Document:** [`docs/usb_link.md`](usb_link.md)
- **Reproduction Command (requires PlatformIO with AGM environment):**
  ```bash
  pio run -d platform/ag32/rtutap_sniff -e debug
  ```
- **Output Line in PlatformIO Build Summary:**
  `RAM:   [==        ]  21.2% (used 27736 bytes from 131072 bytes)`  
  `Flash: [===       ]  25.5% (used 66956 bytes from 262144 bytes)`

---

## 4. Verification Suites

### 4.1 Formal SAT Verification (`make prove-de`)
- **Claim:** Formally proves properties P1 (DE locked to 0 and TX held to 1 in non-ADAPTER modes) and P2 (mode control safety) across all flop states.
- **Source:** [`rtl/rtutap_core.v`](../rtl/rtutap_core.v), [`Makefile`](../Makefile)
- **Reproduction Command (Linux / WSL with Yosys):**
  ```bash
  make prove-de
  ```
- **Output:** one line per proof, e.g. `prove-de core: applied mode 0, run 1: rs485_de == 0 and rs485_txd == 1 for every state: PROVEN`; 11 lines end in `PROVEN`, 3 in `the proof is not vacuous`.

---

### 4.2 Exhaustive Mutation Testing (591 / 591 Mutants Caught)
- **Claim:** 100% kill rate across 12 RTL modules, platform wrapper, and firmware USB-link logic.
- **Source:** [`tb/common/mutate.py`](../tb/common/mutate.py) (the mutation runner), the `MUTANTS` tables in `tb/<module>/test_<module>.py`, [`docs/usb_link.md`](usb_link.md) (firmware mutants)
- **Reproduction Command (Linux / WSL):**
  ```bash
  make mutate                # all modules, about 55 min with 3 parallel pytest workers
  # Or one module:
  make mutate-tx_path
  ```
- **Output:** pytest reports `passed`; each module writes a line such as `mutation tx_path: 83/83 caught (wall 314 s, 5 workers)` to `~/.cache/rtutap/reports/<module>_mutation.md`. The 591 are 491 (12 RTL modules) + 34 (platform wrapper) + 66 (`test_firmware_usb_mutants`).

---

### 4.3 RTL Unit Test Suite (204 Tests)
- **Claim:** 204 RTL tests passing with cocotb and Verilator/Icarus Verilog.
- **Reproduction Command (Linux / WSL):**
  ```bash
  make test-full
  ```
- **Output:** All testbenches pass cleanly.

---

### 4.4 Host Tool Unit & Integration Tests (56 Tests)
- **Claim:** 56 tests in `pytest host/tests` covering Modbus decoding, CRC-16, COBS framing, CLI, session statistics, Saleae CSV analysis, and device simulation.
- **Reproduction Command:**
  ```bash
  pytest host/tests -v
  ```
- **Output:** `56 passed in ~2.5s`.

---

### 4.5 ESP32 Modbus Slave Unit Tests (12 Tests)
- **Claim:** 12 C++ unit tests verifying slave responses, fault injection, and generator frames.
- **Reproduction Command (Linux / WSL):**
  ```bash
  make -C tools/esp32_modbus_slave/test run
  ```
- **Output:** `=== ALL UNIT TESTS PASSED ===` (12 test functions).

---

### 4.6 Hardware Self-Test (Phase 7a Self-Test Log)
- **Claim:** Hardware LOOPBACK self-test runs 10 cycles, 22 frames, response times 20.299 … 20.345 ms (~20.3 ms), 1 bad CRC injected every 5th cycle.
- **Source File:** [`docs/phase7a_selftest_log.txt`](phase7a_selftest_log.txt) or [`examples/selftest_capture.log`](../examples/selftest_capture.log)
- **Reproduction Command (`rtutap replay`):**
  ```bash
  rtutap replay examples/selftest_capture.log
  ```
- **Output:** Decodes 16 frames in the excerpt: 8 requests, 7 good responses, 1 bad-CRC frame (counted under `CRC Err` only), response time avg = 20.32 ms.

