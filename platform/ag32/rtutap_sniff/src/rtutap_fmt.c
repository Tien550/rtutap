// Event stream -> text lines (see rtutap_fmt.h). No libc string/printf use: small, deterministic, identical on the PC and on the RISC-V target.
#include "rtutap_fmt.h"

#define TS40       (1ull << 40)
#define TS_HALF    (1ull << 39)

typedef struct { char *p; char *end; } out_t;

static void put_c(out_t *o, char c) { if (o->p < o->end) *o->p++ = c; }
static void put_s(out_t *o, const char *s) { while (*s) put_c(o, *s++); }
static void put_u(out_t *o, uint64_t v, unsigned min_digits) {
  char t[24]; unsigned n = 0;
  do { t[n++] = (char)('0' + (unsigned)(v % 10u)); v /= 10u; } while (v);
  while (n < min_digits) t[n++] = '0';
  while (n) put_c(o, t[--n]);
}
static void put_hex2(out_t *o, unsigned v) {
  static const char h[] = "0123456789ABCDEF";
  put_c(o, h[(v >> 4) & 15u]); put_c(o, h[v & 15u]);
}
static void put_seconds(out_t *o, uint64_t us) { put_u(o, us / 1000000u, 1); put_c(o, '.'); put_u(o, us % 1000000u, 6); }
static void put_ms(out_t *o, uint64_t us) { put_u(o, us / 1000u, 1); put_c(o, '.'); put_u(o, us % 1000u, 3); }

void rt_fmt_init(rt_fmt_t *f, rt_emit_fn emit, void *ctx) {
  char *z = (char *)f;
  for (size_t i = 0; i < sizeof *f; i++) z[i] = 0;
  f->emit = emit;
  f->ctx = ctx;
}

void rt_fmt_reset_stream(rt_fmt_t *f) {
  f->epoch = 0; f->post_roll = 0; f->in_frame = 0; f->n = 0; f->have_eof = 0; f->last_eof_us = 0; f->sof_us = 0; f->pair_valid = 0;
}

uint64_t rt_fmt_abs_us(const rt_fmt_t *f, uint64_t ts40) {
  uint64_t ep = f->epoch;
  if (f->post_roll && ts40 >= TS_HALF && ep) ep--;   // stamped before the wrap, delivered after the TS_ROLLOVER (docs/event_format.md)
  return ep * TS40 + ts40;
}

size_t rt_fmt_seconds(char *buf, uint64_t us) {
  out_t o = { buf, buf + 23 };
  put_seconds(&o, us);
  *o.p = 0;
  return (size_t)(o.p - buf);
}

static void finish(rt_fmt_t *f, char *line, out_t *o) {
  *o->p = 0;
  if (f->emit) f->emit(line, f->ctx);
}

void rt_fmt_note(rt_fmt_t *f, uint64_t ts40, const char *text) {
  char line[160]; out_t o = { line, line + sizeof line - 1 };
  put_c(&o, '['); put_seconds(&o, rt_fmt_abs_us(f, ts40)); put_s(&o, "] "); put_s(&o, text);
  finish(f, line, &o);
}

static void put_names(out_t *o, unsigned flags, const char *const *names, unsigned n, const char *none) {
  int first = 1;
  for (unsigned i = 0; i < n; i++)
    if (flags & (1u << i)) { if (!first) put_c(o, ','); put_s(o, names[i]); first = 0; }
  if (first) put_s(o, none);
}

static uint32_t hash_bytes(const uint8_t *d, unsigned n) {
  uint32_t h = 2166136261u;
  for (unsigned i = 0; i < n; i++) { h ^= d[i]; h *= 16777619u; }
  return h;
}

// request / response pairing (see rtutap_fmt.h): returns 1 and the response time when this CRC-OK frame answers the stored one
static int pair_frame(rt_fmt_t *f, unsigned len, int crc_ok, uint64_t eof_us, uint32_t *rsp_us) {
  unsigned kept = f->n < RT_FMT_MAX_BYTES ? f->n : RT_FMT_MAX_BYTES;
  int is_rsp = 0;
  if (!crc_ok || len < 4 || f->n != len || kept < 2) { f->pair_valid = 0; return 0; }
  uint8_t addr = f->data[0], fc = f->data[1];
  uint32_t h = hash_bytes(f->data, kept);
  if (f->pair_valid && addr == f->pair_addr && addr != 0 && (fc == f->pair_fc || fc == (uint8_t)(f->pair_fc | 0x80u)) && f->sof_us >= f->pair_eof_us) {
    uint64_t gap = f->sof_us - f->pair_eof_us;
    int same = (len == f->pair_len && h == f->pair_hash);
    if (gap <= (same ? 200000u : 1000000u)) { is_rsp = 1; *rsp_us = (uint32_t)gap; }
  }
  if (is_rsp) f->pair_valid = 0;                           // a response is not the request of the next one
  else { f->pair_valid = 1; f->pair_addr = addr; f->pair_fc = fc; f->pair_len = len; f->pair_hash = h; f->pair_eof_us = eof_us; }
  return is_rsp;
}

