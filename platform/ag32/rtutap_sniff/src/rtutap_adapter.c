// ADAPTER mode logic (see rtutap_adapter.h).
#include "rtutap_adapter.h"

void rt_ad_init(rt_adapter_t *a, const rt_ad_ops_t *ops, void *ctx, uint32_t t35_us, int forward_own) {
  char *z = (char *)a;
  for (unsigned i = 0; i < sizeof *a; i++) z[i] = 0;
  a->ops = *ops;
  a->ctx = ctx;
  a->t35_us = t35_us;
  a->forward_own = forward_own;
}

void rt_ad_reset(rt_adapter_t *a) {
  a->cur_n = 0;
  a->pend_n = 0;
}

uint32_t rt_ad_t35_us(uint32_t baud, unsigned char_bits) {
  if (baud > 19200u) return 1750u;
  return (uint32_t)((3500000ull * char_bits + baud / 2u) / baud);       // 3.5 characters
}

unsigned rt_de_lead_ticks(uint32_t baud) {
  // tick16 = 1 / (16 * baud) s; need 150 ns = 1.66 x the MAX3485 maximum enable time (90 ns), 1.25 x the slowest clone (120 ns)
  uint64_t t = (150ull * 16u * baud + 999999999ull) / 1000000000ull;    // ceil(150e-9 * 16 * baud)
  if (t < 1u) t = 1u;
  if (t > 255u) t = 255u;
  return (unsigned)t;
}

void rt_ad_pc_byte(rt_adapter_t *a, uint8_t b, uint32_t now_us) {
  a->bytes_in++;
  if (a->cur_n < RT_AD_MAX_FRAME) a->cur[a->cur_n++] = b;
  else a->bytes_dropped++;
  a->last_us = now_us;
}

void rt_ad_poll(rt_adapter_t *a, uint32_t now_us) {
  // `now_us` may be OLDER than the stamp of the last byte (the caller reads the clock, then reads UART0 and stamps the bytes): that is zero elapsed time, not 2^32 - x.
  // The unsigned subtraction used to turn it into a huge value, every byte then ended its own frame (bench bug of 2026-10-26, docs/phase7b_plan.md).
  int32_t elapsed = (int32_t)(now_us - a->last_us);
  if (a->cur_n && elapsed >= 0 && (uint32_t)elapsed >= a->t35_us) {
    a->frames_in++;
    if (!a->pend_n) {
      for (unsigned i = 0; i < a->cur_n; i++) a->pend[i] = a->cur[i];
      a->pend_n = a->cur_n;
    } else {
      a->frames_dropped++;
    }
    a->cur_n = 0;
  }
  if (a->pend_n && a->ops.tx_idle(a->ctx)) {
    a->ops.tx_frame(a->ctx, a->pend, a->pend_n);
    a->pend_n = 0;
    a->frames_tx++;
  }
}

void rt_ad_event(rt_adapter_t *a, uint32_t lo, uint32_t hi) {
  unsigned type = hi >> 28, flags = (hi >> 20) & 0xFFu, aux = (hi >> 8) & 0xFFFu;
  (void)lo;
  a->events++;
  if (type == 6u) {                                            // TX_DONE: count it, any flag is an error of the transmission
    a->tx_done++;
    a->last_tx_done_flags = flags & 0xFu;
    if (flags & 0xFu) a->tx_done_bad++;
    return;
  }
  if (type != 2u) return;                                      // only BYTE events carry data
  if ((flags & 0x10u) && !a->forward_own) { a->own_skipped++; return; }
  a->ops.to_pc(a->ctx, (uint8_t)aux);
  a->bytes_to_pc++;
}

int rt_ad_offer(rt_adapter_t *a, const uint8_t *d, unsigned n) {
  if (a->pend_n || !n || n > RT_AD_MAX_FRAME) return 0;
  for (unsigned i = 0; i < n; i++) a->pend[i] = d[i];
  a->pend_n = n;
  a->frames_in++;
  a->bytes_in += n;
  return 1;
}
