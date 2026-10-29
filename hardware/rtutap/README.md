# RTUtap — Hardware Design (KiCad 10 Project)

Hardware PCB design for the **RTUtap** device — a non-intrusive RS-485 / Modbus RTU bus analyzer, sniffer, and high-speed USB-to-RS485 adapter featuring hardware frame delineation and microsecond-level response-time measurement.

---

## 1. System Overview

- **SoC (MCU + FPGA):** AGM AG32VF103 / AG32VF303CCT6 (LQFP-48 package):
  - 32-bit RISC-V CPU core running at 100 MHz.
  - Embedded FPGA fabric handling real-time $t_{1.5}$ and $t_{3.5}$ framing, on-the-fly CRC-16 computation, 40-bit microsecond event timestamping, and an event FIFO buffer.
- **Host Interface:** Native Full-Speed USB (TinyUSB CDC, VID:PID `0xCAFE:0x4001`) streaming structured event words or operating as an industrial USB-RS485 adapter.
- **Industrial Interface:** Half-duplex RS-485 with 3.3V transceiver (MAX3485 or compatible), automatic direction control, and transient voltage/ESD surge suppression.

---

## 2. Directory Structure

```text
hardware/rtutap/
├── rtutap.kicad_pro       # KiCad project configuration
├── rtutap.kicad_sch       # Main schematic sheet
├── rtutap.kicad_pcb       # Printed circuit board layout (100% routed, 0 DRC violations)
├── sym-lib-table          # Project symbol library mapping (${KIPRJMOD}/libs/...)
├── fp-lib-table           # Project footprint library mapping (${KIPRJMOD}/libs/...)
├── libs/
│   ├── rtutap.kicad_sym   # Project-local symbol library (AG32VF103 LQFP-48 divided into 4 units)
│   └── rtutap.pretty/     # Custom footprint repository
├── datasheets/            # Reference component datasheets (AG32, MAX3485, LDO, etc.)
├── production/            # Manufacturing outputs (Gerbers, Drill files, BOM, Pick-and-Place)
└── README.md              # Hardware design guidelines and pin allocations
```

---

## 3. Opening the Project in KiCad

1. Install **KiCad 10** (or later).
2. Launch KiCad, select **File $\to$ Open Project...**, and open:
   ```text
   hardware/rtutap/rtutap.kicad_pro
   ```
3. Custom symbol and footprint libraries are locally mapped using the project environment variable `${KIPRJMOD}`:
   - AG32VF103 symbol: `rtutap:AG32VF103_LQFP48` (divided into 4 functional units: Power, Clock/Reset/Boot, Comms, GPIO/ADC).
   - Linked default footprint: `Package_QFP:LQFP-48_7x7mm_P0.5mm`.

---

## 4. Functional Circuit Blocks

### Block 1: AG32VF103 SoC & Decoupling Capacitors
- **Power Rails:** VDD33 (pins 24, 48), VDDA (pin 9), VBAT (pin 1) connected to the 3.3V plane.
- **Decoupling Network:**
  - Each VDD33/VDDA pin has a dedicated 100 nF ceramic capacitor placed immediately adjacent to the pin + a 10 µF bulk ceramic capacitor.
  - VDDA/VSSA analog supply is isolated from digital 3.3V via a Ferrite Bead + 100 nF // 1 µF filter to provide clean power for internal PLL and ADC circuits.
- **Reset:** Active-low NRST pin (pin 7) driven by an RC network (10 kΩ pull-up to 3.3V, 100 nF to GND) and a tactile switch to GND.
- **Boot Configuration:**
  - BOOT0 (pin 44): 10 kΩ pull-down to GND (default Boot from Flash), with header/pads for bootloader selection.
  - IO_BOOT1 (pin 20): 10 kΩ pull-down to GND.

### Block 2: Power Supply & Inrush Protection
- **Input:** 5V DC from USB Type-C connector (VBUS).
- **Protection:** 500 mA resettable PTC fuse (F1) and reverse-polarity / transient suppression clamp.
- **3.3V Regulation:** AMS1117-3.3 (or AP2112K-3.3) linear low-dropout regulator with $\ge 500\text{ mA}$ output capability.
- **Filtering:** 10 µF ceramic capacitors on 5V input, and 10 µF + 100 nF on 3.3V output.
- **Status Indicator:** Power LED connected to 3.3V rail through a 1 kΩ ballast resistor.