static void emit_frame(rt_fmt_t *f, unsigned eof_flags, unsigned eof_count, uint64_t eof_us) {
  static const char *const err_names[] = { "", "par", "frm", "gap", "short", "long", "ovf" };
  char line[RT_FMT_LINE_MAX]; out_t o = { line, line + sizeof line - 1 };
  unsigned kept = f->n < RT_FMT_MAX_BYTES ? f->n : RT_FMT_MAX_BYTES;
  uint32_t rsp_us = 0;
  int has_rsp = pair_frame(f, eof_count, (eof_flags & 1u) != 0, eof_us, &rsp_us);
  put_c(&o, '['); put_seconds(&o, f->sof_us); put_s(&o, "] len="); put_u(&o, eof_count, 1);
  if (eof_count != f->n) { put_s(&o, " got="); put_u(&o, f->n, 1); }
  put_s(&o, (eof_flags & 1u) ? " CRC=OK" : " CRC=BAD");
  if (f->own_all) put_s(&o, " TX"); else if (f->own_any) put_s(&o, " TX?");
  if (eof_flags & 0x7Eu) { put_s(&o, " ERR="); put_names(&o, eof_flags & 0x7Eu, err_names, 7, ""); }
  if (has_rsp) { put_s(&o, " rsp=+"); put_ms(&o, rsp_us); put_s(&o, "ms"); }
  put_s(&o, "  ");
  for (unsigned i = 0; i < kept; i++) { if (i) put_c(&o, ' '); put_hex2(&o, f->data[i]); }
  if (f->n > kept) put_s(&o, " ...");
  finish(f, line, &o);
  if (eof_flags & 8u) {
    char w[96]; out_t wo = { w, w + sizeof w - 1 };
    put_c(&wo, '['); put_seconds(&wo, f->sof_us); put_s(&wo, "] WARN gap violation (silence between t1.5 and t3.5 inside a frame)");
    finish(f, w, &wo);
  }
  if (f->on_frame) {
    rt_frame_info_t fi = { f->data, eof_count, eof_flags, (eof_flags & 1u) != 0, f->own_all, f->own_any, f->sof_us, eof_us, has_rsp, rsp_us };
    f->on_frame(&fi, f->frame_ctx);
  }
}

void rt_fmt_event(rt_fmt_t *f, uint32_t lo, uint32_t hi) {
  unsigned type = hi >> 28, flags = (hi >> 20) & 0xFFu, aux = (hi >> 8) & 0xFFFu;
  uint64_t ts40 = ((uint64_t)(hi & 0xFFu) << 32) | lo;
  uint64_t abs_us;
  f->events++;
  if (type == 5) {                                    // TS_ROLLOVER: aux = epoch counter (low 12 bits)
    f->epoch++;
    f->post_roll = 1;
    return;
  }
  abs_us = rt_fmt_abs_us(f, ts40);
  if (type >= 1 && type <= 3 && ts40 < TS_HALF) f->post_roll = 0;
  switch (type) {
    case 1:                                           // SOF
      if (f->in_frame) f->stream_errors++;
      f->in_frame = 1; f->n = 0; f->own_all = 1; f->own_any = 0; f->sof_us = abs_us;
      break;
    case 2:                                           // BYTE
      if (!f->in_frame) { f->orphan_bytes++; break; }
      if (f->n < RT_FMT_MAX_BYTES) f->data[f->n] = (uint8_t)aux;
      if (f->n < 0xFFFFu) f->n++;
      if (flags & 0x10u) f->own_any = 1; else f->own_all = 0;
      break;
    case 3:                                           // EOF
      if (!f->in_frame) { f->stream_errors++; break; }
      f->in_frame = 0;
      if (!(flags & 0x40u) && aux != f->n && aux != 4095u) f->stream_errors++;
      f->frames++;
      if (!(flags & 1u)) f->bad_crc++;
      if (f->own_any) f->tx_frames++;
      emit_frame(f, flags, aux, abs_us);
      f->last_eof_us = abs_us; f->have_eof = 1;
      break;
    case 4: {                                         // OVERFLOW
      char line[96]; out_t o = { line, line + sizeof line - 1 };
      f->overflow_events++; f->lost_events += aux;
      put_c(&o, '['); put_seconds(&o, abs_us); put_s(&o, "] WARN OVERFLOW lost="); put_u(&o, aux, 1);
      put_s(&o, (flags & 1u) ? " sat=1" : " sat=0");
      finish(f, line, &o);
      break;
    }
    case 6: {                                         // TX_DONE
      static const char *const tx_names[] = { "collision", "echo_missing", "aborted", "backed_off" };
      char line[128]; out_t o = { line, line + sizeof line - 1 };
      f->tx_done++; f->last_tx_done_flags = flags & 0xFu; f->last_tx_done_bytes = aux;
      put_c(&o, '['); put_seconds(&o, abs_us); put_s(&o, "] TX_DONE bytes="); put_u(&o, aux, 1); put_s(&o, " flags=");
      put_names(&o, flags & 0xFu, tx_names, 4, "none");
      finish(f, line, &o);
      break;
    }
    default:                                          // 0 invalid -> counted as a stream error; 7..15 reserved -> skipped (docs/event_format.md)
      if (type == 0) f->stream_errors++;
      break;
  }
}
