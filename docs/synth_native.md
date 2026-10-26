# Native synthesis (Yosys + Supra) of the Phase 1–4 RTL — real LUT4 / FF / block RAM

Measured 2026-10-25 (end of Phase 4), **build only, nothing was flashed**, with the project's flow: `platform/ag32/trial/ag32_rtl_synth/run_synth.ps1` (derived from the Phase 1
trial `ag32_uart_synth`): the `rtl/` modules are copied into `logic/`, wrapped by `logic/rtl_synth_ip.v` (probe AHB/APB bridge + a register file that keeps every module output
observable), built through the `ag32-build-flash` skill script with `-Logic` and **without** `-Flash` (`pio run -t prelogic`, Yosys `af_map`, Supra P&R `af_run --mode NATIVE`, firmware build). Device
AGRV2KL100 (2112 LUT4, 2112 FF, 4 M9K, FPGA_RESOURCES §1a), 100 MHz constraint on `bus_clock`. Logs: `build_logs/` of the trial (git-ignored); the table below is the record.

## Results

Variants add one module at a time; a module's cost is the difference to the previous variant. LUT4 / FF are the Yosys map counts (`map.log`), "Supra" the packing statistics of the P&R step.

| Variant | Contents | LUT4 | FF | Supra LUT / Reg | M9K | Fmax (100 MHz constraint) |
|---|---|---|---|---|---|---|
| 0 | bridge + register file (baseline) | 64 | 145 | 68 / 145 | 0 | 174.7 MHz |
| 1 | + baud_gen | 64 | 145 | 68 / 145 | 0 | 183.7 MHz — *baud_gen was pruned: nothing in this variant observes `tick16`* |
| 3 | + uart_rx | 137 | 196 | 142 / 196 | 0 | 158.0 MHz |
| 7 | + timestamp | 243 | 259 | 248 / 259 | 0 | 144.0 MHz |
| 15 | + frame_detector (incl. its crc16_modbus) | 680 | 465 | 686 / 465 | 0 | 116.7 MHz |
| 31 | + tx_path (incl. uart_tx, auto_de, crc16_modbus, FIFO) | **1079** | **685** | **1086 / 685** | **1** | **99.95 MHz** |
| 33 | baud_gen + auto_de alone (request / busy from registers) | 153 | 200 | 157 / 200 | 0 | 169.9 MHz |

Per module (differences; they include the observers in the wrapper: ≈ 21 LUT4 for the XOR fold of the event words, ≈ 14 for the timestamp parity):

| Module | LUT4 | FF | M9K | Generic Yosys estimate (`make synth`) |
|---|---|---|---|---|
| baud_gen + uart_rx | 73 | 51 | 0 | 86 + 47 (+ uart_tx 55 inside tx_path) |
| timestamp (with its rollover event path) | 106 | 63 | 0 | 85 / 62 |
| frame_detector (with crc16_modbus) | 437 | 206 | 0 | 376 / 215 |
| tx_path (uart_tx, auto_de, crc, FIFO control, echo check, TX_DONE, 12 FF of write / command registers) | 399 | 220 | **1** (256 × 8 TX FIFO) | 471 / 206 + 1 memory (the generic number is noisy: 353 before the last timing change, the native one moved by 4) |
| auto_de alone (33 − 0, includes a baud_gen of ≈ 35 LUT4 / 33 FF) | ≈ 54 | ≈ 22 | 0 | 54 / 20 |
| **Whole design, Phases 1–4 (31 − 0)** | **1015** | **540** | **1** | ≈ 1065 (86 + 47 + 471 + 376 + 85) |

The native numbers are *higher* than the generic ones for the two big modules because they include the wrapper's observers and register interfaces; for planning use the native column.

## Headroom for Phase 5 and the Phase 7 gates

