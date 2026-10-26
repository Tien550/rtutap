# Third-party material in this repository

The project's own files are MIT-licensed (`LICENSE`). The files below come from other sources and keep their licences. Status 2026-10-26.

| Files | Origin | Licence | Notes |
|---|---|---|---|
| `platform/ag32/rtutap_sniff/src/usb_descriptors.c`, `platform/ag32/rtutap_sniff/src/tusb_config.h`, and the same two files under `platform/ag32/trial/ag32_usb_cdc/src/` | TinyUSB (`examples/device/cdc_msc`, via the AgRV TinyUSB package `framework-agrv_tinyusb`), Copyright (c) 2019 Ha Thach (tinyusb.org) | MIT | The MIT header stays in each file; the project-specific edits (single CDC interface, RTUtap strings and VID/PID, 2 KB FIFOs, serial string hook) are marked in comments. Licence text: `LICENSES/TinyUSB-MIT.txt`. |
| `platform/ag32/rtutap_sniff/src/rtutap_usb_link.c` (callback structure), `platform/ag32/trial/ag32_usb_cdc/src/main.c`, `platform/ag32/trial/ag32_usb_timing/src/main.c` | Written for this project, structured after the TinyUSB / AgRV SDK `usb/cdc_msc` example | MIT (project) | Calls the TinyUSB and AG32 SDK APIs; no SDK source is copied. |
| `platform/ag32/rtutap_sniff/logic/ahb2apb.v` and the identical copies in `platform/ag32/trial/*/logic/` | AHB-to-APB bridge from the AgRV PlatformIO platform examples (`platforms/AgRV/examples/ahb_slave/logic/ahb2apb.v`, byte-identical, checked by hash) | **Apache-2.0**, as declared by that platform (`platforms/AgRV/platform.json`: `"license": "Apache-2.0"`). The file itself carries no header; a notice header was added to our copies (comment only, no logic change). | **The vendor's own terms (AG32 SDK / AgRV platform distribution, datasheet licence) were not separately reviewed.** Licence text: `LICENSES/Apache-2.0.txt`. |

## Not in this repository (build-time dependencies)

- **AG32 SDK** (`framework-agrv_sdk`, headers such as `system.h`, `uart.h`, `flash.h`), the AgRV PlatformIO platform, the Supra / Yosys logic flow and the DAP-Link firmware: installed separately by the AG32 tool distribution; nothing from them is committed (`.gitignore`, CLAUDE.md git rule). The SDK package carries no licence file; the platform declares Apache-2.0. Their terms were not reviewed.
- **Tool-generated files** of the AG32 flow (`*.asf`, `*.sdc`, `*.vex`, `*.hx`, generated top-level `.v`, bitstreams) are not tracked.
- **Python host tool**: depends on `pyserial` (BSD-3-Clause), installed by `pip`, not vendored.
- **ESP32 simulator** (`tools/esp32_modbus_slave/`): builds against the PlatformIO `espressif32` platform / Arduino core (LGPL-2.1 / Apache-2.0 parts), installed by PlatformIO, not vendored.
- **AG32 datasheet** (`AG32_DATASHEET_202303.pdf`) and the vendor flash image: not redistributed (`backups/` is git-ignored). `docs/ag32/` contains our own notes about them.

## Before the first public push

- [ ] Owner decision: confirm the copyright holder line in `LICENSE` ("Tri", year 2026).
- [ ] Review the vendor's own terms for `ahb2apb.v` and the TinyUSB package as shipped by AGM (or replace `ahb2apb.v` by an own bridge): evidence, options and a draft question to the vendor in [docs/vendor_licence_question.md](docs/vendor_licence_question.md); on hold by the owner's decision.
- [ ] pid.codes PID before the repository goes public / the firmware is given to others: drafted in [docs/pid_codes_request.md](docs/pid_codes_request.md), not submitted.
