# RTUtap PC Host Tool (`rtutap`)

`rtutap` is the Python (≥ 3.10) host tool and library for the RTUtap RS-485 Modbus RTU bus analyzer and adapter.

---

## 1. Installation

### Virtual Environment (Recommended)

#### Windows (PowerShell)
```powershell
# Create venv
python -m venv host\.venv

# Activate venv
.\host\.venv\Scripts\Activate.ps1

# Install in editable mode with development/test dependencies
pip install -e "host[test]"
```

#### Linux / WSL (bash)
```bash
# Create venv
python3 -m venv host/.venv

# Activate venv
source host/.venv/bin/activate

# Install in editable mode with development/test dependencies
pip install -e "host[test]"
```

### Verification
Run unit tests to verify the installation:
```bash
pytest host/tests
```

Check the CLI entry point:
```bash
rtutap --help
```

---

## 2. CLI Usage & Commands

The tool provides four primary commands:
1. `rtutap ports`: List connected serial ports and detect RTUtap devices.
2. `rtutap sniff`: Live monitoring of Modbus traffic with auto-reconnect and `@CFG` bus setup.
3. `rtutap send`: Sending Modbus requests in ADAPTER mode and waiting for responses.
4. `rtutap replay`: Offline inspection and conversion of logs and simulation dumps.

---

### A. Detecting Connected Devices (`rtutap ports`)

Lists all detected serial/COM ports with their USB VID:PID, serial number, description, and identifies RTUtap hardware:

```bash
rtutap ports
```

Example output:
```text
Port     VID:PID    Serial Number                      Description                            Match
---------------------------------------------------------------------------------------------------------
COM21    CAFE:4001  313550411634383851A4CD007883024C   USB Serial Device (COM21)              <- RTUtap (USB CDC)
COM17    CAFE:1001  32355041053932375269F50078010656   USB Serial (Interface 1) (COM17)       <- DAP-Link (UART0)
COM22    10C4:EA60  0001                               Silicon Labs CP210x USB to UART Bridge
```

- **`CAFE:4001`**: RTUtap native USB CDC interface (Phase 7c firmware, with 128-bit hardware unique ID serial).
- **`CAFE:1001`**: On-board DAP-Link CMSIS-DAP UART0 bridge.

---

### B. Live Sniffing (`rtutap sniff`)

Monitors bus traffic on a serial port and displays formatted transactions in a real-time table.

```bash
# Sniff on USB CDC port COM21 (or UART0 COM17):
rtutap sniff --port COM21

# Configure the RS-485 bus to 19200 8E1 via firmware @CFG command:
rtutap sniff --port COM21 --bus-baud 19200 --bus-parity E --bus-stop 1

# Sniff with CSV and JSON Lines export:
rtutap sniff --port COM21 --csv capture.csv --jsonl capture.jsonl

# Sniff binary COBS event stream (Phase 7 full):
rtutap sniff --port COM21 --format events --baud 115200
```

#### Bus configuration banner (check it before you trust a decode)
When the port is opened the firmware prints `BUS CONFIG <baud> 8<N|E|O><1|2> (source: ...)` and the mode line (`== mode SNIFF ... bus 9600 8E1 ==`); `rtutap sniff` shows both as `[device] ...` lines. The `source` says where the configuration came from: `boot default` (9600 8E1), `USB line coding in ADAPTER` or `@CFG`.
In ADAPTER the bus configuration follows the line coding the host opened the port with, and it **persists when the switch moves to SNIFF or LOOPBACK**: a monitor started after an ADAPTER session at 115200 8N1 decodes a 9600 8E1 bus as garbage (all-zero bytes with framing errors; seen on 2026-10-26, docs/hw_test.md 7.6). Give `--bus-baud/--bus-parity/--bus-stop` whenever you know the bus settings.

#### Reconnect Resilience & Buffering
- **Survives Disconnects:** If the board is reset, reflashed, or unplugged/replugged, `rtutap sniff` catches the disconnection, logs `[DISCONNECTED]`, preserves open CSV/JSONL exporters, polls every 0.5 s (matching the port name or `CAFE:4001`), reopens upon re-enumeration, re-applies `--bus-baud` `@CFG`, logs `[RECONNECTED]`, and resumes sniffing seamlessly.
- **Export Gap Markers:** A gap marker (`--- DISCONNECTED ---` / `{"event": "gap"}`) is recorded in CSV and JSONL files so data drop intervals are explicit.
- **Line Buffering Contract:** `SerialTransport.readline()` never returns partial lines across read timeouts; partial chunks are accumulated until a newline (`\n`) is reached.

#### Table Columns
| Column | Description |
|---|---|
| `TIMESTAMP (s)` | Timestamp in seconds with microsecond resolution (`sof_us`) |
| `DIR` | Direction: `REQ` (master request), `RSP` (slave response), `TX` (our own frame), `RX`, `?` |
| `SLV` | Modbus Slave Address (1..247) |
| `FC` | Function Code (hex, e.g. `0x03`) |
| `SUMMARY` | Decoded PDU description (e.g. `ReadHoldingRegs(addr=0, count=2)`) |
| `CRC` | Frame CRC-16 status (`OK` or `BAD`) |
| `RSP (ms)` | Measured response time: `response_SOF - request_EOF` (from the END of the request: a slave that answers 20 ms after the START of a 9.2 ms request shows 10.8 ms) |
| `WARNINGS` | Bus anomalies (`gap violation`, `line_low_long`, `overflow`, `parity error`) |

---

### C. ADAPTER Command (`rtutap send`)

