# Phase 5 plan — event_fifo, regs, rtutap_core

Status: **approved 2026-10-25 with changes (see "Approval and decisions"), implemented. Results: docs/event_fifo.md, docs/registers.md, docs/rtutap_core.md, docs/synth_native.md.** Original text of the plan follows.

### Approval and decisions (user, 2026-10-25)

- E1 register map approved with: config read-back cut now (BAUD_CFG, TIMING, DE_TIMING read 0), **DROP_COUNT 16 bit saturating**, OVERFLOW timestamp kept (no event_format change), VERSION and read-only CLK_HZ in the map, the DE proof also covers `CTRL.run = 0`, final map in docs/registers.md. Later in the phase: EVENT_COUNT cut (STATUS.ev_nonempty), TS_HI latch kept.
- E2 `CTRL.run` approved. E3 option B (256 × 64) kept. E4 approved: tb reference decoder now; the `host/` decoder must pass the same dumps in Phase 6, then decide about the tb decoder. E6: minimal Phase 7 targets a 9600-baud bus with UART0 at 115200, try higher rates on the DAP-Link COM port and record the maximum; Phase 6 TODO (compact per-frame record) is in the SPEC.
- Process: native synthesis (3 seeds) as soon as the core synthesizes, before the full test set; timing sign-off = all 3 seeds meet 100 MHz and min Fmax ≥ 105 MHz, fallback = lower SYSCLK; the full `make test-full` runs at the end of Phase 5.

### Deviations found while implementing

1. `nonempty` of `event_fifo` is delayed by one clock (the RAM read register lags the write), found by the FIFO model test; the read protocol needs a new read to start 3 clocks after the previous one (the APB protocol guarantees it).
2. EVENT_LO / HI read through a 32-bit hold register loaded in the setup cycle (the M9K output register is hard-wired off in the flow); no wait state, no LUTs.
3. The register decode had an address-mask bug (EVENT_HI) that the register tests found; the earlier native numbers (1356 LUT4) were superseded by the final measurement (1422 LUT4, 106.2 MHz min).
4. TIMING / DE proof: `scripts/prove_de.sh core` proves the gate for `run = 0` and `1` and all modes.

---

(original plan:) (it defines the register map, CLAUDE.md "plan approval" rule). Written 2026-10-25 after Phase 4 / 4.1.
Inputs: SPEC §3 items 9–11 and §6 Phase 5, docs/event_format.md, docs/timestamp.md (event merge), docs/tx_path.md (interface, mode encoding),
docs/synth_native.md (measured budget), docs/ag32/CPU_FPGA_INTERFACE.md (AHB→APB window, level `local_int`).

## 0. What is built

```text
 CPU ─AHB─► ahb2apb (platform, Phase 7) ─ vendor-neutral bus: addr, wdata, we, re, rdata, ready ─► regs ─► config / commands ─► rtutap_core
 rtutap_core = baud_gen + uart_rx + timestamp + frame_detector + tx_path(+uart_tx,auto_de,crc) + event_merge + event_fifo + regs
   rs485_rxd ─► uart_rx ─► frame_detector ─► ┐
   timestamp (rollover event) ───────────────┼─► event_merge (priority, 1 push/clock) ─► [push reg] ─► event_fifo (256×64, 2 M9K) ─► regs (EVENT_LO/HI)
   tx_path (TX_DONE) ────────────────────────┤                                              └─ drop pulse ─► frame_detector.ev_dropped
   OVERFLOW (inside event_fifo) ─────────────┘
   tx_path.txd / .de ─► rs485_txd / rs485_de (de is the gated pin, straight to the port)      regs.irq ─► local_int[1:0] (platform)
```

New RTL: `rtl/event_fifo.v`, `rtl/regs.v`, `rtl/rtutap_core.v` (the merge is a few lines inside the core, tested through it). Platform wrapper (Phase 7) only adapts APB → the
vendor-neutral bus and wires `local_int`; **no logic between `rtutap_core.rs485_de` and the pin** (CLAUDE.md).

## 1. Register map (32-bit, word-aligned; 16 registers, window 0x40 bytes; address bits [5:2] decode, upper bits alias; byte lanes: always 32-bit accesses)

