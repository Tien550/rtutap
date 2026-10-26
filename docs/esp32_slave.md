# ESP32 Modbus RTU Slave Simulator for RTUtap Bench-Testing

This tool simulates a standard Modbus RTU slave node on an RS-485 bus, implemented on an ESP32 or ESP32-S3 microcontroller using the Arduino framework. It is designed to bench-test RTUtap's sniffer and adapter modes under both nominal operation and controlled fault injection.

---

## 1. Hardware & Wiring

### 1.1 Pin Mapping

| Signal | Module Pin | ESP32 Classic (`esp32dev`) | ESP32-S3 (`esp32-s3-devkitc-1`) | Notes |
|---|---|---|---|---|
| **RO (Receiver Output)** | `RO` | **GPIO16** | **GPIO4** | UART RX from transceiver |
| **DI (Driver Input)** | `DI` | **GPIO17** | **GPIO5** | UART TX to transceiver |
| **EN (Driver Enable)** | `DE` + `/RE` tied | **GPIO4** | **GPIO6** | Active-high driver enable |
| **VCC** | `VCC` | **3.3 V** | **3.3 V** | Power from 3V3 rail (MAX3485 is 3.3V) |
| **GND** | `GND` | **GND** | **GND** | Common ground reference |
| **A / B** | `A`, `B` | Bus pair | Bus pair | Connected to RS-485 network |

> [!IMPORTANT]
> **Mandatory EN Pull-Down:** Connect a **4.7 kΩ pull-down resistor from the EN pin to GND**. During ESP32 power-up, reset, and flashing, GPIO pins float or have weak pull-ups, which would otherwise float DE high and jam the RS-485 bus.
>
> **Module Voltage:** Ensure the MAX3485 module is powered from **3.3 V** (never 5.0 V).
>
> **Bus Termination:** If the ESP32 slave is at the end of the RS-485 cable, verify that the module's 120 Ω termination resistor jumper is fitted.

### 1.2 Wiring Diagram

```text
       ESP32 / ESP32-S3                     MAX3485 Transceiver Board
    +--------------------+                     +-----------------+
    |                    |                     |                 |
    |      3.3V Rail ----+---------------------> VCC             |
    |            GND ----+---------------------> GND             |
    |                    |                     |                 |
    |    GPIO16 / GPIO4 <+---------------------| RO (Receiver Out)
    |    GPIO17 / GPIO5 -+---------------------> DI (Driver In)  |
    |     GPIO4 / GPIO6 -+---+-----------------> DE              |
    |                    |   |                 | /RE             |
    +--------------------+   |                 |                 |
                             |                 |  A <---+=======> RS-485 Differential Bus
                          [4.7 kΩ]             |  B <---+=======> (120 Ω termination fitted)
                             |                 +-----------------+
                            GND
```

### 1.3 Direct TTL Wiring for Bench Testing (No Transceiver)

To test RTUtap before RS-485 transceiver modules arrive, the ESP32 UART TX can be connected directly to the AG32 RS-485 RX pin at **3.3 V TTL**:

| ESP32 Pin | AG32 Board Pin | Signal / Role |
|---|---|---|
| **GPIO17** (classic) / **GPIO5** (S3) | **PIN_16** | 3.3V TTL TX $\to$ AG32 RS-485 RX input |
| **GND** | **GND** | Common reference ground |

> [!IMPORTANT]
> - **Only connect ESP32 TX $\to$ AG32 PIN_16 and GND $\to$ GND**. Nothing else connected.
> - Both devices operate at 3.3 V logic levels.
> - In this direct TTL mode, use the **Traffic Generator Mode** (`gen on <period_ms>`) so the ESP32 drives valid Modbus transactions (both request and response) directly into RTUtap's sniffer.

---

## 2. Timing Implementation & Accuracy

