# Requesting a USB PID from pid.codes (draft, NOT submitted)

Status 2026-10-26: **prepared, nothing sent.** Reason to wait: the requirements below need a **public** repository, and the repository is private.

## What it is
Every USB device has a vendor id (VID) and a product id (PID). RTUtap uses **VID 0xCAFE / PID 0x4001**, a test pair from the AG32 / TinyUSB examples that belongs to nobody (the on-board DAP-Link uses `CAFE:1001` as well). Another device with the same pair can get RTUtap's driver or settings in Windows (`usbser` remembers a COM port per VID, PID and serial number). [pid.codes](https://pid.codes) gives open-source projects a PID under the shared **VID 0x1209** for free, by pull request.

## Requirements (from https://pid.codes/howto/, read 2026-10-26)
| Requirement | RTUtap today |
|---|---|
| Publicly available source repository | **not yet** (the GitHub repository `Tien550/rtutap` is private) |
| Modifiable PCB design files and / or source code for a device with a USB interface | source code: yes (firmware `platform/ag32/rtutap_sniff`); PCB: `hardware/` is an empty KiCad skeleton |
| Recognised open-source (and, for hardware, open-hardware) licence, with a `LICENSE` file in the repository | MIT `LICENSE` is in the repository; hardware licence: none yet. "If your project involves only one of them we may ask for justification": the PCB is not designed yet, so the request should say so |
| Pull requests that do not follow the rules are rejected | follow the steps below exactly |

## Steps (the maintainer does 1, 2 and 6; the files for 3-5 are drafted below)
1. Make the repository **public** (GitHub, Settings, Danger Zone) after the pre-push list is settled.
2. Fork `pidcodes/pidcodes.github.com` on GitHub.
3. Add `org/<orgname>/index.md` (no spaces in the directory name) - draft A.
4. Pick a PID that is not in use on the list https://pid.codes/1209/ (not in the reserved ranges 0xxx and 1xxx; **check again on the day, numbers get taken**) and add `1209/<PID>/index.md` - draft B.
5. Commit with a descriptive message and open the pull request. Wait for the merge (it is reviewed by hand).
6. After the merge, change the repository as listed in the last section.

## Draft A: `org/<orgname>/index.md`
```
---
layout: org
title: <name shown in the directory>
site: https://github.com/Tien550
---
RTUtap is an open-source RS-485 Modbus RTU bus analyzer and USB-RS485 adapter project (FPGA + RISC-V MCU), developed by <owner name>.
```
`<orgname>` and the title are the maintainer's choice (a person's name is accepted).

## Draft B: `1209/<PID>/index.md`
```
---
layout: pid
title: RTUtap Modbus tap
owner: <orgname>
license: MIT
site: https://github.com/Tien550/rtutap
source: https://github.com/Tien550/rtutap
---
RTUtap is a Modbus RTU bus analyzer and USB-to-RS485 adapter built on an AGM AG32VF303 (RISC-V MCU with an embedded FPGA). The device is a USB CDC (virtual COM port, TinyUSB, full speed) that shows the frames of an RS-485 bus as text (monitor mode), forwards raw frames to the bus (adapter mode) or runs an internal self-test (loopback). Firmware (C, TinyUSB), FPGA logic (Verilog-2005), host tool (Python) and simulation / formal proofs are in the repository; the PCB design is in preparation (KiCad, `hardware/`).
```
Note: pid.codes prefixes the title with the organisation name; do not repeat it in `title`.

## After the PID is granted: what to change in this repository
| What | File |
|---|---|
| The descriptors: `USB_VID` 0x1209, `USB_PID` the new number (also the strings are already "RTUtap" / "RTUtap Modbus tap") | `platform/ag32/rtutap_sniff/src/usb_descriptors.c` |
| Port detection by VID:PID in the host tool: **accept both** `CAFE:4001` (boards flashed with the development firmware) and the new pair | `host/src/rtutap/cli.py` (`find_port`, `cmd_ports`), `host/tests/test_cli.py` |
| Bench helpers | `scripts/usb_bench.py` (`find_port`), `scripts/usb1_test.ps1` (trial CDC, may stay `CAFE:4001`) |
| Documentation of the pair | `README.md`, `docs/host_protocol.md`, `docs/host_tool.md`, `docs/usb_link.md`, `docs/usb1_feasibility.md`, `docs/pre_push_checklist.md` (tick the item) |
| Windows: the first plug of the new pair installs a new COM port (a new COM number is normal) | note in `docs/hw_test.md` |
The DAP-Link keeps `CAFE:1001`: it is the vendor's, not ours.

Until the PID is granted the firmware must not be given to third parties (`docs/pre_push_checklist.md`).
