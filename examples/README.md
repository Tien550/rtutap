# RTUtap Examples and Capture Reproduction

This directory contains real sample captures and runnable examples demonstrating how to use `rtutap` for replaying captured logs, analyzing digital logic captures from bench experiments, sniffing live buses, and testing with the built-in device simulator.

---

## Included Example Files

1. **`examples/selftest_capture.log`**  
   Real UART0 console log captured from the AG32 board during hardware self-test (Phase 7a). Shows mode banner, initialization, requests, responses, deliberately injected CRC faults every 5th cycle, and status statistics blocks.
2. **`examples/adapter_fixed_sample.csv`**  
   Logic analyzer capture (Saleae CSV format) of 12 Modbus RTU frames at 9600 8E1 transmitted by RTUtap in ADAPTER mode. Channel 0 = TX, Channel 1 = DE, Channel 2 = RX. Demonstrates DE lead and tail timing compliance.
3. Additional bench captures from hardware test sessions are located in [`docs/bench/`](../docs/bench/).

---

## 1. Replaying Captured Text Logs (`rtutap replay`)

Replay an existing firmware text monitor log. Frames are decoded, validated with CRC, paired into request/response transactions, and summarized in a statistics table.

```bash
# Replay text log and print summary
rtutap replay examples/selftest_capture.log

# Replay and export frames to CSV and session summary to JSON
rtutap replay examples/selftest_capture.log \
    --csv selftest_frames.csv \
    --summary-json selftest_summary.json
```

**Expected Result:**
- Decodes 16 frames: 8 requests, 7 good responses and 1 deliberate bad-CRC frame (a CRC-BAD frame is counted under `CRC Err` only, not as a request or response).
- Response times measured at ~20.32 ms.
- Summary table displays per-slave statistics (requests, responses, CRC errors) and bus utilization.

---

## 2. Analyzing Logic Analyzer Captures (`rtutap analyze`)

Directly decode Saleae logic analyzer CSV files (`Time [s]`, Channel 0..N) into Modbus frames with DE lead/tail timings and character bit pitch.

```bash
# Analyze adapter capture (12 frames, 9600 baud, 8E1)
rtutap analyze examples/adapter_fixed_sample.csv \
    --tx 0 --de 1 --rx 2 \
    --baud 9600 --parity E --stop 1 \
    --summary-json adapter_summary.json

# Analyze USB adapter session with QModMaster (49 frames)
rtutap analyze docs/bench/2026-10-26_usb_adapter_qmodmaster.csv \
    --tx 0 --de 1 \
    --baud 9600 --parity E --stop 1
```

**Expected Result:**
- `examples/adapter_fixed_sample.csv`: 12 frames, 12 DE pulses, 0 parity errors, DE lead ~8–12 µs, DE tail ~6.6 µs.
- `docs/bench/2026-10-26_usb_adapter_qmodmaster.csv`: 49 frames, 49 DE pulses, 0 parity errors.

---

## 3. Sending Modbus Requests (`rtutap send`)

Send a single Modbus RTU request frame in ADAPTER mode, wait for response, validate CRC, and decode the response PDU.

```bash
# Read 1 Holding Register at address 0 from Slave 1 (FC 03)
rtutap send --port COM17 --baud 9600 --parity E --stopbits 1 \
    --slave 1 --fc 3 --addr 0 --count 1 --timeout 1.0

# Write Single Register at address 10 to value 0x1234 (FC 06)
rtutap send --port COM17 --baud 9600 --parity E --stopbits 1 \
    --slave 1 --fc 6 --addr 10 --value 0x1234
```

---

## 4. Live Sniffing (`rtutap sniff`)

Sniff Modbus traffic in real time from the RTUtap monitor console. Press `Ctrl+C` to stop and view the session summary table, or press `s` at any time for an on-demand summary.

```bash
# Live text monitor sniffing
rtutap sniff --port COM17 --baud 115200 --format text \
    --summary-json sniff_summary.json

# Sniff and configure RS-485 bus parameters via @CFG command
rtutap sniff --port COM17 --baud 115200 \
    --bus-baud 19200 --bus-parity N --bus-stop 2
```

---

## 5. End-to-End Testing with the Device Simulator (No Hardware Needed)

The host package includes a device simulator (`rtutap.sim.DeviceSimulator`) that exposes a full text protocol monitor over a local TCP socket. `pyserial` connects to it transparently using `socket://127.0.0.1:<port>`.

```python
import time
from rtutap.sim import DeviceSimulator
from rtutap.cli import main

# Start simulator in background
with DeviceSimulator(baud=9600, parity="E", stopbits=1) as sim:
    print(f"Simulator running on {sim.url}")

    # Run 'rtutap send' against simulated device
    main([
        "send",
        "--port", sim.url,
        "--baud", "9600",
        "--slave", "1",
        "--fc", "3",
        "--addr", "0",
        "--count", "1",
    ])
```