### 2.1 DE Release Timing (TX End)
RS-485 driver enable (`EN`) must remain asserted until the very end of the final character's stop bit, but release immediately before the bus turnaround.
- In `main.cpp`, transmission does not rely on `Serial.flush()` alone (which only waits for the software buffer).
- Instead, the code calls `uart_wait_tx_done(RS485_UART_NUM, pdMS_TO_TICKS(100))` to guarantee that the hardware shift register has fully sent the last stop bit before driving `PIN_EN = LOW`.
- *Note:* DE lead/tail timing will be verified on a logic analyzer on the bench.

### 2.2 $t_{3.5}$ Detection & RX Timing
Modbus RTU delineates frames by a line silence $\ge t_{3.5}$ character times ($3.5 \times \text{char\_bits} / \text{baud}$; fixed $1750\ \mu\text{s}$ above 19200 baud).
- **Immediate Delivery:** The UART receiver is configured with `setRxFIFOFull(1)` and `setRxTimeout(1)` (and ESP-IDF `uart_set_rx_full_threshold` / `uart_set_rx_timeout`), so incoming bytes trigger an interrupt immediately upon reception rather than waiting for FIFO accumulation.
- **Timestamp Uncertainty:**
  - At 9600 baud (1 character $\approx 1.146\ \text{ms}$, $t_{3.5} \approx 4.01\ \text{ms}$), polling latency is $< 50\ \mu\text{s}$, giving $< 1.2\%$ timestamp uncertainty.
  - At 115200 baud (1 character $\approx 86.8\ \mu\text{s}$, $t_{3.5} = 1750\ \mu\text{s}$), the 1-symbol hardware timeout adds $\approx 87\ \mu\text{s}$ delay, well within the $1750\ \mu\text{s}$ boundary margin.

---

## 3. Build & Flash Instructions

The project uses **PlatformIO** with the Arduino framework.

### Environment Selection
- `esp32dev`: For classic ESP32 (WROOM-32 / NodeMCU-32S).
- `esp32-s3-devkitc-1`: For ESP32-S3 DevKitC boards.

### Building & Flashing via PlatformIO IDE (VS Code)
1. Open the project folder `tools/esp32_modbus_slave` in VS Code with the PlatformIO extension installed.
2. Select the target environment (`esp32dev` or `esp32-s3-devkitc-1`) on the status bar.
3. Connect the ESP32 board to the PC via USB.
4. Click **Build** (checkmark) or **Upload** (right arrow).
5. Open the Serial Monitor at **115200 baud** to access the interactive CLI.

---

## 4. USB Console Commands

Connect a serial terminal (PuTTY, PlatformIO Serial Monitor, or minicom) to the ESP32 USB port at **115200 baud 8N1**.

| Command | Arguments | Description |
|---|---|---|
| `help` | – | Print command list and syntax. |
| `status` | – | Print slave address, baud rate, pin assignments, traffic stats, and active faults. |
| `addr` | `<1-247>` | Change Modbus slave address (saved to NVS). |
| `line` | `<baud> <N\|E\|O> <1\|2>` | Change UART line configuration (e.g. `line 9600 E 1`). Rejects invalid modes. |
| `delay` | `<ms> [once]` | Add response delay (e.g. `delay 50 once` or `delay 100`). |
| `gap` | `<idx> <ms> [once]` | Hold EN high and pause for `<ms>` after byte `<idx>` ($t_{1.5}$ violation). |
| `badcrc` | `[on\|off\|once]` | Corrupt the 2-byte CRC-16 of the outgoing response. |
| `silent` | `[on\|off\|once]` | Suppress response completely (simulate dead node / timeout). |
| `exc` | `<code> [once]` | Force slave to answer with exception code `<code>` (e.g. `exc 2 once`). |
| `chatter` | `polite <ms>` | Periodically send unsolicited telemetry frame (waits for bus idle $\ge t_{3.5}$). |
| `chatter` | `rude <ms>` | Periodically send unsolicited frame regardless of bus state (provokes collisions). |
| `chatter` | `off` | Stop chatter transmission. |
| `gen` | `on <period_ms>` | Start traffic generator mode (default period 1000 ms, min 50 ms). OFF by default, never auto-starts. |
| `gen` | `off` | Stop traffic generator mode. |
| `reset` | – | Clear all active faults, stop generator and reset statistics. |