### Block 3: RS-485 Transceiver (MAX3485 3.3V)
- **Power:** 3.3V rail (never 5V; AG32 I/O pins are strictly 3.3V logic with 3.6V absolute maximum).
- **Signal Interconnect:**
  - `DI` (Driver Input): Connected to MCU TX $\to$ **PIN_31 (IO_UART0_TX)**.
  - `RO` (Receiver Output): Connected to MCU RX $\to$ **PIN_30 (IO_UART0_RX)**.
  - `DE` + `/RE` (Driver & Receiver Enable): Tied together $\to$ **PIN_41 (GPIO)**.
- **CRITICAL SAFETY RULE:**
  - **Mandatory $4.7\text{ k}\Omega$ pull-down resistor from PIN_41 (DE//RE) to GND**.
  - *Rationale:* During boot-up, reset, and FPGA bitstream loading, AG32 GPIO pins default to an internal weak pull-up ($30\dots 50\text{ k}\Omega$). Without a pull-down resistor, the DE pin would float high ($\sim 3.3\text{V}$), asserting transmission onto the live RS-485 bus for up to $1.64\text{ s}$. A $4.7\text{ k}\Omega$ pull-down establishes a voltage divider holding $V_{DE} \le 0.47\text{ V} < V_{IL(0.8\text{ V})}$, forcing the transceiver into passive Receive mode at all times.
- **Differential Bus Terminals (A / B):**
  - Designed as a **TAP / SNIFFER**, the board defaults to **no termination resistor** (120 Ω resistor marked `DNP` with a selectable jumper) to prevent bus overloading.
  - Surge Protection: SM712 asymmetrical TVS diode array designed specifically for RS-485 $(-7\text{V} \dots +12\text{V})$ common-mode ranges.

### Block 4: USB Type-C Receptacle (USB 2.0 Full-Speed)
- 16-pin Type-C receptacle configured in UFP (Device) mode:
  - Configuration channels CC1 and CC2 each pulled down to GND with individual $5.1\text{ k}\Omega$ resistors.
  - D- connected to **IO_USBDM (PIN_32)** via series 22 Ω damping resistor.
  - D+ connected to **IO_USBDP (PIN_33)** via series 22 Ω damping resistor.
  - Dedicated USBLC6-2SC6 low-capacitance ESD protection IC placed immediately adjacent to the Type-C receptacle.
  - Unpopulated footprint (`DNP`) provided for an optional 1.5 kΩ pull-up on D+ if external pull-up is required.

### Block 5: Clock Sources (Oscillators)
- **HSE:** 8 MHz crystal connected across **OSC_IN (PIN_5)** and **OSC_OUT (PIN_6)** with dual 22 pF load capacitors.
- **LSE (Optional):** 32.768 kHz RTC crystal connected to **OSC32_IN (PIN_3)** and **OSC32_OUT (PIN_4)** with 12 pF load capacitors.

### Block 6: Debug Header & Extensions
- 10-pin IDC header supporting CMSIS-DAP 2-wire JTAG (PIN_34 JTMS, PIN_37 JTCK, 3.3V, GND).

---

## 5. Pin Allocation & Netlist Reference (Chip U1: AG32VF103_LQFP48)

| Functional Group | SoC Pin | Symbol Pin Name | Connected Peripheral / Component | Design Notes |
|---|---|---|---|---|
| **Power** | PIN_24 | VDD33 | 3.3V Power Plane | 100 nF ceramic cap adjacent to pin |
| | PIN_48 | VDD33 | 3.3V Power Plane | 100 nF ceramic cap adjacent to pin |
| | PIN_9 | VDDA | 3.3V Analog Rail | Filtered via Ferrite Bead (+ 100 nF // 1 µF) |
| | PIN_1 | VBAT | 3.3V Power Plane | Tied to 3.3V |
| | PIN_23 | VSS33 | Ground (GND) | Solid connection to ground plane |
| | PIN_47 | VSS33 | Ground (GND) | Solid connection to ground plane |
| | PIN_8 | VSSA | Ground (GND) | Analog ground return |
| **Reset & Boot** | PIN_7 | NRST | Reset circuit (10 kΩ pull-up, 100 nF, switch) | Active-low |
| | PIN_44 | BOOT0 | 10 kΩ pull-down to GND + jumper to 3.3V | Default 0 (Flash boot) |
| | PIN_20 | IO_BOOT1 | 10 kΩ pull-down to GND | Default 0 |
| **Oscillators** | PIN_5 | OSC_IN | 8 MHz Crystal (pin 1) + 22 pF to GND | Primary system clock |
| | PIN_6 | OSC_OUT | 8 MHz Crystal (pin 2) + 22 pF to GND | Primary system clock |
| | PIN_3 | OSC32_IN | 32.768 kHz Crystal (pin 1) + 12 pF to GND | (Optional) RTC clock |
| | PIN_4 | OSC32_OUT | 32.768 kHz Crystal (pin 2) + 12 pF to GND | (Optional) RTC clock |
| **RS-485 Interface** | **PIN_31** | **IO_UART0_TX** | MAX3485 **DI** (Driver Input) | Transmitted data from MCU to bus |
| | **PIN_30** | **IO_UART0_RX** | MAX3485 **RO** (Receiver Output) | Received bus data from transceiver to MCU |
| | **PIN_41** | **PIN_41** (GPIO) | MAX3485 **DE** and **/RE** (tied together) | **Mandatory 4.7 kΩ pull-down to GND** |
| **USB Interface** | PIN_32 | IO_USBDM | 22 Ω $\to$ USB D- (via USBLC6-2SC6) | USB 2.0 Full-Speed native |
| | PIN_33 | IO_USBDP | 22 Ω $\to$ USB D+ (via USBLC6-2SC6) | 22 Ω $\to$ USB D+ (DNP 1.5 kΩ pull-up pad provided) |
| **Debug Interface** | PIN_34 | IO_JTMS | Pin 5 of 10-pin JTAG header | CMSIS-DAP SWD / JTAG TMS |
| | PIN_37 | IO_JTCK | Pin 1 of 10-pin JTAG header | CMSIS-DAP SWD / JTAG TCK |
| | PIN_38 | IO_JTDI | Dedicated expansion pad | Optional JTAG TDI |
| | PIN_39 | IO_JTDO | Dedicated expansion pad | Optional JTAG TDO |
| | PIN_40 | IO_JNTRST | U6 SI — QSPI IO0 | Repurposed for Quad-SPI data line 0 |
| **Flash Interface** | PIN_41 | IO | U6 CLK | Quad-SPI Clock |
| | PIN_42 | IO | U6 /HOLD — QSPI IO3 | Quad-SPI Data 3 |
| | PIN_43 | IO | U6 /CS | Quad-SPI Chip Select |
| | PIN_45 | IO | U6 SO — QSPI IO1 | Quad-SPI Data 1 |
| | PIN_46 | IO | U6 /WP — QSPI IO2 | Quad-SPI Data 2 |
| **User I/O & LEDs** | PIN_21 | PIN_21 | Mode switch bit 0 (MODE0) | Internal pull-up |
| | PIN_22 | PIN_22 | Mode switch bit 1 (MODE1) | Internal pull-up |
| | PIN_25..28 | PIN_25..28 | On-board status LEDs (active low) | Diagnostic and mode indication |
| | PIN_29 | PIN_29 | User push-button SW2 | Diagnostic self-test trigger |

---

## 6. PCB Design Rules & Layout Guidelines (JLCPCB 2-Layer Standard)

- **Layer Count:** 2 Layers (Top Layer, Bottom Layer).
- **Copper Thickness:** 1 oz (35 µm).
- **Track Width & Spacing:**
  - Standard signal tracks: Width $\ge 0.2\text{ mm}$ (8 mil), Clearance $\ge 0.2\text{ mm}$ (8 mil).
  - Power traces (5V VBUS, 3.3V): Width $\ge 0.5\text{ mm} \dots 1.0\text{ mm}$.
  - Vias: Outer diameter $\ge 0.6\text{ mm}$, Drill diameter $\ge 0.3\text{ mm}$.
- **Ground Planes:** Solid ground copper fill on both Top and Bottom layers, tied with stitching vias surrounding high-speed routing corridors.
- **Differential Pairs:**
  - USB D+/D- routed as a symmetrical differential microstrip pair with length difference $\le 0.1\text{ mm}$ (measured: $69\text{ }\mu\text{m}$).
  - RS-485 A/B routed planar on Top layer without layer transitions.
