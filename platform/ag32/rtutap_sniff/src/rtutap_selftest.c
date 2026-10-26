// LOOPBACK self-test judge (see rtutap_selftest.h).
#include "rtutap_selftest.h"

const uint8_t RT_ST_REQ[6]  = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01 };
const uint8_t RT_ST_RESP[5] = { 0x01, 0x03, 0x02, 0x12, 0x34 };
const uint8_t RT_ST_BAD[7]  = { 0x01, 0x03, 0x02, 0x12, 0x34, 0xDE, 0xAD };

static const uint8_t FULL_REQ[8]  = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A };
static const uint8_t FULL_RESP[7] = { 0x01, 0x03, 0x02, 0x12, 0x34, 0xB5, 0x33 };

#define RSP_MIN_US 19500u            // response time = firmware delay (20 ms) + latency of draining the events: 20.31 ms measured; the window is generous
#define RSP_MAX_US 21500u

void rt_st_begin(rt_selftest_t *st, unsigned cycles) {
  char *z = (char *)st;
  for (unsigned i = 0; i < sizeof *st; i++) z[i] = 0;
  st->cycles = cycles;
  st->rsp_min_us = 0xFFFFFFFFu;
}

static int same(const uint8_t *a, const uint8_t *b, unsigned n) {
  for (unsigned i = 0; i < n; i++) if (a[i] != b[i]) return 0;
  return 1;
}

void rt_st_frame(rt_selftest_t *st, const rt_frame_info_t *fi) {
  int is_req = fi->len == 8u && same(fi->data, FULL_REQ, 8);
  int is_resp = fi->len == 7u && same(fi->data, FULL_RESP, 7);
  int is_bad = fi->len == 7u && same(fi->data, RT_ST_BAD, 7);
  if (!is_req && !is_resp && !is_bad) { st->other++; return; }
  // our own frames: own_tx on every character; no error flags (bit 1..6 of the EOF flags clear); CRC flag as expected
  if (!fi->own_all || (fi->eof_flags & 0x7Eu) || fi->crc_ok != (is_bad ? 0 : 1)) { st->flag_errors++; }
  if (is_req) st->req_ok++;
  if (is_resp) {
    st->resp_ok++;
    if (!fi->has_rsp) st->rsp_out_of_range++;
    else {
      st->rsp_n++;
      if (fi->rsp_us < st->rsp_min_us) st->rsp_min_us = fi->rsp_us;
      if (fi->rsp_us > st->rsp_max_us) st->rsp_max_us = fi->rsp_us;
      if (fi->rsp_us < RSP_MIN_US || fi->rsp_us > RSP_MAX_US) st->rsp_out_of_range++;
    }
  }
  if (is_bad) st->bad_ok++;
}

void rt_st_tx_done(rt_selftest_t *st, unsigned bytes, unsigned flags) {
  st->tx_done++;
  if (flags != 0u || (bytes != 8u && bytes != 7u)) st->tx_done_bad++;
}

typedef struct { char *p; char *end; } w_t;
static void wc(w_t *w, char c) { if (w->p < w->end) *w->p++ = c; }
static void ws(w_t *w, const char *s) { while (*s) wc(w, *s++); }
static void wu(w_t *w, uint32_t v) {
  char t[12]; unsigned n = 0;
  do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v);
  while (n) wc(w, t[--n]);
}
static void wms(w_t *w, uint32_t us) { wu(w, us / 1000u); wc(w, '.'); wu(w, (us % 1000u) / 100u); wu(w, (us % 100u) / 10u); wu(w, us % 10u); }

int rt_st_result(const rt_selftest_t *st, char *line, size_t size) {
  unsigned bad_exp = st->cycles / RT_ST_BAD_EVERY;
  int ok = 1;
  w_t w = { line, line + size - 1 };
  const char *why[8]; unsigned nw = 0;
  if (st->req_ok != st->cycles) { why[nw++] = "requests"; ok = 0; }
  if (st->resp_ok != st->cycles) { why[nw++] = "responses"; ok = 0; }
  if (st->bad_ok != bad_exp) { why[nw++] = "bad-CRC frames"; ok = 0; }
  if (st->other) { why[nw++] = "unexpected frames"; ok = 0; }
  if (st->flag_errors) { why[nw++] = "CRC/own_tx/error flags"; ok = 0; }
  if (st->rsp_n != st->cycles || st->rsp_out_of_range) { why[nw++] = "response time"; ok = 0; }
  if (st->tx_done != st->cycles * 2u + bad_exp || st->tx_done_bad) { why[nw++] = "TX_DONE"; ok = 0; }
  if (st->extra_errors) { why[nw++] = "stream/overflow errors"; ok = 0; }
  ws(&w, ok ? "SELFTEST PASS cycles=" : "SELFTEST FAIL cycles=");
  wu(&w, st->cycles);
  ws(&w, " req="); wu(&w, st->req_ok);
  ws(&w, " resp="); wu(&w, st->resp_ok);
  ws(&w, " bad="); wu(&w, st->bad_ok);
  ws(&w, " other="); wu(&w, st->other);
  ws(&w, " tx_done="); wu(&w, st->tx_done);
  if (st->rsp_n) { ws(&w, " rsp_ms="); wms(&w, st->rsp_min_us); ws(&w, ".."); wms(&w, st->rsp_max_us); }
  if (!ok) {
    ws(&w, " WRONG:");
    for (unsigned i = 0; i < nw; i++) { wc(&w, ' '); ws(&w, why[i]); if (i + 1 < nw) wc(&w, ','); }
  }
  *w.p = 0;
  return ok;
}

int rt_vd_from_result(int st_result) { return st_result ? RT_VD_PASS : RT_VD_FAIL; }

int rt_vd_pattern(int verdict, uint32_t elapsed_us, uint8_t *lit) {
  uint32_t blinks = verdict == RT_VD_PASS ? RT_VD_PASS_BLINKS : verdict == RT_VD_FAIL ? RT_VD_FAIL_BLINKS : 0u;
  uint32_t phase = elapsed_us / RT_VD_HALF_US;
  if (phase >= 2u * blinks) return 0;
  *lit = (phase % 2u == 0u) ? 0xFu : 0x0u;
  return 1;
}
