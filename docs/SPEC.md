# RTUtap — Specification v1.1

RTUtap is an FPGA-based Modbus RTU bus analyzer and USB–RS485 adapter with
hardware frame detection, on-the-fly CRC checking and microsecond timestamps.
Hardware: AGM AG32VF303CCT6 (LQFP-48; RISC-V CPU + FPGA fabric; board label "AG32VF103" is older, docs/ag32/BOARD.md §0) + external MAX3485.

Process rules (phases, approvals, commits, token discipline, board safety)
live in CLAUDE.md. AG32 platform facts live in docs/ag32/.

## 1. Architecture

    PC host tool ◄─USB─► AG32 CPU (firmware) ◄─APB window─► FPGA (rtutap_core) ─► MAX3485 ─► RS485 A/B

- FPGA (rtl/): everything timing-critical on the RS485 side.
- CPU (platform/ag32/): moves event words to the host and host commands to
  core registers. No protocol logic in firmware.
- Host (host/): Python package for decoding, Modbus parsing, display, export.

Modes:
- SNIFF: passive listen (DE = 0); every byte on the bus becomes events.
- ADAPTER: host sends frames; FPGA transmits with automatic DE and optional
  CRC append, and still reports all bus traffic (own TX flagged).
- LOOPBACK: TX routed internally to RX, transceiver disabled (self-test); the TX and DE pins stay idle.

Mode selection (Phase 7b, docs/mode_ctrl.md): two pins, MODE0 = PIN_21 and MODE1 = PIN_22 (pull-ups, switch/jumper to GND), read as {PIN_22, PIN_21}:
`11` SNIFF (nothing connected = default = safest), `01` ADAPTER, `10` LOOPBACK, `00` software control (`CTRL.mode`, used from Phase 6; until then it behaves as SNIFF in the firmware).
The FPGA debounces the pins (20 ms) and applies the mode itself: **slow in, fast out** (entering ADAPTER needs the debounced value, leaving it stops the transmitter at the next character
boundary at once). **Hardware-enforced safety, independent of CTRL and firmware: whenever the effective mode is not ADAPTER, DE = 0 and the TX pin idles high.**

The host infers master/slave direction from Modbus request/response
alternation; it cannot be known electrically on a half-duplex pair.

## 2. Platform facts (verified on hardware, see docs/ag32/)

- FPGA clock seen by user logic: bus_clock = 100 MHz (measured).
- The CPU accesses user logic through the AHB→APB window at 0x60000000.
  Every AHB slave must explicitly drive its ready outputs (see CLAUDE.md).
- Trial design ag32_probe: 81 LUT4, 151 FF, Fmax ≈ 208 MHz. It is the
  starting point for the Phase 7 platform wrapper.
- Host link: the AG32 native USB (CDC) is the goal. Open question: is the
  chip's USB wired to a connector on this board? Fallback: UART0 through the
  DAP-Link virtual COM port at the highest reliable baud rate.