- **LUT4:** variant 31 uses 1079 / 2112 = **51.1 %** (Supra: 1086 = 51.4 %). Gate ≤ 70 % = 1478: **399 LUT4 left** for `event_fifo` (small: the storage is block RAM), `regs`, the platform wrapper (bridge + register file are already in the 64 of the baseline) and growth. Hard limit 2112: 1033 left.
- **FF:** 685 / 2112 (32 %).
- **M9K:** 1 of 4 used (TX FIFO, confirmed as one block in the real flow); Phase 5 event FIFO option B (256 × 64) takes 2 → 3 of 4, option A (256 × 36) 1 → 2 of 4. The block-RAM budget plan stands.
- **Fmax — NOT met yet (post-placement figure; see "Phase 4.1 re-measurement" for post-routing, 3 seeds):** the complete Phase 1–4 design reaches **99.95 MHz** (slack −0.005 ns) against the 100 MHz constraint and the Phase 7 sign-off gate is ≥ 110 MHz. History: the first run of variant 31 gave **71.8 MHz**; the critical path was `exp_pend` → `echo_bad` (8-bit compare) → `halt` → `feed` → `accept` → CRC XOR network. Fixed in the RTL: the CRC folds from a registered strobe / byte (`fold_*`, +10 FF) and `echo_bad` is no longer in `halt` (the echo arrives ≥ 5 tick16 before the character ends, `abort_p` is registered from it). The remaining worst path is `uart_rx.rx_s2` → the clock-enable of the frame_detector gap counters (the Phase 3 `cnt_en` logic plus the cold-start clear). Placement noise between variants is ±10 MHz (variant 15 alone: 110.9 MHz before, 116.7 MHz after an unrelated change). **Open item for Phase 7 / the integration:** register `rxd_s & ~busy` for the counter enable (or pipeline the gap-counter compare) and re-measure on the complete design incl. regs and event FIFO; do not count on the 110 MHz gate being met without it. The simulation does not model timing.

## Notes

- The wrapper keeps the same register file in every variant, so the baseline (64 LUT4 / 145 FF) is common; baud_gen is only alive from variant 3 on (`uart_rx` needs `tick16`).
- Phase 1 numbers for comparison (docs/uart.md): baud_gen + uart_rx + uart_tx ≈ 135 LUT4 / 108 FF.
- To repeat: `.\platform\ag32\trial\ag32_rtl_synth\run_synth.ps1` (all variants, ~8 min) or `-Variants 15,31`. The script restores `VARIANT = 31` in the wrapper when it ends.

## Phase 4.1 re-measurement (registered gap-counter enable, 3 seeds)

