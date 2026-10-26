# USB link of the firmware (Phase 7c): modules, rules, tests, mutants

Plan and decisions: [phase7c_usb_plan.md](phase7c_usb_plan.md). Measurements behind the framing rule: `docs/bench/2026-10-26_usb_timing_*.md`. Firmware: `platform/ag32/rtutap_sniff/src/`.

| File | Role | Hardware? |
|---|---|---|
| `rtutap_usb.c/.h` | pure logic: ADAPTER frame boundaries (`rt_uf_*`), USB line coding -> bus config (`rt_lc_to_bus`), `@CFG` parser (`rt_cfg_parse`), key / command parser of the text modes (`rt_cmd_*`), baud divisor (`rt_baud_inc`), USB serial string (`rt_serial_from_uid`), flash-UID guard (`rt_flash_uid_guard`) | no (PC-tested) |
| `rtutap_usb_link.c/.h` | TinyUSB device on USB0: callbacks, CDC read / write, unique-ID read | yes |
| `usb_descriptors.c`, `tusb_config.h` | one CDC interface, VID 0xCAFE / PID 0x4001 (development), strings "RTUtap" / "RTUtap Modbus tap" / "RTUtap data", FIFOs 2048 / 2048 | yes |
| `rtutap_adapter.c` `rt_ad_offer()` | hand a complete USB frame to the one-frame transmit slot | no |
| `main.c` | glue: console ring -> CDC, UART0 debug log ring, `usb_events`, `service_usb_rx`, mode / line-coding handling | yes |

`RT_LINK_USB=1` (default) = USB data port; `-DRT_LINK_USB=0` (`pio run -e debug_uart0`) = the Phase 7b behaviour with UART0 / COM17 as the data port (including the `B` and `D` service keys that exist only there).

## Rules implemented

**ADAPTER frame boundaries (`rt_uf_*`).** A frame ends when no new byte has arrived for 3 ms (`RT_UF_IDLE_US`, regardless of USB packet sizes) or at 256 bytes. 8 slots of 256 bytes; the 9th frame's bytes are refused (`rt_uf_room() == 0`),
`service_usb_rx` then leaves them in the TinyUSB FIFO, the endpoint NAKs, the host's write blocks: lossless. One frame is handed to the transmitter at a time (`rt_ad_offer`), the transmitter starts it once `tx_state == 0`.
Contract and limits: [phase7c_usb_plan.md](phase7c_usb_plan.md) "Results — step A" (one ADU = one `write()`; two writes less than 3 ms apart are one frame; a pipelining master is outside the contract).

**Line coding (`rt_lc_to_bus`).** Supported: 8 data bits, parity none / even / odd, 1 or 2 stop bits, 1200..115200 baud. Everything else (5/6/7/16 data bits, mark / space parity, 1.5 stop bits, other rates) is refused: ADAPTER stops
transmitting, read-and-discards the PC bytes (`usb_refused_bytes`), drops queued frames, blinks the ADAPTER LED at 5 Hz and logs one line on UART0; the bus configuration stays. A supported setting resumes (a different one restarts the core).
The host's last SET_LINE_CODING is remembered (`lc_host_*`) and applied when ADAPTER starts, also when the port was opened in another mode. SNIFF / LOOPBACK ignore line coding. Boot default 9600 8E1.

**`@CFG <baud> <N|E|O> <1|2>` + LF** (SNIFF / LOOPBACK only, 63 characters at most, binary junk and over-long lines are refused as a whole): answers `CFG OK <baud> 8<P><S>` or `CFG ERR <reason>`, restarts the core with the new bus configuration.
The LOOPBACK self-test needs 9600 8E1 and prints `SELFTEST SKIPPED` otherwise. Keys: `?` status, `T` self-test, `L` LED test; a terminal's CR / LF after a key is ignored.

**Identity.** Serial string = 32 hex digits of the 128-bit flash unique ID (`FLASH_GetUniqueID`), fallback `RTUTAP-00000000` when the ID reads all 0x00 / 0xFF or the guard refuses. The read happens once at boot before USB starts, interrupts off,
**flash left locked, no `FLASH_Unlock()` anywhere** (D4 step 1 of the plan). Guard `rt_flash_uid_guard(CR, SR)`: refuse unless CR bits 0..6 (PG SER MER BER OPTPG OPTER STRT), 9 (OPTWRE), 14 (READ), 15 (FASTPG) are clear and SR.BSY is clear.

**Host presence.** Text goes to the CDC only while the host has the port open (DTR); a DTR rising edge clears stale data and re-sends the banner and mode line. ADAPTER bytes go to the CDC while the device is configured. Nothing is kept for a host that is not there.
UART0 mirrors every text line and, in ADAPTER, logs events (line coding, USB reset) and a summary every 10 s while frames flow.

## Tests (PC, gcc + ASan/UBSan; `make test`)