Transceiver wiring requirement (carrier board, KiCad is the owner's job; also in Phase 4 below):
- The MAX3485 receiver enable (/RE) must stay **enabled during transmission** (tied low, or a separate pin) and must NOT be tied
  to DE. In ADAPTER mode `own_tx` marks the characters that come back through our own receiver: the tap **hears its own echo**.
  Echo is preferred over injecting the TX bytes into the event stream because it shows what is really on the wire, including
  collisions and a bad transceiver / termination. LOOPBACK mode (internal TX → RX, transceiver disabled) is the only mode that
  does not need the echo.
- **DE needs a **mandatory DE pull-down of 1 k … 5 k to GND** (measured 2026-10-26: all AG32 pins are pulled HIGH internally (30–50 kΩ) during reset and until the FPGA is configured; a 10 k pull-down gives about 0.83 V with 30 k, above the MAX3485 VIL of 0.8 V; 5 k gives about 0.47 V — docs/phase7b_plan.md, docs/bench/) on the carrier board**, and `DI` (our `txd`) a pull-up to 3V3 (the AG32 already pulls it up internally during reset: TX idles high). The AG32 pins sit at the internal pull-up level (HIGH) while the FPGA
  is unconfigured, during the CPU boot / configuration load and in reset (about 1.6 s around a reset, measured); the RTL guarantees DE = 0 only once configured (every register 0 = DE off, and the pin is gated by the mode
  register, docs/tx_path.md section 1). With the pull-up an accidentally enabled driver puts the idle (mark) level on the bus, never a break.
- A board whose `/RE` is tied to DE (receiver off while sending) breaks the echo: the tap cannot check its own frames, so **`echo_check` must be switched off** for it (default on; with it on the
  first character gives `echo_missing` and the frame is aborted). Prefer wiring `/RE` as required above.
- A stuck-low bus (A/B swapped, shorted, missing bias resistors) is the most common RS-485 wiring fault: the `line_low_long` flag
  of `frame_detector` exists so that it is never silent (Phase 5: STATUS bit and host warning).

## 3. RTL requirements (rtl/)

General:
- Synthesizable Verilog-2005 only; no SystemVerilog, no vendor primitives.
- Single clock domain; parameter CLK_HZ (default 100_000_000). Tests also run
  at 12 MHz and 48 MHz to keep the core portable.
- Synchronous active-high reset `rst`; 2-FF synchronizer on async RX input.
- No magic numbers; derive timing from parameters/registers.
- Clean `verilator --lint-only -Wall` (document any waiver).
- Target: core < 1500 LUT4 (Yosys generic estimate) and must meet 100 MHz.

Modules:
1. baud_gen: fractional (phase-accumulator) 16× baud tick; error < 0.5%
   for 1200…115200 at every tested CLK_HZ.
2. uart_rx: 16× oversampling, 3-sample majority vote at bit center, false
   start rejection (glitch < ½ bit), parity N/E/O, 1 or 2 stop bits; outputs
   data, parity_err, framing_err, break.
3. uart_tx: same line config; back-to-back characters without gaps.
4. crc16_modbus: poly 0xA001 (reflected 0x8005), init 0xFFFF, byte-wise.
   A frame is valid when the CRC over the whole frame, including its CRC, is 0.
5. timestamp: free-running 40-bit µs counter (~12.7 days) with rollover event.
6. frame_detector:
   - char_bits = 1 + 8 + parity + stop (from line config);
   - t1.5 / t3.5 from char time; above 19200 baud use fixed 750 µs / 1750 µs
     (Modbus serial line spec); both overridable by register (T15 / T35 override:
     16-bit µs, 0 = automatic, independent per threshold; if T35 ≤ T15 the T35 rule wins);
   - gap ≥ t3.5 ends a frame; t1.5 < gap < t3.5 inside a frame flags a gap
     violation (frame continues); the gap is idle-high time counted from the end of the
     previous character, so a break (line held low) pauses it;
   - on-the-fly CRC; length check (min 4, max 256 bytes);
   - `line_low_long` output: the synchronized line has been continuously low for ≥ t3.5
     (same threshold logic) — a stuck-low bus; `bus_idle` output for tx_path: the one safe "bus is free" signal — false after reset until t3.5 of silence has been seen (or the
     first EOF), so a transmitter never starts into a frame that was already running;
   - details, tests and mutation results: docs/frame_detector.md.
7. auto_de: DE rises before the first start bit (lead, 1/16-bit units, DE_TIMING reset value 1), stays high for the whole frame (it cannot fall mid-character or between back-to-back
   characters, whatever the data), and falls `tail` (reset value 0) ticks after the last stop bit; never drops mid-character for any data pattern. Docs: docs/auto_de.md.
8. tx_path: TX FIFO (256 × 8, one block RAM) → optional CRC append → wait bus idle ≥ t3.5 (`bus_idle`) → uart_tx + auto_de, with the echo check (collision / echo_missing abort
   the frame at a character boundary), `own_tx`, abort in every state and the TX_DONE event. **The DE pin is `de_core & mode == ADAPTER`, the only driver, and the TX pin is held high outside ADAPTER (Phase 7b); both proven for every
   internal state by `make prove-de`.** Docs: docs/tx_path.md.
9. event_fifo: events to the CPU; on full, drop and count, then emit an
   OVERFLOW event when space returns.
10. regs: vendor-neutral memory-mapped interface
    (addr, wdata, we, re, rdata, ready). Registers: CTRL (enable, mode),
    BAUD_CFG, LINE_CFG, T15/T35 override, STATUS, EVENT_FIFO read (lo/hi),
    EVENT_COUNT, DROP_COUNT, TX_FIFO write, TX_CTRL (send, append_crc),
    TIMESTAMP snapshot, VERSION. Documented in docs/registers.md.
    The AG32 APB adaptation lives in platform/ag32/, not in rtl/.
11. rtutap_core: top level wiring all modules.

Event word (64-bit; finalized in Phase 0, full definition in
docs/event_format.md, which is normative; this is the summary):
- [63:60] type: 0 = invalid (an all-zero word is a bug), 1 SOF, 2 BYTE,
  3 EOF, 4 OVERFLOW, 5 TS_ROLLOVER, 6 TX_DONE, 7–15 reserved
- [59:52] flags (bit n = word bit 52+n)
  - SOF, TS_ROLLOVER: 0 (reserved); TX_DONE: bit0 collision, bit1 echo_missing, bit2 aborted, bit3 backed_off (docs/event_format.md)
  - BYTE: bit0 parity_err, bit1 framing_err, bit2 break,
    bit3 gap_violation_before, bit4 own_tx
  - EOF: bit0 crc_ok, bit1 any_parity_err, bit2 any_framing_err,
    bit3 gap_violation, bit4 too_short, bit5 too_long,
    bit6 overflow_in_frame, bit7 reserved
  - OVERFLOW: bit0 = count saturated
- [51:40] aux
  - SOF: 0; BYTE: [7:0] data byte, [11:8] = 0
  - EOF: byte count, saturating at 4095; TX_DONE: characters transmitted (CRC included)
  - OVERFLOW: events dropped since the previous OVERFLOW event,
    saturating at 4095 (DROP_COUNT keeps a 16-bit saturating total, decision 2026-10-25)
  - TS_ROLLOVER: rollover epoch counter, low 12 bits
- [39:0]  timestamp (µs)
  - SOF, BYTE: falling edge of the character's start bit
  - EOF, TX_DONE: end of the last stop bit of the frame, NOT the moment the
    t3.5 silence expires (response time = response SOF − request EOF)
  - OVERFLOW: when the event is emitted (space returned)
  - TS_ROLLOVER: 0
- All reserved bits are 0; the host ignores them.

## 4. Host tool (host/, Python ≥ 3.10)

- Package `rtutap`: transport (pyserial), COBS framing, event decoder,
  frame assembler, Modbus RTU decoder (FC 01, 02, 03, 04, 05, 06, 0F, 10 and
  exceptions), request/response pairing with response-time measurement.
- CLI:
  - `rtutap sniff --port COMx --baud 9600 --parity E`: live table with time,
    inferred direction, slave id, function, decoded payload, CRC status,
    response time, timing warnings;
  - `rtutap send --slave 1 --fc 03 --addr 0 --count 2` (adapter mode);
  - `rtutap replay capture.bin` (offline decode);
  - export `--csv`, `--jsonl`.
- Link protocol (docs/host_protocol.md): COBS-framed packets
  `[type u8][seq u8][payload]`. Device→host: EVENTS (k × 8-byte LE event
  words), STATUS, ACK. Host→device: CONFIG, SET_MODE, SEND_FRAME,
  GET_STATUS. `seq` detects dropped packets.

## 5. Test strategy

Environment: simulation runs in WSL Ubuntu (see docs/ag32/SIM_FLOW.md):
Icarus 12, Verilator 5, Yosys, GTKWave, cocotb + pytest in ~/.venvs/rtutap.
Build directories under ~/ (not /mnt/d). Makefile targets: `make lint`,
`make test` (fast everyday set, target < 5 min), `make test-full` (adds the volume runs, the full matrix and
`make mutate`; run it at every phase gate), `make test-<module>`, `make mutate` / `make mutate-<module>`, `make synth`,
`make waves-<module>`. Volume tests are marked `full`, mutation checks `mutation`. Seeded randomness; print the seed on failure.

Mutation check (required for every module): the RTL is damaged on purpose (wrong polynomial, bit order or parity sense,
off-by-one tick, ignored flag, state not held, ...) and the module's testbench must fail on every mutant (a failing
cocotb test; a build error or a hang does not count). A surviving mutant is reported and the test strengthened, never
the mutant weakened. The mutants and which test catches each are listed in the module's doc under docs/.

