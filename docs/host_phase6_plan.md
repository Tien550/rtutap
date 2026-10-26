# Phase 6 Plan — RTUtap PC Host Tool

## 1. Objectives & Context

Build the PC host package `rtutap` (Python ≥ 3.10) in `host/` supporting:
- **Dual decoding paths:**
  1. **Text monitor decoder:** parses current firmware SNIFF / LOOPBACK text output (`[ts] len=N CRC=OK/BAD ...`, `rsp=`, `WARN`, `TX_DONE`, `STATUS`), making the host tool usable immediately with the real hardware on COM17.
  2. **Event-word & COBS binary decoder:** decodes 64-bit LE event words per `docs/event_format.md` (SOF, BYTE, EOF, OVERFLOW, TS_ROLLOVER, TX_DONE), extends timestamps beyond 40 bits across epochs, unpacks COBS packets per SPEC §4, verified against RTL simulation dumps and `tb/common/evdecode.py`.
- **Modbus RTU engine:**
  - Full Modbus RTU decoder: FC 01, 02, 03, 04, 05, 06, 0F, 10 and exception responses (FC | 0x80).
  - Accurate CRC-16/MODBUS calculation and verification (poly 0xA001, init 0xFFFF).
  - Request/response pairing with hardware-precision response time calculation (`rsp = response_SOF - request_EOF`).
  - Direction inference (Request vs Response, master vs slave) and timing/bus anomaly warnings (`line_low_long`, gap violations, parity/framing errors, drops).
- **Swappable transport layer:**
  - `SerialTransport` (pyserial, supporting hardware COM ports and `loop://` mock URLs).
  - `FileTransport` (text log replay, simulation event dump replay, binary packet replay).
  - Designed cleanly for future USB CDC bulk / virtual COM transport.
- **CLI tool `rtutap`:**
  - `rtutap sniff --port COMx [--baud 115200] [--format text|events] [--csv <path>] [--jsonl <path>]`
  - `rtutap send --port COMx --baud 9600 --parity E --slave 1 --fc 03 --addr 0 --count 2` (ADAPTER raw mode)
  - `rtutap replay <file> [--format text|events] [--csv <path>] [--jsonl <path>]`
- **Documentation:** `docs/host_tool.md` (guide & reference) and `docs/host_protocol.md` (COBS protocol specification & firmware proposals).

---

## 2. Package Layout & Modules

```text
host/
├── pyproject.toml               # Package definition, console_scripts entrypoint, dev deps
├── src/
│   └── rtutap/
│       ├── __init__.py          # Package version (__version__ = "0.1.0") and public API
│       ├── __main__.py          # Enables `python -m rtutap`
│       ├── cli.py               # Argument parsing and CLI entry point (`rtutap`)
│       ├── crc.py               # CRC-16/MODBUS table-based engine (append, check, residual)
│       ├── modbus.py            # Modbus RTU PDU / ADU models, FC 01-06, 0F, 10, exceptions
│       ├── events.py            # 64-bit event word decoder, Ev, EventType, 40-bit epoch extension
│       ├── cobs.py              # COBS codec, packet framing [type:u8, seq:u8, payload...]
│       ├── frame.py             # Frame assembler, request/response pairing, direction inference
│       ├── text_decoder.py      # SNIFF text monitor parser (regex & token parser for firmware lines)
│       ├── export.py            # CSV and JSON Lines tabular/structured exporters
│       └── transport/
│           ├── __init__.py      # Abstract Transport base class & factory
│           ├── serial.py        # SerialTransport (pyserial wrapper, loop:// support)
│           └── file.py          # FileTransport (streaming text lines or binary words)
└── tests/
    ├── conftest.py              # Pytest fixtures and paths to docs/bench and tb dumps
    ├── test_package.py          # Package metadata and entry points
    ├── test_crc.py              # CRC vectors (01 03 00 00 00 01 -> 84 0A), residual, fuzz
    ├── test_modbus.py           # FC 01..06, 0F, 10 encode/decode, exception codes 01..0B
    ├── test_events.py           # Event-word unpacking, flags, 40-bit wrap & epoch resync
    ├── test_cobs.py             # COBS encoding/decoding, sequence tracking, framing
    ├── test_text_decoder.py     # Parser fixtures from phase7a_selftest_log.txt & bench data
    ├── test_pairing.py          # Pairing logic, response-time calculation, retry heuristics
    ├── test_sim_dumps.py        # Decodes actual tb/ core sim dumps vs tb/common/evdecode.py
    ├── test_transport.py        # File replay and pyserial loop:// testing
    └── test_cli.py              # CLI functional tests (sniff, send, replay, export)
```