`platform/ag32/rtutap_sniff/test/test_usb.py` with the harness `usb_cli.c` (pytest: `tb/platform/test_platform.py::test_firmware_usb`):
framer (exact idle boundary, older clock value, byte-by-byte writer of 100 bytes, 1 / 63 / 64 / 65 / 127 / 128 / 129 / 192 / 255 / 256 / 300-byte writes in 64-byte packets, 2^32 wrap, lossless back-pressure through 9 frames, partially filled last slot,
reset accounting, 40 random packetisations against a model), line coding (12 rates x 4 stop codes x 6 parity codes x 5 data-bit counts), `@CFG` (valid, spacing, case, 22 invalid forms incl. 32-bit and 64-bit overflow), command parser (keys, CR LF, split packets, mixed keys and commands, over-long, junk,
recovery), serial string, flash-UID guard (every CR bit), baud divisor for every integer rate 1200..115200 (error < 0.001 %), bus-config helpers. `test_adapter_selftest.py` covers `rt_ad_offer`.

A real bug was found by the mutation check: the first `@CFG` parser accumulated the baud rate in 32 bits, so `@CFG 4294976896 E 1` wrapped to 9600 and was accepted (now 64 bits with saturation, test cases added).

## Mutants (CLAUDE.md: damage the module on purpose, the tests must fail; `python3 platform/ag32/rtutap_sniff/test/test_usb.py --mutants`, pytest marker `mutation`: `test_firmware_usb_mutants`)

66 mutants, all caught (an earlier run had 9 survivors: two were equivalent / redundant guards that were removed from the source, the others led to stronger tests: clobbered-output detection, overflow baud values, junk-with-NUL, a 64-character line, `rt_buscfg_equal`).
`caught by` = the first sub-test of `test_usb.py` that fails.

| mutant | caught by |
|---|---|
| `idle_compare_strict` | `framer` |
| `idle_ignores_sign` | `framer` |
| `idle_unsigned_clock` | `framer` |
| `last_stamp_only_first_chunk` | `framer` |
| `frame_limit_off_by_one` | `framer` |
| `room_ignores_fill` | `framer` |
| `queue_never_full` | `framer` |
| `queue_full_one_late` | `framer` |
| `release_keeps_frame` | `framer` |
| `release_ring_wrap` | `framer` |
| `reset_keeps_frames` | `framer` |
| `reset_not_counted` | `framer` |
| `stall_counted_every_pass` | `framer` |
| `stall_never_counted` | `framer` |
| `close_loses_length` | `framer` |
| `put_ignores_room` | `framer` |
| `lc_parity_swapped` | `line_coding` |
| `lc_accepts_7_bits` | `line_coding` |
| `lc_accepts_1_5_stop` | `line_coding` |
| `lc_accepts_mark` | `line_coding` |
| `lc_baud_min_open` | `line_coding` |
| `lc_baud_max_open` | `line_coding` |
| `lc_baud_min_loose` | `line_coding` |
| `lc_baud_max_loose` | `line_coding` |
| `lc_out_written_on_refusal` | `line_coding` |
| `cfg_trailing_junk` | `cfg` |
| `cfg_stop_prefix` | `cfg` |
| `cfg_parity_prefix` | `cfg` |
| `cfg_baud_min_open` | `cfg` |
| `cfg_baud_max_open` | `cfg` |
| `cfg_parity_odd_even_swapped` | `cfg` |
| `cfg_case_sensitive_parity` | `cfg` |
| `cfg_no_baud_digits_check` | `cfg` |
| `cfg_baud_accumulates_in_32_bits` | `cfg` |
| `cfg_baud_not_saturated` | `cfg` |
| `cfg_out_written_on_error` | `cfg` |
| `cfg_prefix_not_checked` | `cfg` |
| `cmd_cr_is_a_key` | `commands` |
| `cmd_limit_off_by_one` | `commands` |
| `cmd_no_limit` | `commands` |
| `cmd_junk_accepted` | `commands` |
| `cmd_unknown_as_cfg` | `commands` |
| `cmd_at_not_collecting` | `commands` |
| `uid_all_zero_valid` | `identity` |
| `uid_all_ff_valid` | `identity` |
| `uid_any_zero_invalid` | `identity` |
| `serial_nibbles_swapped` | `identity` |
| `serial_reversed` | `identity` |
| `serial_lower_case` | `identity` |
| `guard_ignores_strt` | `identity` |
| `guard_ignores_opter` | `identity` |
| `guard_ignores_optpg` | `identity` |
| `guard_ignores_ber` | `identity` |
| `guard_ignores_mer` | `identity` |
| `guard_ignores_ser` | `identity` |
| `guard_ignores_pg` | `identity` |
| `guard_ignores_optwre` | `identity` |
| `guard_ignores_read` | `identity` |
| `guard_ignores_fastpg` | `identity` |
| `guard_busy_ignored` | `identity` |
| `guard_rejects_locked` | `identity` |
| `baud_inc_truncates` | `divisor` |
| `baud_inc_not_16x` | `divisor` |
| `line_cfg_stop_bit` | `line_coding` |
| `char_bits_no_parity` | `line_coding` |
| `buscfg_equal_ignores_stop` | `line_coding` |

## Size of the firmware (`pio run -e debug`, rv32imafc GCC)
2026-10-26, USB link without the banner change: 66,144 B flash (25.2 % of 262,144), 27,568 B RAM (21.0 % of 131,072). With the bus-config banner, `@CFG` source tracking and the back-pressure LED: **66,956 B flash (25.5 %), 27,736 B RAM (21.2 %)**. The firmware must stay below the FPGA image at `0x80027000` (159,744 B = 156 KiB): 66,956 B leaves 92.8 kB.