---

## 5. Modbus Data Model

- **Coils [0..15] (FC 01, 05, 15):** 16 read/write digital flags.
- **Discrete Inputs [0..15] (FC 02):**
  - `DI[0..7]`: Mirror `Coil[0..7]`.
  - `DI[8]`: Active fault indicator (`1` = fault active).
  - `DI[9..15]`: Virtual status flags.
- **Holding Registers [0..31] (FC 03, 06, 16):** 32 read/write 16-bit storage registers (pre-initialized to `0x1000 + i`).
- **Input Registers [0..15] (FC 04):**
  - `IR[0]`: Uptime in seconds (`millis() / 1000`).
  - `IR[1]`: Simulated temperature in tenths of a degree ($25.0 \pm 5.0\ ^\circ\text{C}$ sine wave, range `200..300`).
  - `IR[2]`: Request frame counter.
  - `IR[3]`: Total error/fault counter.
  - `IR[4]`: Active fault bitmask.
  - `IR[5]`: Configured slave address.
  - `IR[6]`: Baud rate / 100.
  - `IR[7..15]`: Static telemetry markers (`0x4553`, `0xB008..0xB00F`).
- **Broadcast Writes (Address 0):** FC 05, 06, 15, 16 execute changes on the data model but **never** return a response on the wire.

---

## 6. Bench Test Scenario Matrix

| Scenario / Fault | ESP32 Console Command | Master Action (e.g. QModMaster) | Expected in QModMaster | Expected in RTUtap (`rtutap sniff`) |
|---|---|---|---|---|
| **Nominal Read** | `reset` | Read Holding Regs (slave 1, addr 0, count 2) | Values `0x1000`, `0x1001` received | `REQ ... ReadHoldingRegs(addr=0, count=2)`<br>`RSP ... ReadHoldingRegsResp(...) CRC=OK rsp=+20..ms` |
| **Slow Slave** | `delay 120` | Read Holding Regs (slave 1, addr 0, count 1) | Response received after $\approx 125\ \text{ms}$ | `rsp=+120..ms` |
| **Inter-char Gap** | `gap 2 15 once` | Read Holding Regs (slave 1, addr 0, count 2) | Checksum Error or Frame Error | `ERR=gap` flag on response;<br>`WARN gap violation (silence between t1.5 and t3.5)` |
| **Corrupt CRC** | `badcrc once` | Read Holding Regs (slave 1, addr 0, count 1) | Checksum Error / CRC failure | `CRC=BAD` on response line |
| **No Response (Silent)** | `silent once` | Read Holding Regs (slave 1, addr 0, count 1) | Slave Device Timeout | Single `REQ` line with no matching `RSP` |
| **Forced Exception** | `exc 2 once` | Read Holding Regs (slave 1, addr 0, count 1) | Exception Response: 02 (Illegal Data Address) | `Exception 03 -> 02 (Illegal Data Address)` |
| **Broadcast Write** | `reset` | Write Single Register (slave 0, addr 0, val 0x9999) | No reply (as per Modbus broadcast standard) | `REQ   0  0x06 WriteReg(...) CRC=OK` (no response) |
| **Polite Chatter** | `chatter polite 500` | No master activity | N/A | Periodic unsolicited frames: `?  1 0x04 A304... CRC=OK` |
| **Rude Chatter** | `chatter rude 50` | Master scanning rapidly | Frame collisions / CRC errors | Bus collision warnings in ADAPTER mode; `ERR=frm` or truncated frames in SNIFF |

---

## 7. Traffic Generator Mode (Bench SNIFF Testing)

The firmware includes an autonomous **traffic generator** designed specifically to test RTUtap's SNIFF monitor and host decoder before external RS-485 modules arrive.

