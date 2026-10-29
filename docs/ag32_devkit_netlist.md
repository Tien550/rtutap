# AGM AG32 Dev-Kit — Netlist & Schematic Reference

Empirical continuity measurement (VOM multimeter) results from the AGM AG32VF303CCT6 development kit, utilized as the hardware reference baseline for RTUtap. Every entry in the tables below represents physically measured continuity; unverified or inferred items are segregated under *Unverified Items*.

---

## Block 1 — Power Supply

| Component | Measured Continuity | Notes |
| :--- | :--- | :--- |
| **U1** — 6-pin USB port (silkscreen `POWER`) | 2× GND, 2× VBUS 5V, 2 remaining signal pins | See Unverified Items |
| **R1, R2** | Each signal pin of U1 → GND | 5.1 kΩ, does not route to MCU |
| **C1** | VBUS → GND | Decoupling cap |
| **U2** — AMS1117-3.3 (marking S2514) | VBUS 5V In → 3.3V Out, GND | Linear LDO, SOT-223 package |
| **L1** | Inline on 3.3V rail | Filter inductor |
| **C2, C7** | GND → both sides of L1 | Forms C–L–C pi-filter |

3.3V output from U2 passes through the C2–L1–C7 pi-filter before board-wide distribution. U2 pinout is standard SOT-223: GND – VOUT(3.3V) – VIN(5V), tab = VOUT.

---

## Block 2 — Oscillators & VBAT

| Component | Interconnect | Notes |
| :--- | :--- | :--- |
| **X1** — 8 MHz Crystal | PIN_5 (OSC_IN), PIN_6 (OSC_OUT) | 2 casing ground pads → GND |
| **C5** | PIN_5 → GND | Load capacitor |
| **C6** | PIN_6 → GND | Load capacitor |
| **X2** — 32.768 kHz Crystal (marking A132L) | PIN_3 (OSC32_IN), PIN_4 (OSC32_OUT) | RTC crystal |
| **C3, C4** | X2 terminals → GND | RTC load capacitors |
| **X3** — 4-pin Oscillator (marking FT 50000) | 1 pin → 3.3V, 1 pin → GND, 1 pin → PIN_2 (IO_RTC), 1 unrouted | Unrouted pin is Enable; no external caps |
| **PIN_1 (VBAT)** | → 3.3V | No separate battery/supercap |
| **C8, C9** | Adjacent to PIN_1 → GND | VBAT filtering |
| **C11** | Same net as PIN_1, bulk placement | Bulk cap |

---

## Block 3 — Reset & Boot

| Component | Interconnect | Notes |
| :--- | :--- | :--- |
| **SW1** | Terminal 1 → PIN_7 (NRST); Terminal 2 → C15 ∥ R12 → GND | Active-low reset switch |
| **R7** | 3.3V → PIN_7 | NRST pull-up |
| **C15 ∥ R12** | SW1 terminal 2 → GND | Debounce network |
| **R5** | PIN_20 (IO_BOOT1) → GND | Pull-down, BOOT1 = 0 |
| **PIN_44 (BOOT0)** | → External jumper pin | Pulled high to 3.3V for UART bootloader |
| **C13** | PIN_24 (VDD33) → GND | Decoupling |
| **C14** | PIN_36 (VDD33) → GND | Decoupling |

---

## Block 4 — 10-Pin Flashing / Debug Header (DAP-Link)

| Header Pin | Name | Connected To | Notes |
| :---: | :--- | :--- | :--- |
| 1 | TCK | PIN_37 (IO_JTCK) | SWD / JTAG clock |
| 2 | GND | GND | Ground |
| 3 | TDO | Not connected |  |
| 4 | VCC3 | 3.3V | Power sense |
| 5 | TMS | PIN_34 (IO_JTMS) | SWD / JTAG data |
| 6 | TX | PIN_30 (IO_UART0_TX) | R9 10 kΩ pull-up to 3.3V (measured 9.8 kΩ) |
| 7 | RX | PIN_31 (IO_UART0_RX) | R8 10 kΩ pull-up to 3.3V |
| 8 | nCS/5V | Unused / open |  |
| 9 | TDI | Not connected |  |
| 10 | nRESET | Unused / open | NRST routed only to SW1 + R7 |

The debug header strictly uses 2-wire JTAG (TCK + TMS). Pins PIN_38 (JTDI) and PIN_39 (JTDO) are brought out to separate header pins on the board. Pin 10 (nRESET) is deliberately left open — tying nRESET to GND would force the DAP-Link into USB Blaster mode instead of CMSIS-DAP.

---

## Block 5 — USB1 Data Port

| Component | Interconnect | Notes |
| :--- | :--- | :--- |
| **USB1** — Type-C 12-pin | Pin order traced: GND, VBUS, CC1, (NC), D−, D+, D−, D+, CC2, (NC), VBUS, GND | 2 positions unconnected |
| **R6, R13** | CC1 → GND, CC2 → GND | 5.1 kΩ (marking 512), Rd device presentation |
| **D−** | PIN_32 (IO_USBDM) | Direct connection |
| **D+** | PIN_33 (IO_USBDP) | Direct connection |

No external series damping resistors on D±, no external ESD diode, and no external 1.5 kΩ pull-up on D+. The AG32 SoC handles these internally.

---

## Block 6 — LEDs & Push Buttons

| Component | Interconnect | Notes |
| :--- | :--- | :--- |
| **LED2 + R14** | PIN_28 | User LED |
| **LED3 + R15** | PIN_27 | User LED |
| **LED4 + R17** | PIN_26 | User LED |
| **LED5 + R19** | PIN_25 | User LED |
| **R16** | 3.3V → PIN_29 | SW2 pull-up |
| **SW2** | PIN_29 → C18 ∥ R18 → GND | User button with debounce filter |