Reset values are what `resetn` gives; **all-zero is the safe state** wherever it matters (mode SNIFF, core held in reset, DE off). `W1C` = write 1 clears. Writes to RO registers are ignored.

| Off | Name | Acc | Bits / meaning | Reset |
|---|---|---|---|---|
| 0x00 | VERSION | RO | `[31:16]` map version (0x0001), `[15:0]` core version (0x0001) | const |
| 0x04 | CLK_HZ | RO | the `CLK_HZ` parameter in Hz (firmware computes `baud_inc = round(16·baud·2^32 / CLK_HZ)`) | const |
| 0x08 | CTRL | RW | `[0] run` (0 = whole core except this block held in reset, 1 = running), `[2:1] mode` (00 SNIFF, 01 ADAPTER, 10 LOOPBACK, 11 reserved = SNIFF), `[3] echo_off` (1 = `echo_check` off), `[4] irq_ev_en`, `[5] irq_flt_en` | 0 |
| 0x0C | BAUD_CFG | RW | `[31:0] baud_inc` | 0 |
| 0x10 | LINE_CFG | RW | `[1:0]` parity (0 none, 1 even, 2 odd, 3 = none), `[2]` two stop bits | 0 |
| 0x14 | TIMING | RW | `[15:0] T15` µs, `[31:16] T35` µs; 0 = automatic, independent per threshold | 0 |
| 0x18 | DE_TIMING | RW | `[7:0] lead`, `[15:8] tail`, in 1/16 bit | lead 1, tail 0 |
| 0x1C | STATUS | RO / W1C | `[0] ev_nonempty`, `[1] ev_overflow` (sticky: an event was dropped; **W1C**), `[2] line_low_long` (live, follows the line), `[3] bus_idle`, `[6:4] tx_state` (0 idle 1 wait 2 lead 3 char 4 tail 5/6 done), `[7] tx_overflow`, `[8] tx_wr_rejected`, `[9] tx_mode_rejected`, `[10] reserved`, `[19:11] tx_fifo_count` (0..256), `[20] run` (mirror) | 0 |
| 0x20 | EVENT_LO | RO | `[31:0]` of the head event; reading it has no side effect | 0 |
| 0x24 | EVENT_HI | RO | `[63:32]` of the head event; **reading it pops** the event. Empty FIFO reads 0 (type 0 = invalid, event_format.md) and pops nothing | 0 |
| 0x28 | EVENT_COUNT | RO | `[8:0]` events in the FIFO (0..256) | 0 |
| 0x2C | DROP_COUNT | RO / clear | `[31:0]` total events dropped since cleared; **any write clears** | 0 |
| 0x30 | TX_FIFO | WO | `[7:0]` one byte per write (reads 0) | – |
| 0x34 | TX_CTRL | WO pulses | `[0] send`, `[1] append_crc` (sampled with `send`), `[2] abort` (every tx_path state, docs/tx_path.md §6), `[3] flush`; reads 0 | – |
| 0x38 | TS_LO | RO | `[31:0]` of the live 40-bit µs counter; **the read latches bits 39:32 into TS_HI** | – |
| 0x3C | TS_HI | RO | `[7:0]` = `ts[39:32]` as of the last TS_LO read (coherent 40-bit read: LO then HI) | 0 |

- **Interrupts:** `local_int[0] = irq_ev_en & ev_nonempty` (level; the ISR drains until `ev_nonempty` is 0), `local_int[1] = irq_flt_en & (ev_overflow | line_low_long | tx_wr_rejected …)`: fault sources are the STATUS bits `[1]`, `[2]`, `[7:9]`; cleared at the source (W1C / flush / the line).
- **Sequence for firmware (cold start, resolves the Phase 3/4 note):** with `run = 0` write BAUD_CFG, LINE_CFG, TIMING, DE_TIMING, then `CTRL = run | mode | …`. While `run = 0` the core (detector, tx_path, uart, FIFOs) is in reset and `bus_idle = 0`; the t3.5 cold-start silence is measured with the live configuration after `run` rises.
- **Mode/safety:** `CTRL.mode` flops are the only inputs of the DE gate; `run = 0` also resets `tx_path`, so DE falls in the same clock. `make prove-de` is extended to `rtutap_core` (mode flop as a free variable, same SAT statement, §7).
- **Why a window of 16 words:** fits one 4-bit decode, keeps every register in the first 64 bytes; the platform may map the 4 KB AHB slot onto it (aliases read the same registers; documented, not relied on).

