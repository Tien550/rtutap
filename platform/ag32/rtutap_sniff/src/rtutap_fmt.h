// Event stream -> one text line per frame (Phase 7a). Pure C, no SDK includes: the same code is built for the PC and tested against the simulation event dumps
// (platform/ag32/rtutap_sniff/test/). Event word format: docs/event_format.md.
//
//   frame:     [12.345678] len=8 CRC=OK TX gap=+20.123ms  01 03 00 00 00 01 84 0A
//              [12.346912] len=5 CRC=BAD ERR=par,gap gap=+1.250ms  01 03 02 00 05
//   TX_DONE:   [12.345700] TX_DONE bytes=8 flags=none           (flags: collision,echo_missing,aborted,backed_off)
//   OVERFLOW:  [12.350000] OVERFLOW lost=17 sat=0
//   time = start of the first character (SOF stamp, seconds with microseconds); TX = our own transmitted frame (own_tx on every character);
//   gap = idle time since the previous frame's end (EOF stamp) in ms, "-" for the first frame; ERR lists parity, framing, gap-violation, too-short,
//   too-long and overflow-in-frame flags of the EOF.
#ifndef RTUTAP_FMT_H
#define RTUTAP_FMT_H

#include <stddef.h>
#include <stdint.h>

#define RT_FMT_MAX_BYTES 256u        // longer frames are counted but only their first bytes are kept
#define RT_FMT_LINE_MAX  1100u

typedef void (*rt_emit_fn)(const char *line, void *ctx);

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
