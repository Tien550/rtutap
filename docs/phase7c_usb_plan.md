# Phase 7c — USB1 (CDC) as the RTUtap data port (PLAN, awaiting approval)

Written 2026-10-26. **Plan only: no RTL, firmware or board change has been made for it.** It touches bus safety (ADAPTER framing, DE/TX path), the firmware behaviour and the link to the host tool, so it needs the owner's approval
(CLAUDE.md "plan approval"). Basis: [usb1_feasibility.md](usb1_feasibility.md) (measured: USB1 = PIN_32/33, `usbser` COM19, VID_CAFE&PID_4001, full speed, 0 LUT/FF/BRAM,
150-286 kB/s with 64-byte FIFOs, USB1 VBUS powers the board), [phase7b_plan.md](phase7b_plan.md) (current firmware), [host_protocol.md](host_protocol.md) (host side).
Paths: `T` = `<path-to-AgRV_pio-sdk>\packages\framework-agrv_tinyusb`, `S` = `<path-to-AgRV_pio-sdk>\packages\framework-agrv_sdk\src`. Tags **[V]** read/measured, **[I]** inferred, **[U]** unknown.

**Target design.** USB1 CDC = the RTUtap data port: SNIFF text monitor, ADAPTER raw bytes, later the COBS event stream. UART0 / COM17 = debug log only. The board must work with **only a USB-C cable** (no DAP-Link).
Flashing and debugging stay on the DAP-Link.

## 0. Summary of the proposals (decisions D1-D8 at the end)

| # | Topic | Proposal |
|---|---|---|
| 1 | Build | `USB0 device` in the RTUtap `.ve`; the 60 MHz PLL output 1 comes with it; RTL, wrapper and the DE/TX gates are **unchanged** |
| 2 | ADAPTER framing | **one PC write = one frame**: the frame ends at the first *short* USB packet (< 64 bytes) or, for lengths that are a multiple of 64, at a ZLP or a 3 ms idle timeout; the frame is sent to the bus only when complete (so the waveform never depends on USB timing); USB flow control (NAK) makes the queue **lossless** |
| 3 | Line coding | ADAPTER: `SET_LINE_CODING` = the bus config (8 data bits, N/E/O, 1/2 stop, 1200-115200 baud); anything else is refused visibly (no transmit, counted, LED, UART0 log). SNIFF / LOOPBACK **ignore** line coding; the bus config there is set by a text command (later the CONFIG packet) |
| 4 | Identity | USB serial string = the 128-bit flash unique ID (`FLASH_GetUniqueID`, [V] found); VID 0xCAFE:0x4001 for development; pre-push TODO: PID under VID 0x1209 from pid.codes |
| 5 | Firmware | TinyUSB ~36 KB flash / ~4 KB RAM fits (the firmware must stay below `0x80027000` = 156 KB); FIFOs 2 KB; disconnect / reset / flash handled; text never blocks |
| 6 | VBUS | D+ is pulled up whenever `USB_Run()` is active; hardware note: VBUS divider to a GPIO on the KiCad board |
| 7 | Tests | firmware unit tests, ADAPTER over USB with QModMaster + logic analyzer, soak / stress, SNIFF / LOOPBACK over USB, one run with the USB-C cable only |
| 8 | Host tool | no change for the data path (a COM port is a COM port); small additions: reconnect, bus-config option |

## 1. Build and gates

- `.ve`: add `USB0 device` (the trial `platform/ag32/trial/ag32_usb_cdc/usb_cdc.ve` is the template); keep PIN_32 / PIN_33 unassigned (the trial confirmed they are the DM / DP pads of the LQFP-48 chip, `usb1_feasibility.md` §2).
  The generator adds PLL output 1 = 60 MHz (VCO 600 MHz, `/10`; prelogic log: "VCO 600.0 MHz, PLL 100.0 MHz, USB 60.0 MHz") and the hard USB0 macro `usb0_xcvr_clk`; PLLCLK1 in the `.ve` is ignored when USB is on [V] `gen_vlog:1018-1021,1573-1577`.
- Cost: the USB trial design used **0 LUT4 / 0 FF / 0 block RAM** (only the PLL, already used) [V]. Expected RTUtap change: none in LUT / FF; the Supra `derive_pll_clocks` constraint already creates the extra PLL output clock
  (`logic/*.sdc`), no cross-domain path of ours exists (the 60 MHz clock only feeds the hard macro) [I].
- **Gates (all re-run, unchanged rules):** native synthesis of the complete design, 3 seeds (`run_synth.ps1 -Seeds 666,1,2`): LUT4 <= 1478 (now 1449), all seeds >= 100 MHz and min Fmax >= 105 MHz (now 107.3 / 111.1 / 115.7); confirm "3 of 4 M9K".
  `make prove-de` (core and mode proofs) and the DE/TX tests: **no RTL file and no wrapper file changes**, so the proofs apply as they are; the gate is a diff check (`git diff --stat rtl/ platform/ag32/rtutap_sniff/logic/*.v` empty) plus the proof run.
  If the P&R result changes with the new clock (it can: placement is not stable between builds, see the Phase 7b table) and a gate fails: stop and report; fallback is the existing rule (lower SYSCLK, CLAUDE.md), with the extra condition that the tool must find a VCO that serves both the new SYSCLK and the 60 MHz USB clock (today VCO 600 MHz serves 100 and 60 MHz; other SYSCLK values are **[U]** until `prelogic` is run for them).
