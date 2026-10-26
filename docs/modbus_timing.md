# Modbus RTU Timing Architecture & Real-World Measurements

This document explains the physical timing rules governing Modbus RTU over RS-485, detailing how RTUtap's FPGA hardware detects frame boundaries, enforces inter-character spacing, controls transceiver driver enable (DE), and measures slave response times with microsecond precision. Real-world bench captures from [`docs/bench/`](bench/) illustrate each concept.

---

## 1. Modbus RTU Timing Standards

The Modbus Serial Line Protocol and Implementation Guide (V1.02, §2.5.1.1) defines two critical timing parameters:

1. **$t_{3.5}$ (Frame Delineation Silence):**
   - A frame starts and ends with a silent bus interval of at least $3.5$ character times.
   - Any character received after $\ge t_{3.5}$ silence is recognized as the start of a new frame.
2. **$t_{1.5}$ (Maximum Inter-Character Gap):**
   - The silence interval between consecutive characters within the same frame must never exceed $1.5$ character times.
   - If a gap between characters exceeds $t_{1.5}$ but remains below $t_{3.5}$, a **gap violation** occurs, and the frame must be rejected.

### Baud-Rate Dependent vs. Fixed Timing Rules

| Parameter | Baud Rate $\le 19,200$ Baud | Baud Rate $> 19,200$ Baud (e.g. 38400, 57600, 115200) |
|---|---|---|
| **Character Time ($T_{\text{char}}$)** | $N_{\text{bits}} / \text{Baud}$ (e.g. $11 / 9600 = 1145.83\text{ µs}$) | $N_{\text{bits}} / \text{Baud}$ (e.g. $11 / 115200 = 95.49\text{ µs}$) |
| **Inter-character Limit ($t_{1.5}$)** | $1.5 \times T_{\text{char}}$ (e.g. **$1718.75\text{ µs}$** at 9600 8E1) | **Fixed $750\text{ µs}$** |
| **Frame Boundary Silence ($t_{3.5}$)** | $3.5 \times T_{\text{char}}$ (e.g. **$4010.42\text{ µs}$** at 9600 8E1) | **Fixed $1750\text{ µs}$ ($1.75\text{ ms}$)** |

> [!NOTE]
> Why does the standard fix $t_{1.5} = 750\text{ µs}$ and $t_{3.5} = 1750\text{ µs}$ above 19200 baud?  
> At 115200 baud, $3.5 \times 95.5\text{ µs} = 334\text{ µs}$. On traditional microcontroller software architectures with interrupt latency and OS scheduler jitter, a 334 µs inter-character timeout leads to false frame fragmentation. The fixed values ensure reliable operation on software implementations while preserving bus efficiency.

---

## 2. Bus Timing Diagram: Transactions & Gaps

```text
RS-485 Line Level:
Mark (1)  ---+          +---+---+---+---+---+--+             +---+---+---+---+---+--+             +---------
             |  Byte 0  |      Byte 1 (CRC)    |  Bus Idle   |    Response Byte 0   |  Bus Idle   | Next Req
Space (0)    +----------+                      +-------------+                      +-------------+
Timing:      |<-Tchar-->|                      |<- t3.5 min->|                      |<- t3.5 min->|
             |<------- Request Frame --------->|             |<--- Response Frame ->|
             |                                 |             |
             SOF(Req)                          EOF(Req)      SOF(Rsp)               EOF(Rsp)
                                               |<----------->|
                                                Response Time
```

### Character Pitch & Gap Violations
Within a frame:
- **Normal Pitch:** Characters follow back-to-back with zero or negligible idle time:
  $$\text{Pitch} = T_{\text{char}} + T_{\text{idle}}, \quad \text{where } T_{\text{idle}} \le t_{1.5}$$
- **Gap Violation:** If $t_{1.5} < T_{\text{idle}} < t_{3.5}$, RTUtap asserts `BYTE_FLAG_GAP_VIOLATION_BEFORE` and logs `WARN gap violation`.
- **Premature Frame Splitting:** If $T_{\text{idle}} \ge t_{3.5}$, the receiver closes the frame immediately and marks EOF. If fewer than 4 bytes were collected, an `EOF_FLAG_TOO_SHORT` is flagged.

---

## 3. Physical Transceiver Timing: Driver Enable (DE) Lead & Tail

Half-duplex RS-485 transceivers (such as the MAX3485) require the transmitter driver enable (DE) signal to be asserted during transmission and released immediately afterward to permit incoming responses.