## 2. event_fifo and the event merge

- **Storage:** `reg [63:0] mem [0:255]` with registered read → **2 M9K** (measured: 256×64 = 2 blocks, FPGA_RESOURCES §1a); with the TX FIFO 3 of 4 blocks, 1 spare. Fallback if a block is needed elsewhere: option A (256×36, 128 events, two clocks per push + a 2-entry staging register); not planned.
- **Depth justification (115200 baud, the highest rate, 8N1: 86.8 µs per character):** peak 11.5 k BYTE events/s plus one SOF per frame (SPEC §6 Phase 5): 4-byte frames = 6 events per 2.1 ms = 2.8 k/s; a 256-byte frame = 258 events in 22 ms.
  Required depth = rate × worst CPU service latency: 1 ms → 12 events, 5 ms → 58, 11 ms → 128; **256 events = 22 ms**, one whole worst-case frame, while the ISR latency is tens of µs. The long buffer for USB / UART stalls is the CPU RAM ring (4096 events = 0.36 s). TX_DONE and TS_ROLLOVER are rare (≤ one per frame / 12.7 days).
- **Push path (one push per clock, registered):** `event_merge` picks the producer in this clock — `frame_detector` > TX_DONE > TS_ROLLOVER (the grants of docs/timestamp.md: `tx.ev_grant = ~det.valid`, `roll.ev_grant = ~det.valid & ~tx.valid`) — as a 64-bit AND-OR into a **push register** (`push_v`, `push_word`, 65 FF); the BRAM write and the full/drop decision use the register, so no combinational path leads from the detector's word mux to the BRAM. The 1-clock delay is harmless: `ev_dropped` reaches `frame_detector` one clock later (inside the frame it flags; the EOF is ≥ t3.5 away).
- **Full / drop / OVERFLOW:** pointers `wp`, `rp` (8 bit) and `count` (9 bit); `full = count == 256`. A push while `full` (or while an OVERFLOW is pending) is **dropped**: `drop_total` (32 bit, DROP_COUNT) and `drop_run` (12 bit, saturating at 4095, flag `saturated` when it clipped) count it and `ev_dropped` pulses. When space returns (`count ≤ 254`) and nothing is dropped any more, the **OVERFLOW event** (type 4, aux = `drop_run`, flags bit0 = saturated, timestamp = `ts` at emission) is pushed *before* any later event, then `drop_run` restarts. A producer event that collides in exactly that clock is dropped and starts the next hole (one extra OVERFLOW word with a count of 1, never a lost marker, never reordering). Order of the stream is the order of pushes.
- **Read path:** `rp` addresses the BRAM; the head word is the BRAM output register, valid 2 clocks after a pop (address update + read latency). `regs` stretches `ready` (low) for EVENT_LO / EVENT_HI reads in those 2 clocks, so back-to-back pops are safe regardless of the CPU's access spacing; `ev_nonempty = count != 0`.
- **Tests (`make test-event_fifo`):** empty/full, exact `count`, the 256th/257th push, drop counting (`drop_total`, `drop_run`, saturation at 4095 with the flag, 32-bit total), the OVERFLOW word exactly (type, flags, aux, timestamp) and its position in the stream, the colliding-clock case, pop/push in the same clock at every fill level, read latency + `ready` stretch, reset, power-up-without-reset (empty). Mutants (≈ 40): full at 255/257, count not decremented on pop, pointer wrap, pop on empty, OVERFLOW before/after the wrong event, aux off by one, saturation missing, drop not counted while OVERFLOW pending, `ev_dropped` missing, reset not clearing a pointer, …

## 3. regs