Change: `frame_detector` registers `cnt_en` and the cold-start clear once (docs/frame_detector.md, "Phase 4.1"); frame_detector tests green, 101 / 101 mutants caught.
`run_synth.ps1 -Seeds 666,1,2` re-runs only the Supra P&R for seeds 1 and 2 (`af_run --mode NATIVE -X "set SEED n"`; 666 is the flow's own seed). **From here on the Fmax column is the final post-routing value**
(the Phase 4 table above quoted the first, post-placement line of the report; post-routing is the real result: e.g. variant 31 of the Phase 4 run was 99.95 MHz post-placement).

| Variant | LUT4 | FF | Supra LUT / Reg | M9K | Post-routing Fmax, seeds 666 / 1 / 2 | min / typical |
|---|---|---|---|---|---|---|
| 15 (… + frame_detector) | 673 | 467 | 679 / 467 | 0 | 131.4 / 125.7 / 125.2 MHz | 125.2 / 125.7 |
| 31 (Phase 1–4 complete) | **1070** | **687** | 1077 / 687 | 1 | 109.1 / 106.0 / 100.6 MHz | **100.6 / 106.0** |

Result: the detector alone is now well above the 110 MHz target (125–131 MHz, was 111–117). **The complete design is not yet at ≥ 110 MHz: min 100.6, typical 106.0, best 109.1 MHz.**
LUT4 1070 (was 1079): −9 from the removed combinational enable; the CRC change of Phase 4 stays.

**Critical path (report only, nothing else changed yet):** in all three seeds the worst setup path ends in the wrapper's observer `ev_x`, not in a design register:
`frame_detector.eof_r / p_byte` (seed 2: `tx_path.done_ts[28]`) → combinational event-word mux (`ev_word_m`: detector word, TX_DONE word, rollover word) → 64-bit XOR fold → `ev_x_reg`
(slack +0.84 / +0.57 / +0.06 ns at 100 MHz, data path 8.4 / 8.7 / 9.2 ns). That is the trial wrapper's "keep every event bit alive" logic — a 64-input XOR behind a 3:1 word mux in one clock — and **it does not exist in the product**: Phase 5 registers the merged event
(push register, docs/phase5_plan.md §2) before the FIFO. So the 100–109 MHz is a floor set by the measurement harness; the design's own worst path is below it and is unknown until the harness stops being the limit.
Proposed next step (needs your OK because you asked to report before changing anything else): pipeline the observer in `rtl_synth_ip.v` (register the merged word, XOR in two stages) and re-run the 3 seeds; if the design then still misses 110 MHz, report its real critical path. Otherwise measure the real thing at the end of Phase 5 (registered push, real FIFO).

## Phase 5, first measurement: the whole `rtutap_core` (before the Phase 5 test set)

Trial `platform/ag32/trial/ag32_core_synth` (build only): `core_synth_ip.v` = probe `ahb2apb` bridge + `rtutap_core` + one wrapper register for the RS-485 pins; `run_synth.ps1` (3 seeds, post-routing Fmax).
RTL as of the first complete version of `event_fifo`, `regs`, `rtutap_core` (registered push stage, registered one-hot read select, no read-back of BAUD/TIMING/DE_TIMING, DROP_COUNT 16 bit).

| | LUT4 | FF | Supra LUT / Reg | M9K | Post-routing Fmax, seeds 666 / 1 / 2 | min / typical |
|---|---|---|---|---|---|---|
| bridge + `rtutap_core` | **1441** (68.2 % of 2112; gate ≤ 1478) | 918 | 1450 / 918 | 3 (TX FIFO 1 + event FIFO 2) | 111.2 / 103.6 / 103.0 MHz | **103.0 / 103.6** |

Generic Yosys (`make synth`): `rtutap_core` 1274 LUT4 / 861 FF / 2 memories (early-warning line 1000 crossed, hard limit 1500 ok); `event_fifo` 156 / 120, `regs` 146 / 184, `tx_path` 472, `frame_detector` 380.
Estimate in docs/phase5_plan.md §5 was ≈ 1365 LUT4 native; measured 1441, **+76 over the estimate, 37 below the gate**. The plan's cut list (merge leg, DROP_COUNT width, read-back) was already partly applied; the remaining candidates are listed in the Phase 5 report.

**Real critical paths (post-routing worst setup path per seed; all three meet 100 MHz, none has margin for the 110 MHz sign-off in every seed):**

| Seed | Fmax | Worst path | Data delay | Slack at 100 MHz |
|---|---|---|---|---|
| 666 | 111.2 MHz | `tx_path.cnt[0]` (FIFO byte count) → clock-enable of a flop group | 8.0 ns | +1.01 ns |
| 1 | 103.6 MHz | event FIFO block RAM output (`u_evf.mem.0.0`) → `regs.rdata[1]` (EVENT_LO/HI read mux) | 9.1 ns | +0.35 ns |
| 2 | 103.0 MHz | `frame_detector.ce_n[2]` (char_end tick counter) → clock-enable of the gap-counter / `ts_end` group (`ce_done`, fan-out ≈ 70) | 8.9 ns | +0.29 ns |

Three different paths limit the three seeds, i.e. the design is uniformly close to the limit rather than having one bad path: (a) clock-enable fan-out of counters whose enable is a comparison (`ce_done`, `tx_path` count), (b) BRAM clock-to-output feeding the AND-OR read mux in the same clock.
Candidate fixes (each needs a decision because it reopens a finished module): register `ce_done` (char_end moves one clock, inside the existing quantization); precompute `tx_path`'s count flags; give EVENT_LO/HI one more wait state (a 32-bit hold register for the head word); none is applied yet.

## Fallback: lower SYSCLK instead of more RTL optimization (user decision, 2026-10-25)

**Sign-off rule (CLAUDE.md):** all 3 seeds meet 100 MHz post-routing and the minimum Fmax ≥ 105 MHz; once that holds, timing optimization stops.
**If it cannot be met cheaply, run the AG32 at a lower system clock (e.g. 80 or 50 MHz) instead of optimizing the RTL further.** The RTL is `CLK_HZ`-parameterized (tests at 12 / 48 / 100 MHz; the 80 / 50 MHz cells are to be added if this fallback is used).

What a lower SYSCLK changes — read from docs/ag32 and the SDK (`S` = `packages/framework-agrv_sdk/src`), nothing built or flashed:
- **FPGA core and registers:** `CLK_HZ` register (CLK_HZ, offset 0x04) reports the real clock and the firmware computes `baud_inc` from it; `timestamp` derives the 1 µs tick from `CLK_HZ` exactly (Bresenham, any integer CLK_HZ ≥ 1 MHz, docs/timestamp.md); `baud_gen` needs `CLK_HZ ≥ 16·baud` plus margin (115200 baud: ≥ 1.84 MHz, fine). At 50 MHz one tick16 at 115200 baud is 27 clocks (more resolution than at 12 MHz, which is tested).
- **UART0 (console / minimal Phase 7 link):** the baud divider is computed in software, `ibrd = pclk / baud / 16`, `fbrd` from the remainder, `pclk = SYS_GetSysClkFreq() / (SYS->PBUS_DIVIDER + 1)` [V] `S/system.c:12-28`, `S/uart.c:12-17`. So the baud rate follows automatically, the error depends on the divider: 115200 at 50 MHz (pclk = SYSCLK) gives ibrd 27 plus a 6-bit fraction (error well below 1 %); the highest rate is `pclk / 16`. **To check on hardware:** the actual `PBUS_DIVIDER` after boot (pclk may be below SYSCLK) and the highest working rate on the DAP-Link COM port (the minimal Phase 7 baud-rate experiment).
- **USB (CDC, Phase 7):** the PHY clock is a separate PLL output forced to 60 MHz whenever `USB0` is used (`PLLCLK1`), independent of SYSCLK [V] `gen_vlog:1014-1025,1170-1177`. Whether the single PLL can produce both SYSCLK = 80 or 50 MHz and 60 MHz (VCO 600–1250 MHz, PFD 4–30 MHz from the 8 MHz crystal) is checked by the build tool (`gen_vlog` reports an infeasible combination): e.g. VCO 600 MHz gives 50 and 60 MHz, VCO 960 MHz gives 80 and 60 MHz — **[U], to be confirmed by a build** before relying on it. System.h states a 100 MHz maximum for this device family.
- **CPU:** the RISC-V runs at SYSCLK, so firmware gets 20 – 50 % slower (the CPU only moves event words and commands); `UTIL_IdleMs` and timers follow `SYS_GetSysClkFreq()`. `BUSCLK` stays equal to SYSCLK, so no multicycle constraints are needed.
- **Boot/flash path:** unaffected (ROM boot loader and DAP-Link do not depend on the user SYSCLK); the FPGA configuration address and the rest of the flash rules in CLAUDE.md are unchanged.
- **Cost of the fallback:** a one-line change in the `.ve` (`SYSCLK 80`), a re-run of the native synthesis at the new constraint and the extra test cells; nothing in `rtl/` changes.

## Phase 5, after the timing fixes (sign-off measurement)

Changes since the first measurement: `frame_detector` captures `ts_end` from a registered strobe (one clock after char_end; the g16 / gus clear stays on `ce_done`: delaying it as well would have let `eof_cond` see the stale
count for one clock after `armed` rises), `tx_path` keeps `nonempty` as a flag instead of comparing the 9-bit FIFO count, `event_fifo` exports a registered `nonempty` and compares nothing wide, `regs` captures the event head half into a 32-bit hold
register in the setup cycle (EVENT_LO / HI share one read-mux source) and EVENT_COUNT is cut (register 0x28 reads 0; firmware uses STATUS.ev_nonempty). **Which of the two EVENT-read options was used:** the block RAM's built-in output register
is *not* usable here: the flow's RAM mapping (`map/share/agm/common/brams_map_m9k.v`) hard-codes `PORT*_OUTREG("no")` for inferred memories, and using the primitive directly would need a vendor primitive in `rtl/` (forbidden by SPEC §3). So the 32-bit hold register was used;
it adds no wait state (the head half is captured in cycle T from the RAM output through one 2:1 mux) and no LUTs (the 2:1 mux replaces the two read-mux sources).
(A first run of this step was invalid and is discarded: a mask error in `regs.v` made the event data unobservable, the tool removed the FIFO, 915 LUT4 / 1 M9K. A synthesis result with the wrong block-RAM count is a red flag: `run_synth.ps1` output must show **3** M9K.)

| | LUT4 | FF | Supra LUT / Reg | M9K | Post-routing Fmax, seeds 666 / 1 / 2 | min / typical |
|---|---|---|---|---|---|---|
| bridge + `rtutap_core` | **1356** (64.2 % of 2112; gate ≤ 1478, 122 left) | 922 | 1365 / 922 | 3 | **113.4 / 123.1 / 109.1 MHz** | **109.1 / 113.4** |

**Timing sign-off (CLAUDE.md, user decision 2026-10-25): all 3 seeds meet 100 MHz post-routing and the minimum is ≥ 105 MHz → met (109.1 MHz). Timing optimization stops here.** The worst paths now: seed 666 `frame_detector.l_x[1]` → `quiet` (+1.18 ns), seed 2 `uart_rx.recv` → `tx_path.state[0]` (+0.83 ns).
Placement noise between seeds is ±7 MHz; a future change that moves the minimum below 105 MHz triggers this check again (and then the lower-SYSCLK fallback above, not more RTL work).

**Does the 1356 / 1441 figure include the Phase 7 AHB/APB wrapper?** Yes for the part that costs logic: the trial wraps the core in the *same reference `ahb2apb` bridge* the product will use (generic Yosys: 24 LUT4 / 113 FF; CLAUDE.md: bridge + register file 69 LUT4) plus a reset synchronizer (2 FF) and one wrapper register that exposes the pins (≈ 8 LUT4). The Phase 7 wrapper adds only wiring: APB → `we/re/addr/wdata` (about 3 LUT4, already in the trial), `irq` → `local_int[1:0]`, pin names in the `.ve`, `resetn` → `rst` synchronizer (already in the trial). **Estimate for the real Phase 7 wrapper: +0 … +10 LUT4 beyond the figure above**, i.e. ≈ 1356 – 1366 LUT4 (64 – 65 %), still ≥ 110 under the gate. The USB CDC / UART link logic is firmware, not FPGA logic.

## Phase 5, final measurement (end of Phase 5: complete RTL, tests written)

Same flow (`ag32_core_synth`, bridge + `rtutap_core`, build only, 3 seeds, post-routing). Differences to the "after the timing fixes" run: `regs` got the read-select fix found by the register tests (EVENT_HI aliases the hold register: `raddr`), `event_fifo` exports
`nonempty` one clock later than its internal flag (so `head` is valid when it rises), and the register decode is now correct for all addresses (the earlier 1356 LUT4 was measured on a version in which the odd registers were mis-decoded, which made the select logic smaller). Treat the earlier number as superseded.

| | LUT4 | FF | Supra LUT / Reg | M9K | Post-routing Fmax, seeds 666 / 1 / 2 | min / typical |
|---|---|---|---|---|---|---|
| bridge + `rtutap_core` | **1422** (67.3 % of 2112; gate ≤ 1478, 56 left) | 952 | 1431 / 952 | 3 | **107.8 / 118.4 / 106.2 MHz** | **106.2 / 107.8** |

**Sign-off (CLAUDE.md): all 3 seeds meet 100 MHz and the minimum is ≥ 105 MHz → met (106.2 MHz, margin 1.2 MHz).** LUT4 ≤ 70 % → met (margin 56 LUT4 = 2.7 %).
Worst paths per seed (post-routing, slack at 100 MHz): seed 666 `core_rst` → clock-enable group (+0.72 ns), seed 1 `uart_rx.recv` → `tx_path.ph[2]` (+1.55 ns), seed 2 `tx_path.exp_byte[2]` → `abort_p` (+0.58 ns). The margins are thin: **any further growth of the core (or the Phase 7 platform wrapper beyond the +0 … 10 LUT4 estimate) re-opens this check**; the lower-SYSCLK fallback above is the agreed answer if it fails.
Generic Yosys (`make synth`): `rtutap_core` 1294 LUT4 / 895 FF / 2 memories, `event_fifo` 165 / 122, `regs` 148 / 214, `tx_path` 474, `frame_detector` 380.

## Phase 7b: the complete design with mode switches (AGRV2KL48, 2026-10-26)

`platform/ag32/rtutap_sniff/run_synth.ps1 -Seeds 666,1,2` (build only): platform wrapper + bridge + `rtutap_core` incl. `mode_ctrl`, LED register: **1449 LUT4 (68.6 % of 2112), 988 registers, 3 of 4 M9K, Fmax post-route 107.3 / 111.1 / 115.7 MHz** -> both Phase 7 gates met (<= 1478 LUT4, min >= 105 MHz).
Two earlier versions of `mode_ctrl` failed the gates (1482 LUT4 with a 77 MHz seed and a failed route; then 1478 LUT4 with 102.5 MHz): the table and the reasons are in [phase7b_plan.md](phase7b_plan.md) (Results). Lesson: a 21-bit counter + comparator
costs ~45 LUT4 in this flow; an LFSR prescaler with a 7-bit stable counter ~25; a combinational path from the switch synchronizers into the `tx_path` state machine cost 5 MHz on the worst seed and is registered.

## Phase 7c: the same design with `USB0 device` added (AGRV2KL48, 2026-10-26)

`rtutap_sniff.ve` gained `USB0 device` (the USB1 connector; the generator adds the 60 MHz PLL output 1 and the hard `usb0_xcvr_clk` macro). No RTL and no wrapper file changed (`git diff -- rtl platform/ag32/rtutap_sniff/logic/*.v` empty), so `make prove-de` applies unchanged and was re-run with `make lint` (all proofs PROVEN, not vacuous).
`run_synth.ps1 -Seeds 666,1,2`: **1449 LUT4 (68.6 %), 988 registers, 3 of 4 M9K -- identical to Phase 7b; Fmax post-route 107.7 (seed 666) / 106.7 (seed 1) / 114.0 (seed 2) MHz** -> both gates met again (min 106.7 >= 105, all >= 100). The 60 MHz clock only feeds the hard macro; no cross-domain path of ours.
Run-to-run spread of the same seed: seed 666 gave 109.3 MHz in an earlier invocation of the same build (the flow is not bit-reproducible between runs), so these numbers carry about +-2 MHz. An accidental fourth seed (66612, from a mis-typed `-Seeds 666,1,2` that PowerShell read as 66612 when started through `Start-Process -ArgumentList`) gave 97.4 MHz with -0.26 ns slack at 100 MHz:
the gate is defined on the three seeds above, but the design has little timing margin; start the script with `powershell -Command "& .\run_synth.ps1 -Seeds 666,1,2"`.
