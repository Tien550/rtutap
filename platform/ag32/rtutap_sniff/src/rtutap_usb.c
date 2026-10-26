// Pure-C logic of the USB link (see rtutap_usb.h).
#include "rtutap_usb.h"

// ---- ADAPTER frame boundaries ------------------------------------------------------------------------------------------------------------------------
void rt_uf_init(rt_uf_t *f, uint32_t idle_us) {
  char *z = (char *)f;
  for (unsigned i = 0; i < sizeof *f; i++) z[i] = 0;
  f->idle_us = idle_us;
}

void rt_uf_reset(rt_uf_t *f) {
  f->discarded_frames += f->ready + (f->cur_n ? 1u : 0u);
  for (unsigned i = 0; i < f->ready; i++) f->discarded_bytes += f->len[(f->rd + i) % RT_UF_SLOTS];
  f->discarded_bytes += f->cur_n;
  f->rd = 0;
  f->ready = 0;
  f->cur_n = 0;
  f->stalled = 0;
}

unsigned rt_uf_room(const rt_uf_t *f) {
  return f->ready >= RT_UF_SLOTS ? 0u : RT_UF_FRAME_MAX - f->cur_n;
}

static void uf_close(rt_uf_t *f, int full) {
  f->len[(f->rd + f->ready) % RT_UF_SLOTS] = (uint16_t)f->cur_n;
  f->ready++;
  f->cur_n = 0;
  f->frames++;
  if (full) f->closed_full++; else f->closed_idle++;
}

unsigned rt_uf_put(rt_uf_t *f, const uint8_t *d, unsigned n, uint32_t now_us) {
  unsigned taken = 0;
  while (taken < n) {
    unsigned room = rt_uf_room(f);
    if (!room) break;
    unsigned k = n - taken < room ? n - taken : room;
    uint8_t *dst = f->buf[(f->rd + f->ready) % RT_UF_SLOTS] + f->cur_n;
    for (unsigned i = 0; i < k; i++) dst[i] = d[taken + i];
    f->cur_n += k;
    f->bytes += k;
    taken += k;
    f->last_us = now_us;
    if (f->cur_n >= RT_UF_FRAME_MAX) uf_close(f, 1);
  }
  return taken;
}

void rt_uf_backlog(rt_uf_t *f, unsigned waiting) {
  int s = waiting && !rt_uf_room(f);
  if (s && !f->stalled) f->stalls++;
  f->stalled = s;
}

void rt_uf_poll(rt_uf_t *f, uint32_t now_us) {
  // `now_us` may be older than the stamp of the last bytes (the caller reads the clock before it reads the USB FIFO): zero elapsed time, not 2^32 - x
  // (the same trap as rt_ad_poll, docs/phase7b_plan.md).
  int32_t elapsed = (int32_t)(now_us - f->last_us);
  if (f->cur_n && elapsed >= 0 && (uint32_t)elapsed >= f->idle_us) uf_close(f, 0);
}

const uint8_t *rt_uf_peek(const rt_uf_t *f, unsigned *n) {
  if (!f->ready) return 0;
  *n = f->len[f->rd];
  return f->buf[f->rd];
}

void rt_uf_release(rt_uf_t *f) {
  if (!f->ready) return;
  f->rd = (f->rd + 1u) % RT_UF_SLOTS;
  f->ready--;
}

// ---- bus configuration -----------------------------------------------------------------------------------------------------------------------------
int rt_buscfg_equal(const rt_buscfg_t *a, const rt_buscfg_t *b) {
  return a->baud == b->baud && a->parity == b->parity && a->stop == b->stop;
}

unsigned rt_buscfg_line_cfg(const rt_buscfg_t *c) {
  return (unsigned)(c->parity & 3u) | (c->stop == 2u ? 4u : 0u);
}

unsigned rt_buscfg_char_bits(const rt_buscfg_t *c) {
  return 1u + 8u + (c->parity ? 1u : 0u) + c->stop;
}

uint32_t rt_baud_inc(uint32_t baud, uint32_t clk_hz) {
  return (uint32_t)((((uint64_t)16u * baud << 32) + clk_hz / 2u) / clk_hz);
}

int rt_lc_to_bus(uint32_t bit_rate, uint8_t stop_bits, uint8_t parity, uint8_t data_bits, rt_buscfg_t *out) {
  uint8_t par, stop;
  if (data_bits != 8u) return 0;
  if (bit_rate < RT_BAUD_MIN || bit_rate > RT_BAUD_MAX) return 0;
  switch (stop_bits) { case 0: stop = 1u; break; case 2: stop = 2u; break; default: return 0; }   // 1 = 1.5 stop bits is not supported
  switch (parity) { case 0: par = 0u; break; case 1: par = 2u; break; case 2: par = 1u; break; default: return 0; }   // CDC: 1 odd, 2 even; 3 mark / 4 space not supported
  out->baud = bit_rate;
  out->parity = par;
  out->stop = stop;
  return 1;
}

// ---- @CFG ---------------------------------------------------------------------------------------------------------------------------------------------
static int is_blank(char c) { return c == ' ' || c == '\t'; }
static char up(char c) { return (c >= 'a' && c <= 'z') ? (char)(c - 'a' + 'A') : c; }