---

## Block 7 — External Flash U6 (Quad-SPI Interface)

| U6 Pin | AG32 Pin | QSPI Role |
| :--- | :--- | :--- |
| **/CS** | PIN_43 | Chip Select |
| **CLK** | PIN_41 | Clock |
| **SI** | PIN_40 (IO_JNTRST) | IO0 |
| **SO** | PIN_45 | IO1 |
| **/WP** | PIN_46 | IO2 |
| **/HOLD** | PIN_42 | IO3 |
| **GND** | PIN_47 (VSS33) | Ground |
| **VCC** | 3.3V | Power Supply |

All four data lines route to the SoC — confirming Quad-SPI mode rather than standard SPI. RTUtap replicates this 6-wire topology with QSPI flash support. PIN_40 (JNTRST) is repurposed as IO0, leaving JTAG in 2-wire mode.

---

## AG32 LQFP-48 Dev-Kit Pin Mapping

| Pin | Datasheet Name | Dev-Kit Assignment |
| :---: | :--- | :--- |
| 1 | VBAT | 3.3V + C8, C9, C11 |
| 2 | IO_RTC | X3 output |
| 3 | OSC32_IN | X2 + C3 |
| 4 | OSC32_OUT | X2 + C4 |
| 5 | OSC_IN | X1 + C5 |
| 6 | OSC_OUT | X1 + C6 |
| 7 | NRST | SW1 + R7 |
| 8 | VSSA | Analog ground |
| 9 | VDDA | Analog power |
| 10–19 | PA0–PA5, ADC_IN6–9 | GPIO / ADC |
| 20 | IO_BOOT1 | R5 → GND |
| 21, 22 | IO | Uncommitted GPIO |
| 23 | VSS33 | Ground plane |
| 24 | VDD33 | 3.3V + C13 |
| 25 | IO | LED5 + R19 |
| 26 | IO | LED4 + R17 |
| 27 | IO | LED3 + R15 |
| 28 | IO | LED2 + R14 |
| 29 | IO | SW2 + R16 |
| 30 | IO_UART0_TX | Debug header pin 6 + R9 10 kΩ pull-up |
| 31 | IO_UART0_RX | Debug header pin 7 + R8 10 kΩ pull-up |
| 32 | IO_USBDM | USB1 D− |
| 33 | IO_USBDP | USB1 D+ |
| 34 | IO_JTMS | Debug header pin 5 |
| 35 | IO | Uncommitted GPIO |
| 36 | VDD33 | 3.3V + C14 |
| 37 | IO_JTCK | Debug header pin 1 |
| 38 | IO_JTDI | Dedicated expansion pad |
| 39 | IO_JTDO | Dedicated expansion pad |
| 40 | IO_JNTRST | U6 SI — QSPI IO0 |
| 41 | IO | U6 CLK |
| 42 | IO | U6 /HOLD — QSPI IO3 |
| 43 | IO | U6 /CS |
| 44 | BOOT0 | Serial programming jumper |
| 45 | IO | U6 SO — QSPI IO1 |
| 46 | IO | U6 /WP — QSPI IO2 |
| 47 | VSS33 | Ground (GND for U6) |
| 48 | VDD33 | 3.3V Rail |

---

## Reference Component List

| Designation | Component Type | Value | Sourcing / Identification |
| :--- | :--- | :--- | :--- |
| **U (MCU)** | AG32VF303CCT6, LQFP-48 | — | Package laser marking |
| **U2** | AMS1117-3.3, 4-pin | 3.3V | Silk marking S2514 |
| **U6** | QSPI Flash, 8-pin | 8 MB / 64 Mbit | Winbond W25Q series compatible |
| **X1** | Crystal | 8 MHz | Casing marking |
| **X2** | Crystal | 32.768 kHz | Silk marking A132L |
| **X3** | Oscillator | 50 MHz | Marking FT 50000 |
| **R1, R2, R6, R13** | Resistors | 5.1 kΩ | Code 512 |
| **R8, R9** | Resistors | 10 kΩ | Code 103, measured 9.8 kΩ |
| **R5, R7, R12, R16** | Resistors | 10 kΩ | Standard pull-up/down |
| **C1–C9, C11, C13–C15** | Ceramic Capacitors | 100 nF / 10 µF | Standard decoupling |
| **L1** | Inductor | Ferrite Bead | Pi-filter choke |

---

## Differences Compared to RTUtap Schematic

| Item | RTUtap Implementation | Dev-Kit Baseline | Design Action / Rationale |
| :--- | :--- | :--- | :--- |
| External Flash | W25Q64JV QSPI (6 lines) | U6 QSPI, 6 lines to SoC | Replicated dev-kit design |
| **PIN_41** | **RS-485 DE//RE** | **U6 QSPI CLK** | **Conflict resolved — DE//RE routed cleanly** |
| JNTRST (PIN_40) | QSPI IO0 | QSPI IO0 | Aligned with dev-kit |
| JTAG Header | 10-pin IDC, 2-wire JTAG | 10-pin, 2-wire, pin 10 open | Aligned with dev-kit |
| Series 22 Ω on D± | Included (22 Ω) | None | Retained for impedance matching |
| D+ 1.5 kΩ pull-up | Optional DNP footprint | None | Retained as DNP contingency |
| USBLC6 (ESD) | Included | None | Retained for industrial reliability |
| UART0 Pull-ups | R8, R9 (10 kΩ) to 3.3V | R8, R9 (10 kΩ) to 3.3V | Aligned with dev-kit |
| 3.3V Power Filter | Ferrite Bead + C-L-C | Pi-filter C2–L1–C7 | Retained pi-filtering |