---

## 3. Dependencies

- **Runtime dependencies:**
  - `pyserial` (already in `pyproject.toml`)
  - Standard library only: `argparse`, `dataclasses`, `enum`, `typing`, `struct`, `re`, `csv`, `json`, `time`, `pathlib`, `sys`.
- **Development/test dependencies:**
  - `pytest` (in `[project.optional-dependencies] dev`)
- **No additional dependencies required.**

---

## 4. CLI Specifications

### `rtutap sniff`
```bash
rtutap sniff --port COM17 [--baud 115200] [--format text|events] [--csv out.csv] [--jsonl out.jsonl]
```
- Listens on `--port`.
- Default format is `text` (115200 8N1) for sniffing the real board today.
- Outputs live tabular view:
  - Timestamp (s.us)
  - Direction (`REQ`, `RSP`, `TX`, `RX`)
  - Slave address (hex/dec)
  - Function code & description (e.g. `03 ReadHoldingRegs`)
  - Summary / Data (e.g. `addr=0, count=2` or `[0x1234, 0x5678]`)
  - CRC status (`OK` / `BAD`)
  - Response time (`rsp=20.318ms`)
  - Warnings / Errors (`gap violation`, `line_low_long`, `overflow`, `parity`)

### `rtutap send` (ADAPTER Mode)
```bash
rtutap send --port COM17 --baud 9600 --parity E [--stopbits 1] --slave 1 --fc 03 --addr 0 --count 2 [--timeout 1.0]
```
- Opens port in raw byte mode (e.g. 9600 8E1).
- Encodes Modbus RTU request frame, appends CRC-16.
- Transmits raw frame to device.
- Waits for response up to `--timeout` seconds (detecting t3.5 frame boundary).
- Decodes and displays response PDU, response time, and verification status.

### `rtutap replay`
```bash
rtutap replay <file> [--format text|events|auto] [--csv out.csv] [--jsonl out.jsonl]
```
- Replays offline capture files:
  - Firmware console text captures (`phase7a_selftest_log.txt`).
  - RTL simulation dump files (`core_sniff_*.txt`).
  - Binary captures.
- Decodes frames, performs pairing, displays results or exports to CSV/JSONL.

---

## 5. Detailed Test Plan

1. **`test_crc.py`:**
   - Standard Modbus test vector: `01 03 00 00 00 01` -> CRC bytes `84 0A`.
   - Modbus exception vector: `01 83 02` -> `C0 F1`.
   - Self-test golden frames from Phase 7a.
   - Residual check: CRC over frame + appended CRC equals 0.
   - Cross-check against `tb/common/crc.py`.
2. **`test_modbus.py`:**
   - Encoding & decoding for each FC:
     - FC 01 (Read Coils): request & response.
     - FC 02 (Read Discrete Inputs): request & response.
     - FC 03 (Read Holding Registers): request & response.
     - FC 04 (Read Input Registers): request & response.
     - FC 05 (Write Single Coil): request & response echo.
     - FC 06 (Write Single Register): request & response echo.
     - FC 15 / 0x0F (Write Multiple Coils): request & response.
     - FC 16 / 0x10 (Write Multiple Registers): request & response.
   - Exception responses: FC 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0x8F, 0x90 with error codes 01..0B.
   - Malformed frames (incomplete, byte count mismatch, unknown FC).
