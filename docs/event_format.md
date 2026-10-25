# RTUtap event word format (v1)

Finalized in Phase 0 (decisions approved by the project owner, 2026-10-24). Source of truth together with
[SPEC.md](SPEC.md) §3. RTL (`event_fifo`, `frame_detector`, `rtutap_core`), the CPU firmware (moves words only) and the
host decoder (`host/`) must all follow this file.

## Word layout (64 bit)

```text
 63    60 59        52 51          40 39                                  0
+--------+------------+--------------+-------------------------------------+
|  type  |   flags    |     aux      |            timestamp (µs)           |
| 4 bit  |   8 bit    |    12 bit    |               40 bit                |
+--------+------------+--------------+-------------------------------------+
```

| Field | Bits | Notes |
|---|---|---|
| type | [63:60] | table below; **0 = invalid**: an all-zero word means a bug (uninitialised FIFO, bus error) |
| flags | [59:52] | flag *n* is word bit 52+*n*; meaning depends on type |
| aux | [51:40] | aux bit *n* is word bit 40+*n*; meaning depends on type |
| timestamp | [39:0] | free-running 40-bit µs counter (~12.7 days) |

On the host link a word is 8 bytes, little-endian (SPEC §4). Registers expose it as lo = `[31:0]`, hi = `[63:32]`.

**Reserved bits are written as 0 by the hardware and must be ignored by the host.** Reserved type codes 7–15 must be
ignored (skipped) by the host, not treated as an error.

## Types

| Code | Name | Flags | aux | Timestamp |
|---|---|---|---|---|
| 0 | *invalid* | – | – | – |
| 1 | SOF | 0 (reserved) | 0 | falling edge of the first character's start bit |
| 2 | BYTE | bits 0–4 below | [7:0] data, [11:8] = 0 | falling edge of this character's start bit |
| 3 | EOF | bits 0–6 below, bit 7 reserved = 0 | byte count, saturating at 4095 | end of the last stop bit of the frame |
| 4 | OVERFLOW | bit 0 = saturated | events dropped since the previous OVERFLOW event, saturating at 4095 | moment the event is emitted (space returned) |
| 5 | TS_ROLLOVER | 0 | rollover epoch counter, low 12 bits | 0 |
| 6 | TX_DONE | bits 0–3 below, 4–7 reserved = 0 | number of characters put on the line, CRC bytes included | end of the last stop bit of the transmitted frame |
| 7–15 | reserved | | | |

### BYTE flags

| Bit | Name | Meaning |
|---|---|---|
| 0 | parity_err | parity mismatch on this character |
| 1 | framing_err | stop bit read low |
| 2 | break | line held low for a whole character (data = 0x00, framing_err also set) |
| 3 | gap_violation_before | idle gap before this character was in (t1.5, t3.5) inside a frame |
| 4 | own_tx | character sent by our own transmitter (ADAPTER mode echo) |
| 5–7 | reserved | 0 |

### EOF flags

| Bit | Name | Meaning |
|---|---|---|
| 0 | crc_ok | CRC over the whole frame including its CRC bytes is 0 |
| 1 | any_parity_err | at least one BYTE of the frame had parity_err |
| 2 | any_framing_err | at least one BYTE of the frame had framing_err |
| 3 | gap_violation | at least one gap_violation_before inside the frame |
| 4 | too_short | fewer than 4 bytes |
| 5 | too_long | more than 256 bytes |
| 6 | overflow_in_frame | events were dropped while this frame was being received |
| 7 | reserved | 0 |

### TX_DONE flags (amended in Phase 4, decision D2, 2026-10-25)

| Bit | Name | Meaning |
|---|---|---|
| 0 | collision | the echo of a character did not match the byte sent (data, parity or framing error), or an echo came when none was expected: the frame was stopped after that character |
| 1 | echo_missing | a character ended and its echo had not arrived (receiver off, `/RE` tied to DE, wiring): the frame was stopped after that character. Not raised with `echo_check = 0` |
| 2 | aborted | not all bytes were sent: CPU abort, collision / missing echo before the last character, mode change, or the send was refused (empty FIFO, FIFO overflow) |
| 3 | backed_off | the bus became busy during the DE lead at least once (nothing had been sent; the frame went out later). Informational |
| 4–7 | reserved | 0 |

One TX_DONE per `send` command, always. aux counts the characters started on the line (a refused send or an abort while waiting: 0).