- Vendor-neutral bus `addr[5:2], wdata[31:0], we, re, rdata[31:0], ready`; one clock write, read = registered data (below). Tests (`make test-regs`): reset value of every register, read/write of every RW bit and mask, W1C, DROP_COUNT clear-on-write, EVENT pop only on EVENT_HI, TS_LO/TS_HI coherence while the counter rolls, TX_FIFO / TX_CTRL pulses (one clock, `send` + `append_crc` sampled together), `run` gating, mode reset value, `ready` stretch, interrupt levels, all-zero power-up. Mutants (≈ 35): wrong bit of a field, W1C that clears on 0, pop on LO, TS hi not latched, lead/tail reset swapped, alias decode wrong, …
- **Read-mux structure (cheap and fast):** the APB/bus address is decoded **once, in the setup phase, into a registered one-hot select** (16 FF); the read data register is `rdata <= OR over i of (sel_i & src_i)` — an AND-OR with at most two LUT4 levels per bit because most registers have a few valid bits and the wide ones (BAUD, TIMING, EVENT_LO/HI, DROP, TS_LO) occupy disjoint select lines; **no address decode, no comparator and no BRAM output on the same path as the mux** (the BRAM output register is a source flop; the head word is not recomputed). `ready`/stretch comes from registered flags. Writes are decoded the same way (registered one-hot `we_i`) so the config registers are plain enable flops (no LUT).
- **Cut candidates in the mux:** config read-back (BAUD, TIMING, DE_TIMING) is the largest discretionary source (80 bits ≈ 40 LUT4); firmware keeps a shadow copy if it is cut.

## 4. rtutap_core

Wires `baud_gen`, `uart_rx`, `timestamp`, `frame_detector`, `tx_path`, the merge and `event_fifo`; parameters `CLK_HZ` (default 100 MHz). Ports: `clk`, `resetn`-derived `rst` (synchronous, from the platform), `rs485_rxd`, `rs485_txd`, `rs485_de`, the vendor-neutral register bus, `irq[1:0]`. `run = 0` resets everything but `regs`. Integration test (`make test-rtutap_core`): the cocotb Modbus bus model drives RX with realistic request/response transactions (turnaround, injected errors); the event stream is read **through the register interface** (EVENT_LO/HI, as firmware will) and dumped to a file; decoded by a small reference decoder in `tb/common` — the **real host decoder does not exist before Phase 6**, so the cross-check with `host/` is added in Phase 6 (deviation from SPEC §5, to be approved with this plan). Also: ADAPTER send through TX_FIFO/TX_CTRL, the whole register sequence of §1, FIFO overflow under a stalled reader (OVERFLOW word, DROP_COUNT, `ev_overflow`), interrupts, `run` gating, power-up without reset.

## 5. LUT4 budget (estimates; measured = Yosys/Supra at the end of the phase)

Starting point (docs/synth_native.md, Phase 4.1 re-measure pending): the Phase 1–4 design is **1079 LUT4 native**, of which ≈ 35 are the wrapper's observers (event XOR fold, ts parity) and ≈ 45 the wrapper's register file + read mux, which Phase 5 replaces. Gate ≤ 70 % = **1478**, so the budget for everything new is ≈ 399 + 80 ≈ **480 LUT4**.

| Item | LUT4 est. | FF est. | Note |
|---|---|---|---|
| Registered one-hot write/read decode | 14 | 32 | 16 + 16 flops |
| Config registers (BAUD 32, LINE 3, TIMING 32, DE 16, CTRL 6) | ~5 | 89 | enable flops; only the DE reset value needs set |
| Read mux (≈ 280 source bits, AND-OR) | **~120** | 32 (rdata) | biggest item; cut candidate #1 |
| STATUS assembly, W1C sticky, irq | ~12 | 4 | |
| TS_HI latch | 0 | 8 | |
| event_fifo control (wp, rp 8+8, count 9, full/empty, pop/push) | ~45 | 25 | |
| drop_total (32) + drop_run (12, saturating) + OVERFLOW word | ~60 | 46 | cut candidate #2 (drop_total → 16 bit saves ~17) |
| event_merge AND-OR (64 bit × 3 sources) + push register | ~95 | 65 | cut candidate #3: tx_done_ts and OVERFLOW ts share a 40-bit mux leg |
| rtutap_core glue (run/reset, mode, gate, irq) | ~6 | 3 | |
| ahb2apb bridge (platform, already in the baseline) | – | – | |
| **Total** | **≈ 360** | **≈ 300** | → whole design ≈ 980 (modules without observers) + 25 (bridge) + 360 ≈ **1365 LUT4 = 65 %** |