Sends a single Modbus RTU request frame in ADAPTER transparent raw byte mode, calculates and appends the CRC-16, waits for the response until silence $\ge t_{3.5}$ or timeout, verifies the response CRC, and decodes the response.

```bash
# Read 2 holding registers starting at address 0 from slave 1 on COM17 (9600 8E1):
rtutap send --port COM17 --baud 9600 --parity E --slave 1 --fc 03 --addr 0 --count 2

# Write single coil 100 ON (FC 05):
rtutap send --port COM17 --baud 9600 --parity E --slave 1 --fc 05 --addr 100 --value 1

# Write single register 5 with value 0xABCD (FC 06):
rtutap send --port COM17 --baud 9600 --parity E --slave 1 --fc 06 --addr 5 --value 0xABCD

# Custom response timeout (e.g. 500 ms):
rtutap send --port COM17 --slave 1 --fc 03 --addr 0 --count 1 --timeout 0.5
```

#### Execution Flow & ADAPTER Rules
1. **One-ADU-One-`write()` Contract:** The request frame (PDU + CRC) is written in a single `write()` call so the operating system and USB CDC buffer deliver it back-to-back to the hardware shifter without inter-character gap violations ($t_{1.5}$).
2. **3 ms Line Idle Rule:** The adapter core requires bus silence before driving DE; `rtutap send` guarantees line silence prior to frame transmission.
3. Automatically computes $t_{3.5}$ from the bus configuration (baud, parity, stop bits).
4. Encodes the Modbus request and appends little-endian CRC-16.
5. Transmits raw frame to the adapter over serial.
6. Waits for the first byte of response up to `--timeout` seconds (default 1.0 s). If no byte arrives, reports:
   `No response received from slave within 1.000s.`
7. Accumulates incoming response bytes until bus silence $\ge t_{3.5}$.
8. Verifies CRC-16 and decodes slave response data or exception.
9. **Reconnect & Reset Handling:** If the target port is resetting or reappearing, `send` retries with backoff up to `--timeout`.

---

### D. Offline Replay (`rtutap replay`)

Replays captured console logs (such as `docs/phase7a_selftest_log.txt`) or RTL simulation event dumps (such as `tb/` dumps) and optionally exports structured data.

```bash
# Replay firmware self-test log:
rtutap replay docs/phase7a_selftest_log.txt

# Replay RTL simulation event dump:
rtutap replay host/tests/fixtures/core_sniff_100000kHz_115200.txt --format events

# Replay and export to CSV and JSON Lines:
rtutap replay docs/phase7a_selftest_log.txt --csv selftest.csv --jsonl selftest.jsonl
```

---

## 3. Supported Modbus Function Codes

| FC | Hex | Function Name | Request Parameters | Response Decoded |
|---|---|---|---|---|
| 01 | 0x01 | Read Coils | `addr`, `count` | `byte_count`, coil status bits |
| 02 | 0x02 | Read Discrete Inputs | `addr`, `count` | `byte_count`, input status bits |
| 03 | 0x03 | Read Holding Registers | `addr`, `count` | `byte_count`, 16-bit register values |
| 04 | 0x04 | Read Input Registers | `addr`, `count` | `byte_count`, 16-bit register values |
| 05 | 0x05 | Write Single Coil | `addr`, `value` (ON/OFF) | Echo of address and value |
| 06 | 0x06 | Write Single Register | `addr`, `value` (16-bit) | Echo of address and value |
| 15 | 0x0F | Write Multiple Coils | `addr`, `coils` (bool list) | `addr`, `count` |
| 16 | 0x10 | Write Multiple Registers | `addr`, `registers` (int list) | `addr`, `count` |
| – | FC \| 0x80 | Exception Responses | – | `exception_code` (01..0B) + name |

---

## 4. Architecture & Python Library API

```text
host/src/rtutap/
├── crc.py          # Modbus CRC-16 table implementation
├── cobs.py         # Consistent Overhead Byte Stuffing & packet framing
├── events.py       # 64-bit hardware event decoder & 40-bit epoch unwrapping
├── text_decoder.py # Console monitor text line parser
├── modbus.py       # Modbus RTU PDU/ADU encoders/decoders
├── frame.py        # Frame assembly & request/response pairing engine
├── export.py       # CSV and JSON Lines tabular exporters
└── transport/      # Serial (pyserial / loop://) and File transports
```

### Python API Examples

#### 1. Calculating and checking CRC-16
```python
from rtutap.crc import append_crc, check_crc, crc16

# Calculate CRC
crc = crc16(b"\x01\x03\x00\x00\x00\x01")  # 0x0A84
frame = append_crc(b"\x01\x03\x00\x00\x00\x01")  # b'\x01\x03\x00\x00\x00\x01\x84\x0A'

# Verify frame
assert check_crc(frame) is True
```

#### 2. Building and decoding Modbus RTU PDUs
```python
from rtutap.modbus import build_request, decode_pdu

# Build FC 03 request
req = build_request(slave=1, fc=3, addr=0, count=2)

# Decode response
rsp_pdu = decode_pdu(b"\x03\x04\x12\x34\x56\x78", is_response=True)
print(rsp_pdu.summary())  # ReadHoldingRegsResp(count=2, values=[0x1234, 0x5678])
```

#### 3. Parsing text lines from firmware
```python
from rtutap.text_decoder import TextDecoder

decoder = TextDecoder()
line = "[12.366000] len=7 CRC=OK rsp=+20.318ms  01 03 02 12 34 B5 33"
parsed = decoder.parse_line(line)
if parsed.kind == "frame":
    print(parsed.frame.summary)
    print(f"Response time: {parsed.frame.response_time_ms} ms")
```