- **Reset window:** during reset and until the FPGA is configured all pins, **including PIN_33 (DP)**, sit at the internal pull-up level (BOARD.md, B7), so a host may see a full-speed attach before the firmware answers (about 0.6 s of boot / configuration) and show "device not recognized" or re-try the enumeration. **[U]** how Windows reacts at every power-up / reset: bench item (§7); expected harmless and cosmetic, Windows retries.

## 2. ADAPTER framing over USB (the important part)

### 2.1 Why the UART rule does not carry over
The current rule (UART0 silence >= t3.5) works because the DAP-Link paces the bytes at the bus baud rate. USB delivers a PC write as whole 64-byte packets in 1 ms frames, so (a) the bytes of one write arrive within about 1 ms
regardless of the bus baud, and (b) t3.5 is only 1.75 ms above 19200 baud (4.01 ms at 9600, 32 ms at 1200): a silence timer set to t3.5 would sit at about 2 USB frames at high baud (jitter can split a frame) and at 32 ms at 1200 baud (adds
latency, and merges frames that a master sends 20 ms apart). The bus side already enforces t3.5 itself (`tx_path` waits for `bus_idle`), so the USB side only has to decide where a frame ends.

### 2.2 Rule (proposal D1)
1. **Boundary = a short packet.** A Modbus frame written with one `WriteFile` / `write()` (QModMaster, pymodbus, pyserial, the Phase 6 tool: one write per ADU) reaches the device as packets of 64 bytes followed by one packet of 1..63 bytes. TinyUSB calls
   `tud_cdc_rx_cb()` once per OUT packet and writes the packet into the RX FIFO first [V] `T/src/class/cdc/cdc_device.c:463-479`; the firmware keeps `avail_before` and gets the packet size from `tud_cdc_available()` (a ZLP gives `rx_cb` with no new bytes
   while the FIFO still holds data). A packet < 64 bytes ends the frame **at once** (latency: one USB frame, 1 ms).
2. **Multiples of 64** (64, 128, 192, 256 bytes): the host ends the transfer with a ZLP (zero-length packet) in a correct driver; **whether `usbser.sys` sends it is [U] — measured in step A (§7)**. Safety net: **idle timeout T_idle = 3 ms** after the last
   packet (3 USB frames, adjusted by the measured worst gap between packets of one write, §7) also ends the frame. Maximum frame 256 bytes (TX FIFO / Modbus RTU limit): at 256 bytes the frame ends without waiting.
3. **Completeness before transmission.** The frame (bytes + length) is committed to a frame queue; `TX_FIFO` is loaded and `send` issued only for a complete frame, with `append_crc` OFF (the PC application adds the CRC). The bus waveform is therefore contiguous (one DE pulse,
   8 x 11.06 bit times, as measured on 2026-10-26) and independent of USB jitter by construction; today's UART0 path has the same property only because the bytes arrive paced.
