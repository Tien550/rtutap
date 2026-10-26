# RTUtap Host Link Protocol (v1)

This document specifies the binary packet protocol between the RTUtap device (AG32 firmware) and the PC host tool (`rtutap`), based on **SPEC.md §4** and finalized for Phase 6.

> [!NOTE]
> Changes and refinements relative to SPEC.md §4 are explicitly marked as **[PROPOSAL]** for the firmware implementation.

---

## 1. Framing: COBS (Consistent Overhead Byte Stuffing)

All packets on the physical link (USB CDC bulk endpoint or UART serial stream) are framed using standard **COBS** encoding delimited by single byte `0x00`.

- **Delimiter:** `0x00` (ASCII NUL).
- **Guaranteed property:** The byte `0x00` never appears within any COBS-encoded packet payload.
- **Overhead:** Maximum 1 byte per 254 bytes of unencoded payload (plus 1 leading code byte).
- **Synchronization:** If synchronization is lost (e.g. cable disconnect or buffer overflow), the receiver simply discards bytes until the next `0x00` delimiter byte, at which point normal packet framing resumes.

```text
+-----------------------+------+-----------------------+------+
| COBS-encoded Packet 1 | 0x00 | COBS-encoded Packet 2 | 0x00 |
+-----------------------+------+-----------------------+------+
```

---

## 2. Unencoded Packet Structure

Inside each COBS frame, unencoded packets have a uniform header:

```text
 0                      1                      2 ... (N+1)
+----------------------+----------------------+----------------------+
|     type (1 byte)    |     seq (1 byte)     |  payload (0..N bytes)|
+----------------------+----------------------+----------------------+
```

| Field | Size | Description |
|---|---|---|
| `type` | 1 byte (`uint8`) | Packet type code (table below). Bit 7 = 0 for Device $\to$ Host; Bit 7 = 1 for Host $\to$ Device. |
| `seq` | 1 byte (`uint8`) | Sequence number `0..255` (increments by 1 per packet; wraps `255 -> 0`). Used to detect dropped packets. |
| `payload` | Variable | Type-specific data (little-endian for numeric words). |

---

## 3. Packet Types

### A. Device $\to$ Host (Type `0x01` – `0x7F`)

| Type | Name | Payload | Description |
|---|---|---|---|
| `0x01` | `EVENTS` | $k \times 8$ bytes | Array of 64-bit LE hardware event words per `docs/event_format.md`. |
| `0x02` | `STATUS` | 24 bytes | Periodic or on-demand device status snapshot (registers, counters). |
| `0x03` | `ACK` | 2 bytes | Acknowledgment of host commands: `[ack_cmd_type: u8][status: u8]`. |
| `0x04` | `FRAME_RECORD` | Variable **[PROPOSAL]** | Optional compact per-frame record (optimisation for high baud rates). |

### B. Host $\to$ Device (Type `0x80` – `0xFF`)

| Type | Name | Payload | Description |
|---|---|---|---|
| `0x81` | `CONFIG` | 12 bytes | Bus configuration: `[baud: u32_le][parity: u8][stopbits: u8][t15_us: u16_le][t35_us: u16_le][echo_off: u8][reserved: u8]`. |
| `0x82` | `SET_MODE` | 1 byte | Request operating mode: `0 = SNIFF`, `1 = ADAPTER`, `2 = LOOPBACK` (only effective if switch is 00). |
| `0x83` | `SEND_FRAME` | Variable | Send frame on bus: `[flags: u8][data: 1..256 bytes]`. Flags: bit 0 = `append_crc`. |
| `0x84` | `GET_STATUS` | 0 bytes | Request an immediate `STATUS` packet from device. |
| `0x85` | `ABORT_SEND` | 0 bytes | Abort any in-progress transmission immediately. |

---

## 4. Packet Payload Definitions

### 4.1 `EVENTS` (`0x01`, Device $\to$ Host)
Payload consists of $k$ 64-bit event words ($k \ge 1$), packed little-endian.
Maximum packet size on USB FS CDC: 64 bytes (7 words = 56 bytes payload) or up to 256 bytes for multi-packet buffers.

Each 8-byte word matches `docs/event_format.md`:
```text
 63    60 59        52 51          40 39                                  0
+--------+------------+--------------+-------------------------------------+
|  type  |   flags    |     aux      |            timestamp (µs)           |
| 4 bit  |   8 bit    |    12 bit    |               40 bit                |
+--------+------------+--------------+-------------------------------------+
```

### 4.2 `STATUS` (`0x02`, Device $\to$ Host)
```text
Offset  Size  Type       Field
 0       4    uint32_le  STATUS register (docs/registers.md offset 0x1C)
 4       2    uint16_le  DROP_COUNT (saturating total dropped events)
 6       2    uint16_le  firmware dropped lines / console drops
 8       4    uint32_le  frames_seen (total EOF events seen)
12       4    uint32_le  bad_crc_frames (total CRC-failed frames)
16       4    uint32_le  tx_done_count (total transmitted frames)
20       4    uint32_le  system uptime (seconds or ms)
```

### 4.3 `ACK` (`0x03`, Device $\to$ Host)
```text
Offset  Size  Type       Field
 0       1    uint8      Command type being acknowledged (e.g. 0x81, 0x82, 0x83)
 1       1    uint8      Result status: 0 = OK, 1 = Invalid Param, 2 = Rejected/Busy, 3 = Hardware Mode Override
```

### 4.4 `FRAME_RECORD` (`0x04`, Device $\to$ Host) **[PROPOSAL]**
*(Proposed in SPEC §6 for high baud rates / UART link bandwidth conservation)*

At 115200 baud, transmitting an 8-byte event per character generates 92 kB/s. If the device $\to$ host link is a 115200-baud UART, that event stream overflows. A compact per-frame record encodes the entire frame in a single packet:

```text
Offset  Size     Type       Field
 0       5       uint40_le  sof_us (SOF timestamp)
 5       5       uint40_le  eof_us (EOF timestamp)
10       1       uint8      eof_flags (crc_ok, par_err, frm_err, gap_violation, overflow)
11       1       uint8      length N (1..256 bytes)
12       N       bytes      frame payload + CRC bytes
```
*Total size: $12 + N$ bytes per frame (e.g. 20 bytes for an 8-byte frame, compared to 80 bytes for individual events).*

---

## 5. Sequence Numbering & Loss Detection

1. Device increments `seq` on every packet sent (`EVENTS`, `STATUS`, `ACK`).
2. Host tracks `expected_seq = (last_seq + 1) & 0xFF`.
3. If `seq != expected_seq`:
   - Number of lost packets is $(seq - expected_seq) \pmod{256}$.
   - Host records warning: `packet loss detected (lost N packets)`.
   - Host uses the 12-bit epoch counter in `TS_ROLLOVER` and `OVERFLOW` events to resynchronize stream timestamps.