Default matrix: CLK_HZ ∈ {12 MHz, 48 MHz, 100 MHz} ×
baud ∈ {1200, 9600, 19200, 38400, 115200}, unless noted.

- baud_gen: measured tick rate vs ideal, error < 0.5%.
- uart_rx: 10k random bytes for every parity/stop combo; ±2.5% remote baud
  offset gives zero errors; sweep offset and REPORT (not assert) the limit;
  glitch < ½ bit on idle → no byte; stop bit low → framing_err; wrong parity
  → parity_err; break; back-to-back bytes.
- uart_tx: cocotb UART monitor decodes output; TX→RX loopback 10k bytes.
- crc16_modbus: `01 03 00 00 00 01` → CRC bytes `84 0A`; 10k random frames
  vs Python reference; residual = 0 check.
- frame_detector: split at > t3.5; flag gaps in (t1.5, t3.5); normal below
  t1.5; fixed timings above 19200; bad CRC → crc_ok = 0; 3-byte and 257-byte
  frames flagged; register overrides.
- auto_de: DE high no later than the start bit edge; low within 1 bit time
  after the final stop bit; never low mid-character (0x00, 0xFF, 0x55,
  random); back-to-back characters keep DE high.
- tx_path: waits idle ≥ t3.5 before sending; appended CRC correct. Bus safety: DE pin 0 in
  SNIFF / LOOPBACK / reserved mode (simulation + `make prove-de`), power-up and reset, back-off
  when the bus becomes busy during the lead, collision / missing echo, abort in every state.