4. **Lossless queue.** The frame queue is the TinyUSB RX FIFO (2 KB) plus a small ring of frame lengths (8 entries). When it is full TinyUSB stops re-arming the OUT endpoint, so the host's bulk OUT is NAKed and the PC write simply blocks: no frame is dropped
   (today's one-frame queue loses frames above about 60 requests/s; the 17 ms limit of `hw_test.md` §6.3 disappears). `frames_dropped` stays as a counter that must read 0.
5. **Not supported by design:** a frame that the application writes in two separate `write()` calls is two frames on the bus (separated by >= t3.5, the slave sees two invalid frames). This is the same contract as for any buffered USB-RS485 adapter; it is documented
   in the host docs. A "coalescing window" (merge packets that arrive within 2 ms of a short packet) was considered and **rejected**: it would merge two legitimate requests sent back to back by a pipelining master or by a test tool, a worse failure than the split.
6. **Responses to the PC:** BYTE events that are not our own echo go to the CDC TX FIFO immediately and are flushed every loop pass (latency <= 1 ms); frame boundaries on the PC side are the application's business (it applies its own t3.5, which USB batching can only shift by < 1 ms).

### 2.3 Tests with real host timing (step A before any design freeze)
- Instrumented trial build of the **firmware only** (no RTL): log, for every OUT packet, its size and the gap to the previous one; PC senders: QModMaster (Modbus request, several functions), the Phase 6 tool (`rtutap send`), a Python script writing frames of 1, 8, 63, 64, 65, 127, 128, 129, 192, 255, 256 bytes as one write,
  and the same split into 2 writes with gaps 0 / 0.5 / 2 / 10 ms; with the PC idle and with a heavy CPU / USB load (copy to a USB stick, `stress`-style loops).
- Pass criteria: every single-write frame ends in exactly one frame (short-packet and ZLP / timeout paths both counted); the worst observed gap between packets of one write x 2 <= T_idle; no frame merged or split in the soak (§7).

## 3. SET_LINE_CODING in ADAPTER

- Source of the notification: `tud_cdc_line_coding_cb(itf, p)` is called when the host's SET_LINE_CODING completes (ACK stage) [V] `T/src/class/cdc/cdc_device.c:385-393`. Windows sends it at port open and whenever the application changes settings. The structure: `bit_rate` (u32), `stop_bits` (0 = 1, 1 = 1.5, 2 = 2),
  `parity` (0 N, 1 O, 2 E, 3 M, 4 S), `data_bits` (5, 6, 7, 8, 16). **There is no way to reject the request** (the control transfer is acknowledged by TinyUSB before the callback), so unsupported settings need an explicit policy.
- **Supported (the verified RTL matrix):** 8 data bits, parity N / E / O, 1 or 2 stop bits, baud 1200 ... 115200 (any value in the range; `baud_inc` is computed in firmware, error < 0.5 % at every rate of the tested set and checked by a host test for the rest of the range). The core restarts (`run = 0`, new
  `BAUD_CFG` / `LINE_CFG`, `run = 1`: cold-start t3.5 of silence, docs/frame_detector.md) on every change; frames in flight are discarded and counted.
- **Unsupported** (5 / 6 / 7 / 16 data bits, mark / space parity, 1.5 stop bits, baud outside 1200-115200): the bus config is **not** changed, ADAPTER stops transmitting (PC frames are read from the FIFO and discarded, counter `cfg_rejected`), the ADAPTER LED blinks fast, one line goes to the UART0 debug log
  ("line coding 7E1 @ 300 not supported"), and the next supported SET_LINE_CODING resumes. Rationale: transmitting at a silently wrong format is worse than refusing; "clamping to the nearest" would make a master talk at the wrong baud rate without any sign.
- **Initial value:** at boot (before any SET_LINE_CODING) the bus config is 9600 8E1 (today's default); TinyUSB's own initial line coding is 115200 8N1 [V] `T/src/class/cdc/cdc_device.c:244-247` and is NOT applied until the host sends one.
- **SNIFF / LOOPBACK ignore line coding** (rule D3). Reason: the host tool and terminals open the port with arbitrary settings (`rtutap sniff --baud 115200` is a *console* setting, not the bus); if SNIFF followed it, opening the monitor at 115200 8N1 would silently change the sniffed bus config.
  The bus config of the text modes is the stored `bus_cfg` (boot default 9600 8E1; also the last supported ADAPTER line coding, because the bus is the same bus after the switch moves) and is changed by a text command on the CDC port: **`@CFG <baud> <N|E|O> <1|2>`** + LF, accepted only in SNIFF / LOOPBACK, answered by `CFG OK ...` /
  `CFG ERR ...`; the same values will travel in the Phase 6 `CONFIG` packet. Printed in the mode banner and by `?`.
- The host's baud rate setting on the CDC port has no physical meaning for the USB link itself (the data rate is the USB rate).

## 4. Identity

- **Unique chip ID found [V]:** `FLASH_GetUniqueID(uint32_t id[4])` = the 128-bit unique ID of the embedded flash (SPI-NOR style command `0x4B`, 4 words), `S/flash.h:178`, `S/flash.c:215-221`; printed as 32 hex digits by the SDK example `examples/example/src/example_flash.c:119-124`.
  It must be called with the flash unlocked ("Unlock to run any `FLASH_FlexRead()` based functions", `flash.h:172`): `FLASH_Unlock()` only writes the two KEYR keys (`S/flash.c:5-11`) and `FLASH_Lock()` sets the LOCK bit (`:13-16`); **no option-byte register is touched** (`FLASH_OptionByte*` use OPTKEYR and are never called) and read protection is not involved.
  This is a flash-controller access, so **the first use is a read-only test that needs the owner's OK (D5)**: print the ID on UART0 once at boot with interrupts off, check that XIP execution continues, read it twice and after a reset to see that it is stable, and compare two boards if available. `SYS->DEVICE_ID` (`0x40200001`) is the *part* ID, identical on every chip: not usable.
- Descriptor: implement the weak `board_get_unique_id()` of the TinyUSB BSP (`T/hw/bsp/board_api.h:90,149-153`) to return the 16 bytes (cached at boot) so that `board_usb_get_serial()` produces the 32-hex-digit serial string [V] (`board_api.h:144-170`).
  Fallback if the ID reads all 0x00 / all 0xFF or the test fails: fixed serial `RTUTAP-00000000` plus a UART0 warning (Windows then treats two boards as one device; acceptable for development).
- VID / PID: **VID 0xCAFE, PID 0x4001 for development** (the SDK's test VID; the DAP-Link uses 0xCAFE:0x1001, no clash). Strings: manufacturer "RTUtap", product "RTUtap Modbus tap", CDC interface "RTUtap data". **Pre-push TODO added to `docs/pre_push_checklist.md`:** request a PID under **VID 0x1209** from pid.codes
  (open-source hardware / firmware: the repository must be public with a licence), and record the allocated PID in `docs/usb1_feasibility.md` and the descriptor; until then the firmware must not be shipped to third parties.

## 5. Firmware changes

- **Link abstraction.** One small `link` layer: `link_text(line)` (SNIFF / LOOPBACK text, `@CFG`, `?`), `link_raw_in()` / `link_raw_out()` (ADAPTER bytes), with two back ends chosen at build time: `RT_LINK=USB` (new default) and `RT_LINK=UART0` (today's behaviour, kept for bring-up / CI / DAP-Link-only use). UART0 gets the same text lines in the text modes as a mirror and, new, **a diagnostics log in ADAPTER** (counters, line-coding events, drops;
  it is a debug port now, so ADAPTER may print there: the `read_diag` data become visible without the debugger). UART0 RX keeps the service keys (`?`, `T`, `B`, `L`, `D`).
- **Budget.** The trial (SDK example reduced to CDC) is 35.9 KB flash / 3.6 KB RAM; RTUtap's firmware is 32.7 KB / 15.3 KB RAM; the sum, with the SDK part shared, is expected at 60-70 KB flash, 20 KB RAM: far below the limits (flash up to `0x80027000` = 156 KB is available to firmware because the FPGA image sits above it; RAM 128 KB).
  `usb_data` (TinyUSB endpoint list) is 4096-aligned in `.noinit` [V] `T/hw/mcu/agm/agrv2k.c:5`: counted in the RAM figure. CDC FIFOs: RX 2048 / TX 2048 bytes (`CFG_TUD_CDC_RX_BUFSIZE / TX_BUFSIZE`), EP buffer stays 64.
- **Polling.** `tud_task()` once per main-loop pass (about 10 us per pass today); the USB interrupt `USB0_isr` already calls `dcd_int_handler` (`T/hw/mcu/agm/agrv2k.c:7`). No blocking calls in the loop: text output never waits for the host (when the TX FIFO is full or no terminal is open — `tud_cdc_connected()` is false — lines are dropped and counted; the ring buffer of the UART0 mirror
  is independent).
- **Disconnect / reconnect / reset / flash.** `tud_umount_cb` / `tud_mount_cb`: on umount the frame queue and the PC-bound FIFO are flushed (ADAPTER frames in flight finish on the bus, pending ones are dropped and counted); on mount the banner and `?` status are re-sent in the text modes. Board reset or flashing makes the COM port disappear and come back with the same serial (so the same COM number, thanks to §4):
  this is the host tool's job (§8). The device must not hang in `tud_task()` when the cable is pulled mid-transfer: tested (§7).
- **Safety.** No change to `CTRL`, mode switches, DE / TX gate or the quiesce logic; ADAPTER keeps `echo_off`, `append_crc` off, DE_TIMING from the baud rule (`rt_de_lead_ticks`). USB code runs only in the CPU; the RTL cannot be affected by it.

## 6. D+ pull-up without VBUS (limitation)

`dcd_connect()` is only `USB_Run()` (sets USBCMD.RS) [V] `T/hw/mcu/agm/agrv2k_dcd.c:108-111`: the D+ pull-up is on whenever the firmware runs, with or without VBUS, and the SDK has no VBUS pin (`usb1_feasibility.md` §1.1). On the evaluation board this does not matter (USB1 VBUS powers the board; with USB1 unplugged no host sees the pull-up). A **bus-powered-from-elsewhere** or self-powered
product would present D+ to an unpowered host (back-powering through the pull-up, a USB compliance issue). **Hardware note for the KiCad board:** VBUS through a divider (e.g. 100 k / 47 k, 3.3 V logic level at 5 V) to a free GPIO; firmware calls `USB_Stop()` / `USB_Run()` on its edges. Not needed for this phase.
Also record: the USB1 / POWER / DAP-Link VBUS combination (diode OR or direct) is still **[U]** — diode-OR on the new board.

## 7. Tests and bench checks

**A. Host-timing measurement (no design freeze before it).** §2.3: packet sizes and gaps for QModMaster, the Phase 6 tool and scripts, idle and under load; ZLP behaviour of `usbser` for 64 / 128 / 192 / 256-byte writes. Output: the T_idle value with a 2x margin (3 ms is the proposal), written to `docs/phase7c_usb_plan.md` Results.

**B. Firmware unit tests (PC, gcc + ASan, in `make test`).** New pure-C `rtutap_usbframe.c`: packet stream -> frames (short packet, ZLP, timeout, 256 limit, back-pressure, sizes 1..256, random packetizations, wrap of the 32-bit time), line-coding validator / mapper (all combinations, boundaries 1199 / 1200 / 115200 / 115201, unsupported set), `@CFG` parser (valid, invalid, overlong, binary junk), serial-string builder from the 16 ID bytes, fallback. Mutation-style checks as for the adapter (revert the fix, the test must fail).

**C. Bench, ADAPTER over USB** (jumper PIN_22, DE pull-down fitted): QModMaster on the USB COM port with logic analyzer on PIN_17 / PIN_18 (`scripts/bench_analyze.py`): 8 bytes `01 03 00 00 00 01 84 0A`, **one DE pulse, 9.23 ms, lead / tail per the baud rule, 1152 us spacing**; frames of 25, 64, 100, 256 bytes; fast-out (pull the jumper while scanning); change the line coding in QModMaster
(9600 8E1 -> 19200 8N2 -> 115200 8O1) and check the bus follows (analyzer decode); an unsupported setting (7E1, 300 baud) is refused with the LED / log reaction and recovers; power-up and flash with the analyzer trigger on a PIN_18 rising edge (must never fire; the 5 k pull-down stays).

**D. Soak and stress over USB vs the UART numbers** (`adapter_soak.ps1` / `adapter_stress.ps1` ported to the USB port): 300 frames at 250 ms (UART baseline: 300/300/300, 0 dropped), then periods 50 ... 8 ms and **back-to-back writes without pacing**: expected 0 dropped and 0 merged at any rate (the UART limit was 17 ms), the bus saturated at about 9.3 ms per frame; compare
`read_diag` counters with the frames counted by the analyzer; also long runs (1 hour) with random frame sizes and a 1-in-10 split-write to confirm the documented behaviour.

**E. SNIFF and LOOPBACK over USB.** Text modes on the CDC port with a terminal and with `rtutap sniff` (both formats parse as today); `T` and SW2 self-test PASS over USB; `?`; `@CFG` accepted / rejected; throughput of a busy bus (sniff 115200-baud traffic with 4-byte frames: no `OVERFLOW`, no console drops); text lines never block the loop (loop period measured with `rt_diag.loops`).

**F. USB-C cable only.** At least one complete run (power-up, SNIFF banner, LOOPBACK self-test PASS, ADAPTER frame with the analyzer) with **only the USB1 cable connected**: no DAP-Link, no POWER cable. The firmware must not wait for UART0 (TX-only, no handshake: the UART0 mirror never blocks) or for any debugger signal. Then: unplug / replug the cable with the board running, reset by the NRST button, and a flash cycle through the DAP-Link with USB1 connected;
the COM port must return with the same number.

**G. Gates for the integrated build:** `make test` (incl. host tests), `make lint`, `make prove-de`, native synthesis 3 seeds, PC tests of the firmware modules, the checks above. Results recorded in this document's Results section and in `docs/hw_test.md` (new section), local commits only.

## 8. Host tool impact (Phase 6, `host/`)

- Data path: **none**. `SerialTransport` takes a COM port name; USB CDC is just a COM port (`pyserial` handles COM19 like COM17); the text decoder and `send` framing (one `write()` per ADU, response framing by silence >= t3.5 + timeout) match the USB rule of §2.2 as written. `rtutap send` already writes the whole frame in one call.
- Needed (small, additive, host-side only, to be done by the owner's choice of agent after the firmware exists): (1) **reconnect** — `sniff` must survive the COM port disappearing and returning (board reset, flash, cable): catch `serial.SerialException`, close, poll for the port (by name or by USB VID:PID / serial number via `serial.tools.list_ports`) every 0.5 s, resume, print "reconnected"; (2) **bus-config option**
  for the text modes (`sniff --bus-baud 19200 --bus-parity E --bus-stop 1` sends `@CFG ...` after opening); `send` keeps `--baud/--parity/--stopbits` as the line coding (= the bus config in ADAPTER); (3) partial-line robustness of `SerialTransport.readline()` (a timeout can return half a line; today a truncated frame line is parsed as if complete: accumulate until LF); (4) a
  `rtutap ports` helper listing CDC ports with VID:PID / serial. (5) docs: the one-write-one-frame contract (§2.2.5) in `docs/host_tool.md`.
- Unchanged: event decoder, COBS parser, pairing, exports. The COBS event stream over CDC is a later phase (Phase 7d); this phase keeps the text / raw formats.

## 9. Steps, order and what I report

1. (after approval) **Step A**: instrumented firmware-only trial for the host-timing measurement (§7 A) + the read-only unique-ID test (D5). Report the numbers; settle T_idle.
2. **Step B**: firmware modules + PC tests (§7 B), no board.
3. **Step C**: integrate: `.ve`, TinyUSB in `rtutap_sniff`, link layer; build, synthesis 3 seeds + gates; prove-de / lint / make test.
4. **Step D**: flash (skill, guard unchanged), bench C-F with the owner's jumpers / analyzer; results into docs.
5. Local commits per step; a short report each.

## 10. Decisions needed from the owner

- **D1** Framing rule: short packet ends the frame, ZLP / 3 ms idle for multiples of 64, 256-byte limit, frame sent only when complete, lossless back-pressure queue; split writes = two frames (documented).
- **D2** Line coding: supported 8N/E/O x 1/2, 1200-115200; unsupported = refuse + count + LED + UART0 log (no clamping); boot default 9600 8E1.
- **D3** Text modes ignore line coding; bus config by `@CFG` (and later the CONFIG packet); the last ADAPTER config persists after a mode switch.
- **D4** UART0 = debug log only (a mirror of the text and diagnostics, also in ADAPTER); build switch `RT_LINK=UART0|USB`, default USB.
- **D5** Unique ID via `FLASH_GetUniqueID` (read-only test with the flash unlocked for the read; no option-byte or protection access): OK to try? Fallback serial if it fails.
- **D6** VID 0xCAFE / PID 0x4001 now; pid.codes PID before any push / release (TODO in the pre-push checklist).
- **D7** TinyUSB CDC FIFOs 2 KB each; one USB CDC interface (data); no MSC, no second CDC yet.
- **D8** Host tool additions of §8 (reconnect, `--bus-*`, readline robustness, `ports`) to be done after the firmware exists.

Risks, honestly: (1) the ZLP / packetization behaviour of `usbser` and of QModMaster's Qt serial layer is **[U]** until step A; the rule has two independent fallbacks (short packet, timeout) but T_idle needs the measurement; (2) the flash unique ID access (XIP code running while the flash controller executes a read command) is **[U]**, hence the read-only test first; (3) the new
60 MHz clock may change the placement and cost 3-6 MHz of Fmax like the Phase 7b design did (gates are re-checked, nothing assumed); (4) USB enumeration during the reset window may confuse the host (cosmetic, §1); (5) the VBUS / supply ORing of the board is still unknown.

## Owner decisions of 2026-10-26 (answers to D1-D8)

D1 approved **with a condition**: add a byte-by-byte writer test; if the short-packet rule splits that frame, switch to "frame ends after >= 3 ms with no new byte, regardless of packet size" (measure first, tune), keep the lossless NAK back-pressure. D2 approved as written. D3 approved. **D4 (unique ID) approved with conditions:** read the source and confirm
`FLASH_GetUniqueID` never erases / programs; prefer reading the UID address directly without unlock; if unlock is required: read once at boot, `FLASH_Lock` immediately, and add an explicit narrow exception to CLAUDE.md (no other flash-controller writes). D5 (VID/PID) approved. D6 (gates) approved. D7 approved plus: byte-by-byte writer, unplug / replug while running,
reset the board while the host tool holds the port. D8 approved: after Part A is committed the owner may hand the host-tool list (task list at the end of this document) to Antigravity (host/ only, no commits). Order: host-timing measurement, report, then implement.

## Results — step A, host-timing measurement (2026-10-26)

Tool chain: trial firmware `platform/ag32/trial/ag32_usb_timing` (logs every USB OUT packet with a microsecond timestamp and its byte count; a burst ends after 30 ms of silence and is reported as one text line over the CDC and on UART0), PC side `scripts/usb_timing.py`
(pyserial, one `write()` per case; loads: none / CPU burners on every core + disk copy / HIGH-priority burners), reports in `docs/bench/2026-10-26_usb_timing_{idle,load,hostile}.md`; the Phase 6 tool measured through `scripts/usb_timing_uart.py` (UART0 log while `rtutap send` owns the CDC port).
Host: Windows 11, `usbser`, Python 3.11 pyserial. The device timestamps come from the CPU (`UTIL_GetUSec`, accuracy a few microseconds: the main loop does not print or block).

| Case (20 reps each, three load levels) | Result |
|---|---|
| single `write()` of 1, 2, 8, 25, 63 bytes | exactly **1 packet** of N bytes |
| single `write()` of 64, 128, 192, 256 bytes (multiples of 64) | 1, 2, 3, 4 packets of 64 bytes and **no zero-length packet at all** (ZLP count 0 in every burst): **`usbser` does not terminate such a write with a ZLP**; only the idle timeout can end the frame |
| single `write()` of 65 ... 255 bytes | packets 64 + remainder; the gap between packets of one write is **70-254 us** (mean 80-170 us); never close to 1 ms: the packets of one write go out back to back inside a USB frame |
| **byte-by-byte writer** (one `write()` per byte, 8 / 25 / 64 / 100 / 256 bytes) | N packets of **1 byte each**, mean gap **70 us**, **max 500 us** (idle), 317 us (load), 372 us (hostile load) — **the short-packet rule would turn this single frame into N frames**: the condition of D1 is met |
| frame written in two halves with a pause of 0 / 0.5 / 2 / 10 ms | two packets with exactly that gap (+ 100-200 us): the host adds no delay and no quantisation to 1 ms |
| load: CPU burners on all cores + disk copy; hostile: HIGH-priority burners | **no effect on any gap** (largest gap inside a frame 372 us); about 500 bursts per load level were all received completely, data checked by XOR / count |
| Phase 6 tool `rtutap send` (35 sends: 25 x FC3, 10 x FC6, 9600 8E1 and 115200 8N1 line codings) | 35 bursts, each **1 packet of 8 bytes**, no ZLP, no extra packets |

**Conclusions.**
1. **The short-packet rule is rejected** (D1's condition): a byte-by-byte writer is one frame for the application but N short packets for the device. The 64-byte-multiple case has no ZLP either, so the "ZLP or timeout" branch reduces to the timeout.
2. **New framing rule (replaces plan §2.2 points 1-2): a frame ends when no new byte has arrived for T_idle, regardless of packet sizes; it also ends at 256 bytes.** The inter-packet gap inside one application write was at most **0.5 ms** (idle PC), **0.37 ms under the hostile load** and 0.25 ms for multi-packet single writes, so
   **T_idle = 3 ms keeps a margin of 6x to the worst measured gap** (in a 1 ms USB frame schedule 3 ms is three frames). The cost is 3 ms of added latency per frame, small against the bus frame time (9.2 ms at 9600 baud with 8 bytes) and the Modbus timeouts. QModMaster (Qt) still has to be measured (open item: owner run, below); if it shows a larger gap the value is tuned.
3. **Side effects of the rule (documented limits):** a frame written in two `write()` calls less than 3 ms apart is ONE frame (an app that splits an ADU into halves is tolerated; 10 ms apart it is two frames, like on any adapter). Two *separate* requests written less than 3 ms apart are merged — only a pipelining master can do that
   (a master waits for the response; the shortest bus cycle is 8 request + 5 response characters = 14.9 ms at 9600 baud and a Modbus master never sends before the response / timeout). With the lossless NAK back-pressure a full queue delays the host's writes and the frames that arrive together after the delay can merge: **an application that streams
   requests faster than the bus can carry them (pipelining) is outside the contract**; the queue holds 8 frames, so a master that stays within 8 outstanding frames never sees back-pressure.
4. The frame is committed to the bus only when complete, as before, so the bus waveform never depends on USB timing.
5. **Open:** QModMaster timing (owner: scan with QModMaster on the CDC port, the trial logs on UART0, `scripts/usb_timing_uart.py --seconds 60` reads it); the D7 unplug / replug and reset-while-open tests belong to the integrated firmware.

## D4 — review of `FLASH_GetUniqueID` (2026-10-26, source read; nothing run yet)

Source: `S/flash.c:215-221`, `FLASH_FlexRead` `S/flash.c:190-202`, `FLASH_Start` `S/flash.c:51-55`, bit definitions `S/flash.h:46-58`.
- `FLASH_GetUniqueID()` = four calls of `FLASH_FlexRead(0x4B, ...)`. `FLASH_FlexRead` writes `READ_CTRL` (command byte `0x4B` = the SPI-NOR "read unique ID" command, data and dummy byte counts), sets `CR.READ` (bit 14), calls `FLASH_Start()` (sets `CR.STRT`, bit 6), waits for BUSY to clear, clears `CR.READ`, returns `READ_DATA`. **No erase or program command is issued by it; nothing writes the flash array, the option bytes or the read protection.**
- **One hazard found:** `CR.STRT` is the same start bit that launches erase / program operations (`PG`, `SER`, `MER`, `BER`, `OPTPG`, `OPTER` = bits 0-5 select the operation, `FLASH_CR_ERASE_MASK` `flash.h:78`). `FLASH_FlexRead` does `CR |= READ` (read-modify-write) and then `STRT`: if any of bits 0-5 were set at that moment the same `STRT` would start an erase or program. In RTUtap nothing sets them (reset value 0; the application never calls the erase / program functions),
  but the access will be wrapped so that it **cannot** happen: read `CR` first and **refuse (return "no ID", count it) unless `CR & 0x3F == 0`**; interrupts disabled for the 4 reads; the command byte is a compile-time constant `0x4B`.
- **Unlock needed?** The SDK comment says "all `FLASH_FlexRead()` based functions should be called after flash is unlocked" (`flash.h:172`, example `example_flash.c:117-118`). `FLASH_Unlock()` writes the two keys to `FLASH->KEYR` only if `CR.LOCK` is set (`flash.c:5-11`); `FLASH_Lock()` sets `CR.LOCK` (`flash.c:13-16`); the option-byte unlock uses `OPTKEYR` in a separate function that is never called.
  **Test order (D4 "prefer without unlock"):** step 1, with the flash still locked, try the read and see whether `READ_DATA` returns a plausible value (a locked controller probably ignores the CR writes; **[U]**); if it works the unlock is not needed. Step 2 only if step 1 fails: `FLASH_Unlock()`, the guarded read, `FLASH_Lock()` immediately, once at boot.
  If the unlock is needed, **CLAUDE.md gets the explicit narrow exception before the firmware that does it is flashed** (text below); no other flash-controller write is allowed.
- Wording for CLAUDE.md if step 2 is needed (not yet added, because it may turn out unnecessary): "*Hard-rule exception (2026-10-26, owner): the firmware may call `FLASH_Unlock(); FLASH_GetUniqueID(); FLASH_Lock();` exactly once at boot, guarded by `CR & 0x3F == 0`, interrupts off, to read the 128-bit unique ID for the USB serial string. No other flash-controller access (erase, program, option-byte unlock, read-protection) is allowed. The skill's flash procedure is not affected.*"
- The ID is the unique ID of the flash die; `SYS->DEVICE_ID` is the part ID and is the same on every chip.

## Task list for the host tool (D8) — for Antigravity after Part A is committed (host/ and docs/host_*.md only, no git commits)

1. `rtutap sniff`: **reconnect.** Catch `serial.SerialException` / `OSError` in the read loop, close, then poll for the port every 0.5 s (by the given name, or by USB VID:PID `CAFE:4001` / serial number via `serial.tools.list_ports`), reopen, print "reconnected", and continue; exporters (CSV / JSONL) stay open across the gap and a gap marker line is written. Test with a fake transport that raises and recovers (unit test) and by unplugging the board (bench, with the firmware of Phase 7c).
2. `SerialTransport.readline()`: **never return a partial line.** Accumulate bytes until LF (keep the partial text across timeouts, drop it on reconnect); unit test with a transport that delivers one line in three chunks with timeouts in between.
3. `sniff --bus-baud N --bus-parity N|E|O --bus-stop 1|2`: after opening, send `@CFG <baud> <N|E|O> <1|2>\n`, wait for the `CFG OK ...` / `CFG ERR ...` reply, print it, exit non-zero on `ERR`. `send` keeps `--baud/--parity/--stopbits` = the line coding of the port = the bus config in ADAPTER mode (no change needed there).
4. `rtutap ports`: list the serial ports with VID:PID, serial number and description; mark `CAFE:4001` (RTUtap, development PID) and the DAP-Link `CAFE:1001`.
5. Docs (`docs/host_tool.md`, `docs/host_protocol.md`): the one-ADU-one-`write()` contract and the 3 ms idle rule (this plan, "Results — step A"), the reconnect behaviour, `@CFG`, the unsupported-line-coding policy of the plan §3.
6. No change to the decoders, COBS, pairing or exporters. Tests: `host/.venv/Scripts/python.exe -m pytest` stays green (41 now); new tests for items 1-4.


## Implementation — steps B and C (2026-10-26)

Modules, rules, tests and the 66-mutant table: [usb_link.md](usb_link.md). What changed in the repository: `rtutap_usb.c/.h` (pure logic), `rtutap_usb_link.c/.h`, `usb_descriptors.c`, `tusb_config.h`, `rt_ad_offer()` in `rtutap_adapter.c`, the integration in `main.c`, `USB0 device` in `rtutap_sniff.ve`,
`framework = agrv_sdk, agrv_tinyusb` and the extra env `debug_uart0` (`-DRT_LINK_USB=0`) in `platformio.ini`; `scripts/usb_bench.py` for the bench. **No RTL and no wrapper file changed.**

- **Gates.** `make lint` (all `prove-de` proofs PROVEN and not vacuous), `make test` (93 passed + 41 host tests), PC tests of the firmware modules, mutation check of `rtutap_usb.c` 66/66 caught. Native synthesis of the complete design with the USB macro, 3 seeds: **1449 LUT4 / 988 FF / 3 M9K, Fmax 107.7 / 106.7 / 114.0 MHz** -> gates met
  (details and the run-to-run spread in [synth_native.md](synth_native.md)). Firmware: 66.1 kB flash (25.2 % of 256 kB, below the FPGA image at 0x80027000 = 156 kB), 27.6 kB RAM (21 %).
- **Bug found by the mutation check:** `@CFG` accumulated the baud rate in 32 bits (`@CFG 4294976896 E 1` was accepted as 9600); fixed, tested.
- **D4 outcome (flash unique ID).** Step 1 (read with the flash locked): the four words read **0x00000000** (CR = 0x80 = LOCK set, SR = 0x20), so the unlock is needed. As approved, the narrow exception was written into CLAUDE.md BEFORE the firmware that unlocks was flashed:
  `FLASH_Unlock(); FLASH_GetUniqueID(); FLASH_Lock();` exactly once at boot, guarded, interrupts off, nothing else. Result on the board: **UID = 31355041 16343838 51A4CD00 7883024C** (serial string `313550411634383851A4CD007883024C`), CR after the lock = 0x80 (locked again), the CPU keeps running from flash, the string
  is stable across resets. (The first 4 bytes `31 35 50 41` = "15PA" resemble the DAP-Link's own serial prefix `3235504...`: same flash vendor / lot, the rest differs.) The COM port number follows the serial: COM19 (trial, fixed serial) -> COM20 (fallback serial) -> COM21 (this serial).
- **First bench results (LOOPBACK, USB1 cable plugged in next to the DAP-Link):** the device enumerates (`VID_CAFE&PID_4001`, `usbser`, COM21), the banner arrives when the port is opened (DTR), `T` over the CDC gives `SELFTEST PASS cycles=10 req=10 resp=10 bad=2 other=0 tx_done=22 rsp_ms=20.299..20.345`,
  `@CFG 19200 E 1` is accepted and the self-test is then refused (`SELFTEST SKIPPED`), `@CFG 9600 E 1` restores it and the self-test passes again (`scripts/usb_bench.py loopback-check`).
- **Not done yet (needs the jumpers / analyzer of the owner):** SNIFF over USB, ADAPTER with QModMaster and the analyzer, byte-by-byte writer on the bus, line-coding walk, soak / stress, USB-C-cable-only run, unplug / replug, reset while the host holds the port. Checklist: `docs/hw_test.md` section 7.