static int has_cfg_prefix(const char *s) {
  return s[0] == '@' && up(s[1]) == 'C' && up(s[2]) == 'F' && up(s[3]) == 'G' && (s[4] == 0 || is_blank(s[4]));
}

int rt_cfg_parse(const char *s, rt_buscfg_t *out) {
  rt_buscfg_t c;
  uint64_t baud = 0;
  unsigned digits = 0;
  if (!has_cfg_prefix(s)) return RT_CFG_ERR_SYNTAX;
  s += 4;
  while (is_blank(*s)) s++;
  while (*s >= '0' && *s <= '9') { if (baud < 1000000000u) baud = baud * 10u + (uint64_t)(*s - '0'); digits++; s++; }
  if (!digits || (*s && !is_blank(*s))) return RT_CFG_ERR_SYNTAX;
  if (baud < RT_BAUD_MIN || baud > RT_BAUD_MAX) return RT_CFG_ERR_BAUD;
  c.baud = (uint32_t)baud;
  while (is_blank(*s)) s++;
  if (!*s) return RT_CFG_ERR_SYNTAX;
  switch (up(*s)) { case 'N': c.parity = 0; break; case 'E': c.parity = 1; break; case 'O': c.parity = 2; break; default: return RT_CFG_ERR_PARITY; }
  s++;
  if (*s && !is_blank(*s)) return RT_CFG_ERR_PARITY;                    // "EVEN", "E1"
  while (is_blank(*s)) s++;
  if (!*s) return RT_CFG_ERR_SYNTAX;
  if (*s == '1') c.stop = 1; else if (*s == '2') c.stop = 2; else return RT_CFG_ERR_STOP;
  s++;
  if (*s && !is_blank(*s)) return RT_CFG_ERR_STOP;                      // "12", "1.5"
  while (is_blank(*s)) s++;
  if (*s) return RT_CFG_ERR_SYNTAX;
  *out = c;
  return RT_CFG_OK;
}

const char *rt_cfg_err_text(int err) {
  switch (err) {
    case RT_CFG_OK: return "ok";
    case RT_CFG_ERR_BAUD: return "baud must be 1200..115200";
    case RT_CFG_ERR_PARITY: return "parity must be N, E or O";
    case RT_CFG_ERR_STOP: return "stop bits must be 1 or 2";
    default: return "syntax: @CFG <baud> <N|E|O> <1|2>";
  }
}

// ---- command / key parser ------------------------------------------------------------------------------------------------------------------------------
void rt_cmd_init(rt_cmd_t *c) {
  char *z = (char *)c;
  for (unsigned i = 0; i < sizeof *c; i++) z[i] = 0;
}

int rt_cmd_feed(rt_cmd_t *c, uint8_t b, rt_cmd_result_t *r) {
  if (!c->collecting) {
    if (b == '\r' || b == '\n') return RT_CMD_NONE;
    if (b == '@') { c->collecting = 1; c->n = 0; c->overlong = 0; c->line[c->n++] = '@'; return RT_CMD_NONE; }
    r->key = b;
    return RT_CMD_KEY;
  }
  if (b == '\r' || b == '\n') {
    int bad = c->overlong;
    c->collecting = 0;
    c->line[c->n] = 0;
    c->n = 0;
    if (bad) { c->overlong_lines++; r->err = RT_CFG_ERR_SYNTAX; return RT_CMD_CFG_ERR; }
    if (!has_cfg_prefix(c->line)) { c->unknown++; return RT_CMD_UNKNOWN; }
    r->err = rt_cfg_parse(c->line, &r->cfg);
    return r->err == RT_CFG_OK ? RT_CMD_CFG : RT_CMD_CFG_ERR;
  }
  if (c->n >= RT_CMD_MAX || (b < 0x20u && b != '\t') || b > 0x7Eu) c->overlong = 1;   // too long or binary junk: the whole line is refused at its end
  else c->line[c->n++] = (char)b;
  return RT_CMD_NONE;
}

// ---- identity ---------------------------------------------------------------------------------------------------------------------------------------
int rt_uid_valid(const uint8_t uid[16]) {
  unsigned zero = 0, ones = 0;
  for (unsigned i = 0; i < 16u; i++) { if (uid[i] == 0x00u) zero++; if (uid[i] == 0xFFu) ones++; }
  return zero != 16u && ones != 16u;
}

int rt_serial_from_uid(const uint8_t uid[16], char *out) {
  static const char hex[] = "0123456789ABCDEF";
  if (!rt_uid_valid(uid)) {
    const char *f = RT_SERIAL_FALLBACK;
    unsigned i = 0;
    while (f[i]) { out[i] = f[i]; i++; }
    out[i] = 0;
    return 0;
  }
  for (unsigned i = 0; i < 16u; i++) { out[2u * i] = hex[uid[i] >> 4]; out[2u * i + 1u] = hex[uid[i] & 15u]; }
  out[RT_SERIAL_LEN] = 0;
  return 1;
}

int rt_flash_uid_guard(uint32_t cr, uint32_t sr) {
  // CR bits 0..5 = PG SER MER BER OPTPG OPTER (the operation that STRT would start), 6 = STRT, 9 = OPTWRE (option bytes unlocked), 14 = READ (a read already in flight), 15 = FASTPG; SR bit 0 = BSY
  return (cr & (0x7Fu | (1u << 9) | (1u << 14) | (1u << 15))) == 0u && (sr & 1u) == 0u;
}