### Operation
- **Safety Default:** The generator is **OFF** by default on boot and after reset. It never auto-starts, preventing unintended line pollution when connected to a live bus.
- **Commands:**
  - `gen on <period_ms>`: Enables the generator with the specified repeat period (default `1000` ms, minimum `50` ms).
  - `gen off`: Stops the generator immediately.
  - `status`: Displays generator status and cycle count.
- **Frame Sequence Per Cycle:**
  1. **Request Frame** (time $T$):
     `01 03 00 00 00 01 84 0A` (8 bytes, Read Holding Regs addr=0, count=1).
     - ESP32 console log: `[<ms>] TX [GEN REQ] (8 bytes): 01 03 00 00 00 01 84 0A`
     - RTUtap firmware monitor: `[<ts>] len=8 CRC=OK  01 03 00 00 00 01 84 0A`
     - RTUtap host tool (`rtutap sniff`): `REQ  #0001  1  0x03  ReadHoldingRegs(addr=0, count=1)`
  2. **Response Frame** (starts 20 ms after the START of the request, i.e. at time $T + 20\ \text{ms}$; the request itself lasts 9.2 ms at 9600 8E1 and 5.7 ms at 19200 8N2, so **RTUtap measures about 10.8 ms (9600) or about 15 ms (19200 8N2) between the request END and the response start. That is correct, not an error.** Measured 2026-10-26: 9.78 .. 10.85 ms at 9600 8E1, 14.67 .. 15.42 ms at 19200 8N2):
     `01 03 02 12 34 B5 33` (7 bytes, response value `0x1234`).
     - ESP32 console log: `[<ms>] TX [GEN RSP] (7 bytes): 01 03 02 12 34 B5 33`
     - RTUtap firmware monitor: `[<ts>] len=7 CRC=OK  01 03 02 12 34 B5 33  rsp=+10.8ms` (9600 8E1)
     - RTUtap host tool (`rtutap sniff`): `RSP  #0001  1  0x03  ReadHoldingRegsResp(1 regs: 0x1234)  rsp=10.83ms` (9600 8E1)
  3. **Deliberately Corrupt CRC Frame** (every 5th cycle at time $T + 40\ \text{ms}$):
     `01 03 02 12 34 DE AD` (7 bytes, corrupted CRC `DE AD` instead of `B5 33`).
     - ESP32 console log: `[<ms>] TX [GEN BAD_CRC] (7 bytes): 01 03 02 12 34 DE AD [BAD_CRC]`
     - RTUtap firmware monitor: `[<ts>] len=7 CRC=BAD  01 03 02 12 34 DE AD`
     - RTUtap host tool (`rtutap sniff`): `?    #0002  1  0x03  ReadHoldingRegsResp(...) CRC=BAD [expected B5 33, got DE AD]`

---

## 8. Standalone Core Verification

The portable Modbus core (`modbus_core.cpp`, `modbus_crc.cpp`, `modbus_data.cpp`) has zero Arduino dependencies and is verified with standalone C++ unit tests:

```bash
# Run standalone unit tests in WSL / Linux:
make -C tools/esp32_modbus_slave/test run
```

## Review (Claude, 2026-10-26)

- Written by Antigravity; reviewed and built by Claude: `pio run -d tools/esp32_modbus_slave -e esp32dev` = SUCCESS (RAM 7.0 %, flash 24.4 %); `make -C tools/esp32_modbus_slave/test run` = all unit tests pass. Not yet run on real hardware (no ESP32 board on the bench at review time).
- One bug fixed in `modbus_core.cpp`: the PDU length guards were one byte too small (FC 01-06 needed `pdu_len >= 5`, FC 15/16 needed `>= 6` and `>= 6 + byte_count`), so a frame with a valid CRC but one byte missing read the CRC low byte as a count/value/data byte (and FC 06 / 16 could write it). Regression cases added to `test_malformed_requests` (fail-first confirmed against the old guard).
- Known limits, not changed: a forced exception (`exc`) does not count in `Frames Sent`; frames too short for their function code are dropped silently (a real slave may answer exception 3).
