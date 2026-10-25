# Phase 7b step 1 — DAP-Link virtual COM port: parity and write contiguity (2026-10-26)

Question (docs/phase7b_plan.md, D4): can ADAPTER mode use UART0 at the bus config (9600 8E1) with the PC's COM port set the same, and does a PC write stay contiguous (no gap >= 4 ms inside a frame, which would
split a Modbus frame at the t3.5 silence)? Test: firmware key `D` (`dlcheck()` in `platform/ag32/rtutap_sniff/src/main.c`) sets UART0 to 9600 8E1 and records, per received frame (>= 30 ms silence ends it), the byte count,
UART parity / framing / break / overrun flags (DR bits) and the µs gap between consecutive bytes read from the RX FIFO. `scripts/dlcheck.ps1` sends 84 frames of 8 ... 256 bytes (random data, one `SerialPort.Write` each) with the PC port
at Even, None, Odd parity in turn, then lets the firmware send 2 x 256 bytes 0..255 at 8E1 back to the PC (bus -> PC direction).

```text
bus -> PC at 9600 8E1: received 512 of 512 bytes, 0 wrong
PC Even len   8 x10: bytes ok 10/10, parity err 0, framing err 0, overrun 0, max byte gap 1148 us, gaps>2ms 0, gaps>=4ms 0
PC Even len  25 x 5: bytes ok 5/5, parity err 0, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Even len  64 x 5: bytes ok 5/5, parity err 0, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Even len  65 x 3: bytes ok 3/3, parity err 0, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Even len 128 x 3: bytes ok 3/3, parity err 0, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Even len 256 x 2: bytes ok 2/2, parity err 0, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC None len   8 x10: bytes ok 0/10, parity err 34, framing err 39, overrun 0, max byte gap 1771 us, gaps>2ms 0, gaps>=4ms 0
PC None len  25 x 5: bytes ok 0/5, parity err 54, framing err 59, overrun 0, max byte gap 1667 us, gaps>2ms 0, gaps>=4ms 0
PC None len  64 x 5: bytes ok 0/5, parity err 128, framing err 154, overrun 0, max byte gap 1772 us, gaps>2ms 0, gaps>=4ms 0
PC None len  65 x 3: bytes ok 0/3, parity err 89, framing err 104, overrun 0, max byte gap 2085 us, gaps>2ms 1, gaps>=4ms 0
PC None len 128 x 3: bytes ok 0/3, parity err 168, framing err 193, overrun 0, max byte gap 1874 us, gaps>2ms 0, gaps>=4ms 0
PC None len 256 x 2: bytes ok 0/2, parity err 202, framing err 259, overrun 0, max byte gap 1980 us, gaps>2ms 0, gaps>=4ms 0
PC Odd  len   8 x10: bytes ok 10/10, parity err 80, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Odd  len  25 x 5: bytes ok 5/5, parity err 125, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Odd  len  64 x 5: bytes ok 5/5, parity err 320, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Odd  len  65 x 3: bytes ok 3/3, parity err 195, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Odd  len 128 x 3: bytes ok 3/3, parity err 384, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
PC Odd  len 256 x 2: bytes ok 2/2, parity err 512, framing err 0, overrun 0, max byte gap 1149 us, gaps>2ms 0, gaps>=4ms 0
```

**Result**
- **The DAP-Link follows the PC's line coding.** PC Even: 0 parity / framing errors in 1600+ bytes. PC Odd: every byte flags a parity error (the parity bit is inverted, as expected). PC None: parity and framing errors. So parity set in the PC application (QModMaster: 9600 / Even / 8 / 1) reaches UART0.
- **No gaps:** the largest byte-to-byte gap with the matching format is 1149 µs (the character time of 11 bits at 9600 baud is 1146 µs), for frames up to 256 bytes written in one call, also across the 64-byte USB packet boundaries (len 65, 128, 256). No gap of 2 ms or more, none of 4 ms. (The few 2 ms gaps in the mismatched-format pass come from mis-framing, not from the bridge.)
- **Bus -> PC at 9600 8E1:** 512 of 512 bytes received, none wrong.
- Not covered: a PC that writes byte by byte with its own pauses (QModMaster writes whole frames), very long runs, other PC USB stacks. The byte *values* of the PC -> UART0 direction are not compared (only count, flags and timing); the 512-byte pattern in the other direction is compared.

**Decision (D4 as approved by the owner):** ADAPTER uses UART0 at the bus config (default 9600 8E1) and the PC opens COM17 with the same settings. The fallback (UART0 at 115200 8N1 with the firmware handling the bus side) is **not** needed.
