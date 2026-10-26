# RTUtap Troubleshooting Guide

This guide documents the real physical failure modes and software traps encountered during the design, bench-testing, and field operation of RTUtap, complete with symptoms, root-cause analyses, and verified fixes.

---

## 1. Line Low Long Condition (`WARN line_low_long asserted`)

### Symptom
- Host tool logs: `WARN line_low_long asserted (RO held low >= t3.5)`.
- No valid Modbus frames are received; bus traffic is completely silent or reports framing errors.

### Root Cause
RS-485 is a differential bus where a logic 1 (**Mark**) corresponds to $V_A - V_B > +200\text{ mV}$, and logic 0 (**Space**) corresponds to $V_A - V_B < -200\text{ mV}$. If the transceiver output `RO` sits at logic 0 continuously for $\ge t_{3.5}$, the FPGA hardware detects an invalid idle condition:
1. **Reversed A/B Polarity:** Line A connected to transceiver B pin, and line B connected to transceiver A pin.
2. **Missing Fail-Safe Biasing:** The bus has termination resistors (120 Ω) but no fail-safe bias resistors ($560\dots 680\text{ }\Omega$ pull-up to 5V on A, pull-down to GND on B). When no transmitter drives the bus, termination pulls $V_A - V_B \to 0\text{ V}$. Without fail-safe bias, some transceivers drift to logic 0.
3. **Physical Short Circuit:** Differential line A shorted to B or shorted to GND.

### Fix
1. **Check Polarity with a Multimeter:** Measure DC voltage across A and B while the bus is idle. You must see $V_A > V_B$ (differential voltage $\ge +200\text{ mV}$). If $V_A < V_B$, swap lines A and B.
2. **Add Fail-Safe Bias Resistors:** Ensure the master or end node provides pull-up on A and pull-down on B.
3. **Verify Jumper:** In Phase 7a self-test, grounding PIN_16 deliberately triggers this warning to verify the detector.

---

## 2. Stale Bus Configuration After Mode Switching

### Symptom
- Switching from an ADAPTER session back to SNIFF produces garbled frames, CRC errors, or incorrect character spacing.
- The host tool displays frames with unexpected lengths or framing errors.

### Root Cause
The FPGA hardware baud generator and parity decoder registers retain the last programmed line coding (e.g., 19200 8N2) configured during the ADAPTER session. If an application begins sniffing at 9600 8E1 without updating the FPGA registers, the hardware attempts to decode the bus with mismatched timings.

### Fix
1. **Check the Startup Banner:** When connecting via `rtutap sniff`, the firmware outputs the current active configuration:
   ```text
   [device] == mode SNIFF (text) ==
   [device] BUS CONFIG: 9600 8E1 (t1.5=1718 us, t3.5=4010 us)
   ```
2. **Use `--bus-baud` / `--bus-parity`:** Specify the desired line configuration when invoking `rtutap sniff`:
   ```bash
   rtutap sniff --port COM21 --bus-baud 9600 --bus-parity E --bus-stop 1
   ```
   This sends the `@CFG` command to synchronize the FPGA hardware registers before capturing.

---

## 3. Transceiver DE Floating High During Reset (Bus Jamming)

### Symptom
- Resetting or flashing the AG32 board interrupts active Modbus traffic across the entire RS-485 bus.
- Other slave nodes on the line experience transmission collisions or timeout errors whenever RTUtap power cycles.

### Root Cause
During power-on reset, manual reset button hold, and FPGA bitstream loading ($\approx 1.64\text{ s}$ total window), AG32 microcontroller I/O pins default to high-impedance with weak internal pull-up resistors ($30\dots 50\text{ k}\Omega$). Without an external pull-down resistor, PIN_18 (DE) floats up toward 3.3 V. This turns on the MAX3485 differential output stage, driving the bus and causing collisions (`docs/hw_test.md` §6.1).

### Fix
- **Install a Mandatory $1\text{ k}\Omega \dots 5\text{ k}\Omega$ Pull-Down Resistor:**  
  Connect a $5\text{ k}\Omega$ resistor between PIN_18 (DE) and GND.
  - Worst-case voltage divider with $30\text{ k}\Omega$ internal pull-up:
    $$V_{\text{DE}} = 3.3\text{ V} \times \frac{5\text{ k}\Omega}{30\text{ k}\Omega + 5\text{ k}\Omega} \approx 0.47\text{ V}$$
  - Since $0.47\text{ V} < V_{IL(\max)} (0.8\text{ V})$, the MAX3485 remains safely in receive mode (DE disabled).
  - *Warning:* A $10\text{ k}\Omega$ resistor is **NOT** strong enough ($3.3\text{ V} \times \frac{10}{40} = 0.825\text{ V} > 0.8\text{ V}$).

---

## 4. Host Writing Faster Than Bus Line Rate (Frame Merging)

### Symptom
- When sending rapid back-to-back Modbus requests over USB, the slave only receives the first request or ignores the transmission entirely.
- Logic analyzer reveals one abnormally long DE pulse containing multiple requests merged together without $t_{3.5}$ idle spacing.

### Root Cause
The USB Full-Speed link transfers data at up to 12 Mbit/s, while RS-485 at 9600 baud transmits at only 960 bytes/second. If host software writes a second frame into the TX FIFO before the first frame has completed and before the $t_{3.5}$ line silence has elapsed, the FPGA hardware sees consecutive characters in the FIFO and holds DE continuously asserted.

### Fix
1. **Respect Inter-Frame Silence:** Enforce a delay of at least $t_{3.5}$ plus transaction turn-around time between successive requests ($\ge 17\text{ ms}$ for UART, $\ge 9\text{ ms}$ for USB).
2. **Wait for `TX_DONE`:** In custom host code, await the `TX_DONE` event notification before submitting the next frame.
3. **Use `rtutap send`:** The `rtutap send` tool automatically respects response timeouts and inter-frame spacing.

---

## 5. Transceiver with /RE Tied to DE (Echo Loss)

### Symptom
- In ADAPTER mode, firmware or host logs report `TX_DONE flags=echo_missing`.
- The sniffer does not see its own transmitted bytes on the RX line.

### Root Cause
Many low-cost MAX3485 breakout boards tie `/RE` (Receiver Enable, active low) directly to `DE` (Driver Enable, active high) so both are driven by a single GPIO pin (PIN_18). When transmitting:
- DE is driven HIGH $\to$ driver is enabled.
- /RE is simultaneously driven HIGH $\to$ receiver is disabled.
- Consequently, the receiver output pin `RO` floats or sits idle during transmission, preventing the FPGA from checking loopback echo on the wire.

### Fix
- If your transceiver module has `/RE` and `DE` tied together, `flags=echo_missing` is expected and harmless. The FPGA hardware handles this gracefully and will not abort transmission unless collision avoidance is enabled.
- If physical wire-echo verification is required, cut the jumper or use a transceiver module with independent `/RE` and tie `/RE` permanently to GND (enabling receiver continuously).

