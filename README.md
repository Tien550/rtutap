# RTUtap — RS485/Modbus Tap Device

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![KiCad](https://img.shields.io/badge/KiCad-10.0-blue.svg)](https://www.kicad.org/)
[![Status](https://img.shields.io/badge/Status-PCB%20Complete-green.svg)]()
[![CI](https://github.com/Tien550/rtutap/actions/workflows/ci.yml/badge.svg)](https://github.com/Tien550/rtutap/actions/workflows/ci.yml)

An open-source, non-intrusive RS485/Modbus RTU bus sniffer, analyzer, and high-speed USB-to-RS485 adapter based on the **AGM AG32VF303CCT6** SoC (integrating a 100 MHz 32-bit RISC-V CPU and an embedded FPGA fabric in an LQFP-48 package).

> **Open-Source Project & Engineering Portfolio:** Complete 2-layer PCB designed with KiCad 10, differential pair signal integrity analysis, schematic reverse-engineered from real AGM AG32 dev-kits, paired with TinyUSB CDC firmware and custom FPGA hardware logic.

---

## 3D Board Visualization (Raytracing View)

![RTUtap 3D Isometric View](hardware/rtutap/rtutap_iso_3d.png)

*RTUtap top isometric view showing the USB Type-C receptacle, AGM AG32 SoC, Quad-SPI Flash memory, MAX3485 transceiver, and Phoenix Contact screw terminal block.*

---

## Key Features

- **Non-Intrusive RS485/Modbus Tap:** Connects passively in parallel to live RS-485 multi-drop buses without disrupting ongoing Master/Slave communication.
- **Hardware $t_{1.5}$ and $t_{3.5}$ Framing on FPGA:** Accurately detects Modbus frame delimiters ($t_{3.5}$ silence) and inter-character gap violations ($t_{1.5}$) in dedicated hardware logic, completely immune to host OS scheduling jitter and USB buffering latencies.
- **Microsecond-Precision Timestamps (40-bit):** Every wire character is tagged with an exact hardware timestamp down to $1\text{ }\mu\text{s}$ resolution, enabling true response-time measurements ($\text{SOF}_{\text{Response}} - \text{EOF}_{\text{Request}}$) of physical slave nodes.
- **On-the-Fly CRC-16 Calculation:** Combinational parallel 8-bit CRC-16 Modbus hardware computation updated on every byte within a single 10 ns clock cycle.
- **Formally Proven DE Safety (Lockout):** Transceiver Driver Enable (DE) logic is mathematically proven via Yosys SAT formal verification (`make prove-de`) to remain locked LOW in monitor mode across all possible flop states, backed by a physical $4.7\text{ k}\Omega$ pull-down resistor to guarantee zero bus disruption during MCU resets or power-on.
- **High-Speed Computer Connectivity:** USB Type-C connection streaming structured 64-bit event words over USB CDC (or operating as a transparent USB-RS485 industrial adapter).
- **8 MB Quad-SPI Flash:** On-board Winbond W25Q64JV high-speed SPI Flash for bitstream storage, firmware execution, and event logging.
- **10-Pin CMSIS-DAP Debug Header:** Hardware flashing and firmware debugging via standard 2-wire JTAG (TCK + TMS).
- **Comprehensive Electrical Protection:** USBLC6-2SC6 ESD protection on USB-C data lines, SM712 asymmetrical TVS diode clamp on RS-485 differential lines, and 500 mA resettable PTC fuse.

---

## Hardware Specifications

| Item | Details |
| :--- | :--- |
| **Main SoC (MCU + FPGA)** | AGM AG32VF303CCT6 (RISC-V RV32IMAFC @ 100 MHz, ~2K LUTs FPGA, 128 KB SRAM, 256 KB Flash) |
| **RS-485 Transceiver** | MAX3485 (or pin-compatible transceiver, operating at 3.3V logic) |
| **External Memory** | Winbond W25Q64JVSSIQ (8 MByte Quad-SPI Flash, up to 104 MHz) |
| **Operating Voltage** | 5V DC via USB-C (Regulated to 3.3V via 1A AMS1117-3.3 LDO) |
| **PCB Dimensions** | $75\text{ mm} \times 50\text{ mm}$, 4 rounded corners with $R = 3\text{ mm}$ |
| **Board Stackup** | 2 Copper Layers (Top / Bottom), standard industrial FR-4 |
| **Host Interface** | USB Type-C 16-pin (USB 2.0 Full-Speed 12 Mbps) |
| **Bus Connector** | Phoenix Contact MKDS 1,5/2-5,08 screw terminal block (5.08 mm pitch) |
| **Debug & Programming** | 10-pin 2.54 mm IDC header (supports CMSIS-DAP / DAP-Link probes) |
| **Circuit Protection** | 500 mA PTC resettable fuse, SM712 TVS diode (RS-485), USBLC6-2SC6 (USB) |

---

## PCB Fabrication Guide (JLCPCB / PCBWay)

All fabrication outputs are verified with 0 DRC errors and packaged ready for manufacturing:  
📦 **[`hardware/rtutap/production/RTUtap_Gerber_v1.0.zip`](hardware/rtutap/production/RTUtap_Gerber_v1.0.zip)**

### Recommended Parameters for JLCPCB Order:

| Parameter | Selection | Notes |
| :--- | :--- | :--- |
| **Base Material** | FR-4 | Standard TG130-140 |
| **Layers** | 2 Layers | Top & Bottom copper |
| **Dimensions** | $75\text{ mm} \times 50\text{ mm}$ | Board mechanical outline |
| **PCB Thickness** | 1.6 mm | Standard thickness |
| **Copper Weight** | 1 oz (35 µm) | Standard copper thickness |
| **Track / Spacing** | Min 0.2 mm (8 mil) / 0.2 mm | DRC verified and clean |
| **Hole Size** | Min 0.3 mm (Via $0.6\text{ mm} / 0.3\text{ mm}$) | Standard mechanical drill |
| **Solder Mask** | Green (or preferred color) | Solder mask layer |
| **Silkscreen** | White | Crisp legibility |
| **Surface Finish** | HASL with lead, LeadFree HASL, or ENIG | Solder pad finish |

You can drag and drop `RTUtap_Gerber_v1.0.zip` directly into the order page at **[JLCPCB](https://jlcpcb.com)**, **[PCBWay](https://www.pcbway.com)**, or preview layers at **[Gerber-Viewer.com](https://gerber-viewer.com)**.

---

## AGM AG32 Chip Information & SMT Assembly Notes (PCBA)

- **About the AG32 SoC:** The AG32VF303CCT6 is manufactured by AGM Micro, integrating a 32-bit RISC-V MCU and an FPGA fabric onto a single silicon die in an LQFP-48 package.
- **SMT Assembly (PCBA) Considerations:**
  - The AGM AG32 chip is typically classified as a **Consigned Part** at western-facing fab houses (JLCPCB/PCBWay allow customer-supplied components or sourcing via Asian distributors like LCSC or Taobao).
  - All remaining components in the [43-component BOM](hardware/rtutap/production/bom.csv) (SMD 0402/0603/0805 resistors, capacitors, 8 MHz crystal, TVS diode, AMS1117-3.3, W25Q64JV, MAX3485) are standard library components readily available in basic/extended catalog stocks.

---

## Repository Structure

```text
rtutap/
├── .github/workflows/          # Automated CI/CD for RTL lint/sim, host pytest, and KiCad ERC/DRC
├── docs/                       # Technical specifications, register maps, and measurement logs
│   ├── SPEC.md                 # Project system specification v1.1
│   ├── technical_overview.md   # Deep technical overview (Saleae captures, formal proof, SoC architecture)
│   ├── ag32_devkit_netlist.md  # Reverse-engineered netlist reference from physical AGM AG32 dev-kit
│   └── bench/                  # Logic analyzer CSV datasets (16 MS/s)
├── hardware/                   # HARDWARE DESIGN (KiCad 10)
│   └── rtutap/
│       ├── rtutap.kicad_pro    # KiCad project configuration
│       ├── rtutap.kicad_sch    # Schematic design
│       ├── rtutap.kicad_pcb    # PCB layout (100% routed, 0 physical DRC errors)
│       ├── libs/               # Custom symbol library for AG32VF103
│       ├── production/         # Complete manufacturing packages
│       │   ├── RTUtap_Gerber_v1.0.zip
│       │   ├── bom.csv         # Bill of Materials (43 components)
│       │   └── gerber/         # 13 standard RS-274X and Excellon drill files
│       ├── rtutap_iso_3d.png   # Isometric 3D raytracing render
│       └── rtutap_top_3d.png   # Top-view 3D raytracing render
├── host/                       # Python host package (rtutap CLI, Modbus decoder, unit tests)
├── platform/ag32/              # Embedded firmware for AG32 MCU (TinyUSB CDC, APB wrapper)
├── rtl/                        # Synthesizable Verilog-2005 FPGA core (baud_gen, auto_de, crc16, fifo...)
├── scripts/                    # Automated testing, synthesis reporting, and bench analysis scripts
├── tb/                         # Simulation testbenches with 204 test cases (cocotb + Verilator)
├── tools/esp32_modbus_slave/   # ESP32 traffic generator & fault-injection slave simulator
├── LICENSE                     # MIT Open-Source License
├── Makefile                    # Makefile driving lint, simulation, SAT proofs, and test targets
└── README.md                   # Main repository overview
```

---

## Technical Documentation Links

- **[Deep Technical Overview (docs/technical_overview.md)](docs/technical_overview.md):** Detailed system architecture, bench test figures from Saleae logic analyzer, and 100% mutation test results (591/591 mutants killed).
- **[System Specification (docs/SPEC.md)](docs/SPEC.md):** Complete specifications for RTL modules, APB register maps, and USB protocol.
- **[KiCad Hardware Design Guide (hardware/rtutap/README.md)](hardware/rtutap/README.md):** Detailed walkthrough of KiCad 10 setup, pin allocation, and PCB design constraints.
- **[AG32 Dev-Kit Netlist Reference (docs/ag32_devkit_netlist.md)](docs/ag32_devkit_netlist.md):** Hardware netlist verified via continuity testing on physical AGM AG32 dev-kits.

---

## License

This project is licensed under the **[MIT License](LICENSE)** — see the `LICENSE` file for details.