- event_fifo: full/empty, drop counting, OVERFLOW event.
- rtutap_core integration: a cocotb Modbus bus model drives RX with
  realistic request/response transactions (configurable turnaround, injected
  errors). The event stream is dumped to a file AND decoded by the real host
  Python decoder; decoded frames must match what the bus model sent.
- Host: pytest for COBS, event parsing, frame assembly, every FC and
  exception, request/response pairing, with fixtures including RTL sim dumps.
- CI: GitHub Actions skeleton (lint, cocotb, pytest, Yosys stat). It only
  runs after the final push, so local `make test` is the gate for every phase.
- Hardware (later, docs/hw_test.md checklist): loopback self-test, sniffing a
  known-good ESP32 RS485 bridge ↔ STM32 node, DE timing vs logic analyzer.

## 6. Phases (each ends with tests passing and my approval)

0. Scaffold: repo tree, Makefile, toolchain check script, CI skeleton,
   README stub, docs/architecture.md, finalized event format.
   (Simulation toolchain install: already done.)
1. baud_gen, uart_rx, uart_tx + tests.
2. crc16_modbus + tests.
3. timestamp, frame_detector + tests.
4. auto_de, tx_path + tests.
   Done (plan: docs/phase4_plan.md; docs/auto_de.md, docs/tx_path.md). Decisions recorded there:
   - DE lead / tail are registers in 1/16-bit units (like STM32 DEAT/DEDT), 8 bits each; **reset values lead 1, tail 0** (Phase 5 register DE_TIMING; the lead covers the
     transceiver's driver-enable time, the tail is 0 because the stop bit is the idle level).
   - `own_tx` (frame_detector input) is high from the first accepted character until one tick after the last one ended; it relies on the transceiver echo (/RE enabled, section 2).
   - `bus_idle` (frame_detector output) is the one safe idle signal for tx_path: false after reset until t3.5 of silence has been seen (D1).
   - TX_DONE flags collision / echo_missing / aborted / backed_off, emitted before the EOF of our own frame (D2); collision and missing echo stop the frame at a character
     boundary, `echo_check` (default on) switches the check off for boards with /RE tied to DE (D3); no hardware wait timeout, abort works in every state (D4).
   - The DE pin is gated by the mode register and proven 0 for every internal state outside ADAPTER (`make prove-de`).
   Phase 5 consumers: mode encoding 00 SNIFF (reset) / 01 ADAPTER / 10 LOOPBACK / 11 reserved; registers TX_FIFO, TX_CTRL (send, append_crc, abort, flush, echo_check),
   TX_STATUS (state, fifo_count, overflow, wr_rejected, mode_rejected), DE_TIMING; write BAUD_CFG / LINE_CFG while the core is held in reset (cold-start silence is measured with the live configuration).
5. event_fifo, regs, rtutap_core + integration test + Yosys report.
   Done (docs/phase5_plan.md = approved plan and deviations; docs/registers.md = the normative register map; docs/event_fifo.md; docs/rtutap_core.md; docs/synth_native.md = native result: 1422 LUT4 /
   3 M9K / min 106.2 MHz over 3 seeds). The items below are the original plan text; where the implementation differs, the docs above win (DROP_COUNT 16 bit, EVENT_COUNT cut, CTRL.run).
   TODO: read-only CLK_HZ register so firmware computes BAUD_CFG (`baud_inc`) without hardcoding the clock.
   TODO: map `frame_detector.line_low_long` to a STATUS bit (read-only, no sticky needed: it follows the line) and have the host
   tool warn "bus held low — check A/B polarity or bias resistors" while it is set.
   Core wiring of the event stream (docs/timestamp.md): `ev_grant` for TS_ROLLOVER (and TX_DONE) = no higher-priority event valid
   in this clock; `ev_dropped` of frame_detector = the FIFO's drop pulse; the FIFO must accept one push per clock.
   TODO: BRAM budget plan (device: 4 M9K blocks, shapes and measured allocation in docs/ag32/FPGA_RESOURCES.md §1a).
   The FPGA event FIFO only has to cover the CPU read latency, so it stays small; the large buffer for USB stalls lives
   in CPU RAM (128 KB SRAM; an 8-byte event ring of 32 KB = 4096 events). Justification at 115200 baud (the highest
   supported rate):
   - peak event rate = one BYTE event per character; the shortest character (8N1, 10 bits) is 86.8 µs → at most
     11.5k events/s, plus one extra event (SOF) at each frame start. The worst-case frame (256 bytes) is 258 events in
     22 ms. Frames of 4 bytes give only 6 events per 2.1 ms (t3.5 = 1750 µs above 19200 baud), i.e. 2.8k events/s.
   - required FPGA depth = peak rate × worst-case CPU service latency: 1 ms → 12 events, 5 ms → 58 events. A depth of
     128 events covers 11 ms, 256 events 22 ms (one whole 256-byte frame); firmware drains from an interrupt, so the
     expected latency is tens of µs.
   - CPU RAM ring: 4096 events = 0.36 s of continuous worst-case traffic, i.e. a host-side stall of up to 0.36 s is
     absorbed without loss; the host link needs 92 kB/s at that rate (USB FS CDC is fine; a 115200-baud UART
     fallback is NOT, it would need about 1 Mbaud: decide in Phase 7).
   - BRAM split (measured): TX FIFO 256×8 = **1 block** (one maximum Modbus frame). Event FIFO option B (recommended):
     256×64 = **2 blocks**, 256 events, single-cycle push / pop. Option A (fallback if blocks are needed elsewhere): one
     256×36 block holding 128 events as two 32-bit words (write takes 2 clocks per event, so a 2-entry staging register is
     needed for back-to-back SOF + BYTE; reads are lo then hi, matching the register interface). Total 3 of 4 blocks
     (option B) or 2 of 4 (option A); the Supra report decides at the Phase 5 yosys-report step.
6. Host Python package + CLI + tests + end-to-end with sim dumps.
   The `host/` decoder must decode the same simulation dumps as the Phase 5 reference decoder in `tb/common`; then decide whether to keep the tb decoder as a cross-check.
   TODO: an optional **compact per-frame record format** for high bus baud rates (an 8-byte event per character is 92 kB/s at 115200 baud, more than a 115200-baud UART link or a slow
   host can take): e.g. one record per frame (start timestamp, length, flags, payload, EOF stamp) instead of SOF/BYTE/EOF events. Defined together with docs/host_protocol.md; the FPGA event stream stays as is.
7. AG32 platform: APB wrapper (start from platform/ag32/trial/ag32_probe),
   host link firmware (USB CDC or UART fallback), pin mapping for RX/TX/DE,
   flashing via the ag32-build-flash skill.
8. Docs polish: README with block diagram, waveforms, usage, CI badge.

Out of scope for Claude Code: the KiCad carrier board (I do it myself).

## 7. Repository layout

    rtutap/
    ├── rtl/            synthesizable modules
    ├── tb/             cocotb testbenches (one folder per module) + bus model
    ├── platform/ag32/  APB wrapper, firmware, pin constraints, trial/
    ├── host/           Python package + tests
    ├── hardware/       KiCad project (mine)
    ├── docs/           SPEC, architecture, registers, event format,
    │                   host protocol, hw tests, ag32/
    ├── scripts/        toolchain check script, helpers
    ├── .claude/skills/ project skills
    ├── Makefile
    └── .github/workflows/ci.yml
