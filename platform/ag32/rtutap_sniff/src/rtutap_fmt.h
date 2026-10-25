// Event stream -> one text line per frame (Phase 7a). Pure C, no SDK includes: the same code is built for the PC and tested against the simulation event dumps
// (platform/ag32/rtutap_sniff/test/). Event word format: docs/event_format.md.
//
//   frame:     [12.345678] len=8 CRC=OK  01 03 00 00 00 01 84 0A
//              [12.366000] len=7 CRC=OK rsp=+20.318ms  01 03 02 12 34 B5 33          (response to the previous frame: same address, same function or function|0x80)
//              [12.346912] len=5 CRC=BAD ERR=par,gap  01 03 02 00 05
//   WARN:      [12.346913] WARN gap violation (silence between t1.5 and t3.5 inside a frame)
//   TX_DONE:   [12.345700] TX_DONE bytes=8 flags=none           (flags: collision,echo_missing,aborted,backed_off)
//   OVERFLOW:  [12.350000] WARN OVERFLOW lost=17 sat=0
//   time = start of the first character (SOF stamp, seconds with microseconds); TX = our own transmitted frame (own_tx on every character);
//   rsp = response time = SOF of the response - EOF of the request (hardware timestamps), only on a CRC-OK frame that follows a CRC-OK frame with the same address and the same function
//   (or the function with bit 7 set = exception) within 1 s (200 ms when the bytes are identical, e.g. the echo answer of function 6/16); a frame is the response of at most one request. A heuristic:
//   a master that retries a request cannot be told apart from a response beyond those rules. ERR lists parity, framing, gap-violation, too-short, too-long and overflow-in-frame flags of the EOF.
#ifndef RTUTAP_FMT_H
#define RTUTAP_FMT_H

#include <stddef.h>
#include <stdint.h>

#define RT_FMT_MAX_BYTES 256u        // longer frames are counted but only their first bytes are kept
#define RT_FMT_LINE_MAX  1100u

typedef void (*rt_emit_fn)(const char *line, void *ctx);

// one finished frame (at its EOF), for the firmware logic that wants to judge frames without parsing text (self-test)
typedef struct {
  const uint8_t *data;               // the first min(len, RT_FMT_MAX_BYTES) bytes
  unsigned len;                      // EOF count
  unsigned eof_flags;                // docs/event_format.md: bit0 crc_ok, 1 parity, 2 framing, 3 gap violation, 4 too short, 5 too long, 6 overflow in frame
  int crc_ok, own_all, own_any;
  uint64_t sof_us, eof_us;
  int has_rsp;
  uint32_t rsp_us;                   // valid when has_rsp
} rt_frame_info_t;
typedef void (*rt_frame_fn)(const rt_frame_info_t *fi, void *ctx);

typedef struct {
  rt_emit_fn emit;
  void *ctx;
  uint64_t epoch;                    // TS_ROLLOVER events seen (each = 2^40 us)
  int in_frame;
  int post_roll;                     // a TS_ROLLOVER was seen and no event with a low timestamp since
  uint16_t n;                        // bytes of the open frame (all), kept bytes = min(n, RT_FMT_MAX_BYTES)
  uint8_t data[RT_FMT_MAX_BYTES];
  uint8_t own_all, own_any;
  uint64_t sof_us, last_eof_us;
  int have_eof;
  rt_frame_fn on_frame;              // optional, called after the frame line was emitted
  void *frame_ctx;
  // request / response pairing
  int pair_valid;
  uint8_t pair_addr, pair_fc;
  unsigned pair_len;
  uint32_t pair_hash;
  uint64_t pair_eof_us;
  // statistics
  uint32_t events, frames, bad_crc, tx_frames, tx_done, overflow_events, lost_events, stream_errors, orphan_bytes;
  uint32_t last_tx_done_flags, last_tx_done_bytes;
} rt_fmt_t;

void rt_fmt_init(rt_fmt_t *f, rt_emit_fn emit, void *ctx);
// forget the stream state (epoch, open frame, last EOF) but keep the counters: call when the core is restarted (run 0 -> 1 resets its timestamp)
void rt_fmt_reset_stream(rt_fmt_t *f);
// one 64-bit event word (lo = bits 31:0, hi = bits 63:32)
void rt_fmt_event(rt_fmt_t *f, uint32_t lo, uint32_t hi);
// absolute microseconds of a 40-bit counter value read just now (applies the rollover epoch)
uint64_t rt_fmt_abs_us(const rt_fmt_t *f, uint64_t ts40);
// "12.345678" into buf (needs 24 bytes), returns the length
size_t rt_fmt_seconds(char *buf, uint64_t us);
// "[12.345678] " + text emitted as one line
void rt_fmt_note(rt_fmt_t *f, uint64_t ts40, const char *text);

#endif