```text
DE Pin:   ______/----------------------------------------------------------------\_______
                |<-- lead -->|                                      |<-- tail -->|
TX Pin:   -------\           /---\           /-----------------------\           /-------
                 | Start Bit |   | Data Bits | Stop Bit              | (Line Mark)
```

In RTUtap's FPGA hardware (`rtl/auto_de.v`):
- **DE Lead:** Asserted 1 tick16 ($1/16$ of a bit period) before the start bit falling edge leaves the shifter, ensuring the transceiver differential output stage is fully energized and stable before the start bit transitions.
- **DE Tail:** Held active through the stop bit plus 1 tick16 after the final stop bit leaves the shifter, guaranteeing the last stop bit is not truncated before the transmitter returns to high impedance.

### Real Measurements from Bench Captures

| Parameter | Baud Rate | Nominal (1 tick16) | Measured (`docs/bench/`) | Capture File |
|---|---|---|---|---|
| **DE Lead** | 9600 baud | $6.51\text{ µs}$ | **$6.8\dots 13.0\text{ µs}$** | `2026-10-26_usb_adapter_qmodmaster.csv` |
| **DE Tail** | 9600 baud | $6.51\text{ µs}$ | **$6.6\dots 6.7\text{ µs}$** | `2026-10-26_usb_adapter_qmodmaster.csv` |
| **DE Lead** | 115200 baud | $0.54\text{ µs}$ | **$0.8\dots 0.9\text{ µs}$** | `2026-10-26_usb_linecoding.csv` |
| **DE Tail** | 115200 baud | $0.54\text{ µs}$ | **$0.57\dots 0.58\text{ µs}$** | `2026-10-26_usb_linecoding.csv` |
| **Pitch** | 9600 8E1 | $1152.3\text{ µs}$ | **$1152\dots 1153\text{ µs}$** | `2026-10-26_adapter_fixed.csv` |

```bash
# Verify these figures directly:
rtutap analyze docs/bench/2026-10-26_adapter_fixed.csv --tx 0 --de 1 --baud 9600 --parity E --stop 1
```

---

## 4. Slave Response Time Measurement

The slave response time is defined strictly as:
$$\Delta t_{\text{response}} = \text{SOF}(\text{Response}) - \text{EOF}(\text{Request})$$

Where:
- $\text{EOF}(\text{Request})$ is the hardware timestamp of the end of the request frame's stop bit.
- $\text{SOF}(\text{Response})$ is the hardware timestamp of the start bit falling edge of the slave's reply.

### Why Software-Measured Response Times Are Inaccurate
In generic USB-to-RS485 adapters, character timestamps are applied by host operating system drivers when the USB CDC packet arrives:
- Host USB micro-frame scheduling introduces $125\text{ µs}$ to $1000\text{ µs}$ jitter.
- OS thread preemption can stall buffer reads by multiple milliseconds.
- USB packet aggregation delays reporting until the USB buffer reaches a threshold or flushes on a timer.

RTUtap bypasses the operating system entirely for measurement:
A **40-bit microsecond counter running at 100 MHz** in FPGA logic tags the incoming start bit on pin `PIN_16 (RO)` directly. In `docs/phase7a_selftest_log.txt`, the internal loopback responses are measured at exactly:
$$20.31\text{ ms} \dots 20.34\text{ ms}$$
(later USB run: 20.299 … 20.345 ms). The firmware schedules the response 20 ms after the request, so the spread of about 40 µs is the firmware loop's scheduling jitter plus its fixed ~0.3 ms latency, not timestamp error; the timestamps themselves have 1 µs resolution. (Corrected in review: the earlier text claimed "exactly 20.312 … 20.345 ms with sub-microsecond variance".)

---

## 5. Bus-Held-Low Diagnostic (`line_low_long`)

A healthy RS-485 bus idles in the **Mark (logic 1)** state due to fail-safe pull-up/pull-down bias resistors or transceiver idle drive.

If the differential lines $A$ and $B$ are reversed, shorted to ground, or un-biased when termination is present:
- Receiver output `RO` sits continuously at logic 0 (**Space**).
- A naive receiver would misinterpret this as a continuous stream of `0x00` characters with framing and break errors.
- RTUtap's FPGA hardware includes a dedicated hardware monitor: if `RO` remains low continuously for $\ge t_{3.5}$, it suppresses false character reception and asserts `line_low_long`.
- When the bus rises back to logic 1, a `line_low_long cleared` event is fired.