3. **`test_text_decoder.py`:**
   - Fixture: `docs/phase7a_selftest_log.txt`. Parses all 52 lines without error; extracts requests, responses, `rsp=+20.318ms`, bad CRC frames (`DE AD`), `TX_DONE`, and `STATUS`.
   - Fixture: `WARN` lines (gap violation, line_low_long asserted/cleared, OVERFLOW sat/lost).
   - `got=` field parsing (overflow in frame).
4. **`test_events.py`:**
   - Unpack 64-bit LE event words per `docs/event_format.md`.
   - SOF (type 1), BYTE (type 2) with all flags (`parity_err`, `framing_err`, `break`, `gap_violation_before`, `own_tx`).
   - EOF (type 3) with flags (`crc_ok`, `any_parity_err`, `any_framing_err`, `gap_violation`, `too_short`, `too_long`, `overflow_in_frame`).
   - OVERFLOW (type 4) with dropped count and saturation flag.
   - TS_ROLLOVER (type 5): 40-bit timestamp unwrapping, epoch tracking, delayed event stamping before wrap.
   - TX_DONE (type 6): `collision`, `echo_missing`, `aborted`, `backed_off`.
   - Ignored reserved types (7..15).
5. **`test_cobs.py`:**
   - COBS encode/decode edge cases: all zeroes, no zeroes, 254 non-zeroes, 255 non-zeroes.
   - Packet framing: `[type:u8, seq:u8, payload...]` delimited by `0x00`.
   - Sequence gap detection for dropped packets.
6. **`test_pairing.py`:**
   - Pairing requests with responses based on slave address and function code.
   - Response time: `response.sof_us - request.eof_us`.
   - Pairing exceptions (`FC | 0x80`).
   - Short echo timeout (200 ms) for FC 06 / 16.
   - Handling unacknowledged requests and master retries.
7. **`test_sim_dumps.py`:**
   - Ingestion of RTL simulation dumps (e.g. `core_sniff_100000kHz_115200.txt`).
   - Compare decoded frames and timestamps against `tb/common/evdecode.py`.
8. **`test_transport.py`:**
   - `FileTransport` line and binary word streaming.
   - `SerialTransport` using pyserial `loop://` mock.
9. **`test_cli.py`:**
   - CLI arg parsing for all subcommands.
   - `rtutap sniff` with mock serial.
   - `rtutap send` with loopback slave responder.
   - `rtutap replay` with CSV/JSONL output verification.

---

## 6. Implementation Steps

1. **Step 1 — Environment & Skeleton:**
   - Set up `host/.venv` with Python 3.11, install `pyserial` and `pytest`.
   - Update `pyproject.toml` with `rtutap` CLI script entry point.
2. **Step 2 — Core Foundations:**
   - `rtutap.crc`: CRC-16/MODBUS engine + unit tests (`test_crc.py`).
   - `rtutap.cobs`: COBS encoder/decoder + unit tests (`test_cobs.py`).
   - `rtutap.events`: 64-bit event decoder & epoch extension + unit tests (`test_events.py`).
3. **Step 3 — Modbus RTU Engine & Pairing:**
   - `rtutap.modbus`: Modbus PDUs for FC 01-06, 0F, 10 & exceptions + unit tests (`test_modbus.py`).
   - `rtutap.frame`: Frame assembler, pairing & direction inference + unit tests (`test_pairing.py`).
4. **Step 4 — Text Monitor Decoder & Sim Dump Verification:**
   - `rtutap.text_decoder`: SNIFF text line parser + unit tests (`test_text_decoder.py`).
   - Cross-check against RTL sim dumps with `test_sim_dumps.py`.
5. **Step 5 — Transports, Exporters & CLI:**
   - `rtutap.transport`: Base, Serial (`loop://` capable), and File transports (`test_transport.py`).
   - `rtutap.export`: CSV and JSONL exporters.
   - `rtutap.cli`: Full CLI implementation (`sniff`, `send`, `replay`) + unit tests (`test_cli.py`).
6. **Step 6 — Documentation & Protocol Proposal:**
   - `docs/host_tool.md`: User manual, installation, CLI usage and examples.
   - `docs/host_protocol.md`: COBS protocol spec and proposals for firmware implementation.
   - Final report with test summary and open questions.