SOF and EOF carry no `own_tx` flag: the host derives it from the frame's BYTE events. A frame we transmit is reported as
SOF / BYTE… (own_tx on the BYTEs) / **TX_DONE** / EOF: TX_DONE is emitted at the end of the last stop bit, the EOF t3.5 later (it needs the silence).
If the TX_DONE grant is withheld (the event bus is busy), TX_DONE can come after the EOF. The host matches TX_DONE to the last frame with `own_tx` BYTEs; a
send that never reached the line (aux 0) has no frame at all. Without an echo (`echo_check = 0` on hardware that does not hear itself) there is only TX_DONE.

## Timestamp reference points

- **SOF and BYTE:** falling edge of the character's start bit.
- **EOF and TX_DONE:** end of the last stop bit of the frame — **not** the moment the t3.5 silence expires.
  Response time = response SOF − request EOF.

Implementation note (informative): the frame detector sees the end of the frame only t3.5 later, so it keeps the
timestamp of the end of the last character. It latches the µs counter at `char_end`: the 7th tick16 after the centre of
the character's last stop bit (the stop bit ends at tick 16 of its bit), which is the same instant as "start-bit
timestamp + `char_bits × bit_time`" of the local BAUD_CFG without any arithmetic. The EOF event is emitted when the
silence reaches t3.5 (idle-high time counted from `char_end`), always *before* the next SOF, and carries the earlier
timestamp. `char_end` sits on the 16× tick grid, so **the EOF stamp is quantized to up to 1/16 bit (≈ 6.5 µs at 9600 baud,
≈ 0.54 µs at 115200)** — this bounds the accuracy of response times (response SOF − request EOF) on top of the remote-clock
term below; the same quantization applies to the µs-based thresholds (fixed timings, overrides), whose gap starts at `char_end`.

Clarifications fixed in Phase 3 (docs/frame_detector.md, docs/timestamp.md):
- **TS_ROLLOVER `aux`** = number of rollovers since reset, including this one (the first one carries 1), 12 bits, wrapping.
- **`own_tx`** is the value of the `own_tx` input at the character's start edge (2…3 clocks after the real falling edge).
- **Break**: a break (line held low for ≥ one character) is one BYTE (data 0x00, framing_err + break) and the frame stays
  open; the silence is counted in idle-high time, so EOF comes t3.5 after the line is released, and carries the end of the
  break *character* (not of the low period) as its timestamp. A noise glitch on an idle line delays EOF by about the time
  `uart_rx` needs to reject it (~9/16 bit).
- **`overflow_in_frame`** is set when the FIFO reports a dropped push while a frame is open (SOF taken … EOF taken), whichever
  event was dropped.

**Accuracy of the EOF / TX_DONE timestamp (received frames).** The EOF timestamp is
`last start edge + char_bits × bit_time`, where `bit_time` comes from the *local* BAUD_CFG, not from the remote
transmitter. If the remote clock is off by *e* (fractional), the true character time differs by `e × char_bits` bit times,
so the error of the EOF timestamp grows linearly with the remote baud offset: about `e × char_bits` bit times, i.e. for
an 11-bit character a 2 % offset gives ≈ 0.2 bit time (0.22 exactly; ≈ 23 µs at 9600 baud). The error is confined to
that last character (the start-edge timestamp itself is exact) and does not accumulate over the frame.
TX_DONE is not affected: our own transmitter uses the local bit time.

## Ordering and 40-bit wrap

- Words are delivered in emission order. Timestamps are non-decreasing in that order, except across a
  TS_ROLLOVER (timestamp 0) and **between the TX_DONE and the EOF of the frame we sent**: both stamp the end of the last stop bit (TX_DONE from the transmitter, the EOF
  from the echo's `char_end`), and the two instants differ by a few clocks, so the stamps can differ by ±1 µs in either direction (measured −1 … +1 µs).
- **Host rule for extending timestamps beyond 40 bits:** keep an epoch counter; increment it on every
  TS_ROLLOVER (the `aux` epoch lets the host resynchronize after dropped packets). A SOF/BYTE/EOF/TX_DONE word that
  follows a TS_ROLLOVER but has a timestamp in the upper half of the range (≥ 2^39) was stamped *before* the wrap
  (its emission was delayed) and belongs to the previous epoch.
- OVERFLOW marks a hole in the stream: words between the last delivered event and the OVERFLOW word were lost.
  The `DROP_COUNT` register keeps a 16-bit saturating total (docs/registers.md); aux/flags only report the count since the previous
  OVERFLOW event (flag bit 0 set when it saturated at 4095).

## Example

BYTE 0x03, parity error, start bit at t = 1 234 567 µs:
`type=2, flags=0x01, aux=0x003, ts=1 234 567 = 0x12D687`, hex digits grouped as type(1) flags(2) aux(3) timestamp(10):
`0x2_01_003_000012D687` = `0x201003000012D687`; little-endian on the link: `87 D6 12 00 00 03 10 20`.