Margin to the 1478 gate: ≈ 110 LUT4 (placement and the 64 % → real-flow inflation are not modelled). **What to cut first if the measurement is over 1478:** (1) config read-back of BAUD/TIMING/DE_TIMING (−40), (2) DROP_COUNT 32 → 16 bits (−17), (3) merge leg for OVERFLOW timestamp (stamp at the pop of the marker instead of at emission, needs your OK as it changes event_format) (−40), (4) `EVENT_COUNT` 9-bit read (−5), (5) TS_HI latch (firmware reads TS_LO twice) (−8 FF). None of the cuts touches bus safety. Note: the generic `rtutap_core` number (`make synth`) will cross the 1000 early-warning line (expected ≈ 1300, hard limit 1500); I will report it as required, the real-flow 70 % gate is the one that decides.

Timing (sign-off: all 3 seeds ≥ 100 MHz and min ≥ 105 MHz, CLAUDE.md; measured after every phase): registered push, registered one-hot selects, registered read data, BRAM outputs used as source flops; the Phase 4.1 fix already took `rxd_s`/`cnt_en` off the detector's critical path. Measure with 3 seeds as in 4.1.

## 6. Tests, mutants, gates

| Module | Tests | Mutants | Command |
|---|---|---|---|
| event_fifo | §2 | ≈ 40 | `make test-event_fifo`, `make mutate-event_fifo` |
| regs | §3 | ≈ 35 | `make test-regs`, `make mutate-regs` |
| rtutap_core | §4 + `prove-de` on the core | ≈ 20 wiring mutants (grants swapped, ev_dropped missing, run ignored, mode path, …) | `make test-rtutap_core`, `make mutate-rtutap_core` |

New process rule applies: the phase gate runs `make test` + `test/mutate-<module>` for the three new modules (and `lint`, `synth`); the **full `make test-full` runs once at the end of Phase 5**. Runtime estimate: new tests ≈ 4 min in `make test`; new mutants ≈ 95 × ~8 s ≈ 12 min wall (4–6 workers); the end-of-phase `test-full` ≈ 35 min (30 now + the new modules) — **it will exceed the old 35 min budget slightly; I will report before trimming** (CLAUDE.md rule).
Then the end-of-phase native synthesis of the **complete core** (platform wrapper = ahb2apb bridge only), 3 seeds, results in docs/synth_native.md; Yosys generic report (`make synth`) for `rtutap_core`.

## 7. Bus safety carried into the core

- `rs485_de = tx_path.de`, which is `de_core & (mode == ADAPTER)` with `mode` = `CTRL[2:1]` flops of `regs`; `run = 0` resets `tx_path`. **`scripts/prove_de.sh` also runs on `rtutap_core`** (all flops free, `-set` on the mode flop value): DE pin 0 for every internal state unless `CTRL.mode == 01` — covering the register → gate path, not only `tx_path`. Test + mutants: register-level `sniff_mode_never_drives` through the bus (writes of every TX register in SNIFF), `mode_switch_mid_frame` through CTRL, `run=0` while sending, power-up without reset (all registers 0 ⇒ DE 0, txd 1).
- Reset/power-up: the core is held in reset (`run = 0`) and mode SNIFF with every register 0.

## 8. Decisions I need from you

| # | Decision | Recommendation |
|---|---|---|
| E1 | The register map of §1 (16 words, offsets, bit fields, reset values, W1C/pop semantics, TS coherence by LO-then-HI) | approve; changes are cheap now, expensive after the firmware exists |
| E2 | `CTRL.run` (core held in reset until configured) instead of "write config while idle" — solves the cold-start config problem | yes |
| E3 | Event FIFO option B (256 × 64, 2 M9K); TX FIFO 1; one block spare | yes |
| E4 | Integration test decodes with a small reference decoder in `tb/`; the `host/` decoder cross-check moves to Phase 6 (it does not exist yet) | yes (deviation from SPEC §5) |
| E5 | Cut order of §5 if the measurement is over budget; OVERFLOW stamp stays "when emitted" unless you approve cut (3) | yes |
| E6 | Minimal Phase 7 over UART0/COM17 (CLAUDE.md order): note that 8-byte events at 11.5 k/s are 92 kB/s, while 115200 baud carries 11.5 kB/s — the minimal firmware must either use a much higher UART0 baud (the DAP-Link COM speed limit is **[U]**) or send a compact record (BYTE = 4 bytes: flags/type, data, ts32). I will plan it in the Phase 7a note; the register map above supports both | for information |
