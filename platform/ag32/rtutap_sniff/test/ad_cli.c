// Host harness of rtutap_adapter.c. Commands on stdin, one per line:
//   cfg <t35_us> <forward_own>      init
//   b <hex byte> <now_us>           a byte from the PC
//   p <now_us>                      poll
//   e <hex64 event word>            a bus event
//   idle <0|1>                      transmitter idle flag
//   o <hex bytes...>                   offer a complete frame (USB link) -> "OFFER 0|1"
//   reset
// Output: "TX <n> <hex bytes>" when the adapter hands a frame to the transmitter, "PC <hex byte>" per byte to the PC, "STATS ..." at the end.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/rtutap_adapter.h"

static int idle_flag = 1;
static uint32_t cur_t;                            // last time seen on a "b" / "p" command
static int model;                                 // "txmodel": the transmitter is busy for lead + n * char + tail after a hand-over, and idle again after that
static uint32_t char_us, extra_us, busy_until;
static void tx_frame(void *ctx, const uint8_t *d, unsigned n) {
  (void)ctx;
  if (model) { printf("AT %u\n", cur_t); busy_until = cur_t + extra_us + n * char_us; }
  printf("TX %u", n);
  for (unsigned i = 0; i < n; i++) printf(" %02x", d[i]);
  printf("\n");
  idle_flag = 0;                                  // busy until the test says idle again
}
static int tx_idle(void *ctx) { (void)ctx; return model ? (int)((int32_t)(cur_t - busy_until) >= 0) : idle_flag; }
static void to_pc(void *ctx, uint8_t b) { (void)ctx; printf("PC %02x\n", b); }

int main(void) {
  rt_adapter_t a;
  rt_ad_ops_t ops = { tx_frame, tx_idle, to_pc };
  char line[2048];
  rt_ad_init(&a, &ops, 0, 4010, 0);
  while (fgets(line, sizeof line, stdin)) {
    char cmd[16]; unsigned long long w; unsigned x, t;
    if (sscanf(line, "%15s", cmd) != 1) continue;
    if (!strcmp(cmd, "cfg")) { unsigned t35, fo; sscanf(line, "%*s %u %u", &t35, &fo); rt_ad_init(&a, &ops, 0, t35, (int)fo); }
    else if (!strcmp(cmd, "b")) { sscanf(line, "%*s %x %u", &x, &t); if (t > cur_t) cur_t = t; rt_ad_pc_byte(&a, (uint8_t)x, t); }
    else if (!strcmp(cmd, "pn")) { unsigned tnow; sscanf(line, "%*s %u", &tnow); cur_t = tnow; rt_ad_poll(&a, tnow); }       // poll with a time that may be older than a byte stamp
    else if (!strcmp(cmd, "p")) { sscanf(line, "%*s %u", &t); cur_t = t; rt_ad_poll(&a, t); }
    else if (!strcmp(cmd, "txmodel")) { model = 1; sscanf(line, "%*s %u %u", &char_us, &extra_us); busy_until = 0; }
    else if (!strcmp(cmd, "e")) { w = strtoull(line + 2, 0, 16); rt_ad_event(&a, (uint32_t)w, (uint32_t)(w >> 32)); }
    else if (!strcmp(cmd, "idle")) { sscanf(line, "%*s %u", &x); idle_flag = (int)x; }
    else if (!strcmp(cmd, "o")) {
      uint8_t buf[300];
      unsigned n = 0;
      char *end = line + 1;
      for (;;) { while (*end == ' ') end++; if (*end == '\n' || *end == 0) break; buf[n++] = (uint8_t)strtoul(end, &end, 16); }
      printf("OFFER %d\n", rt_ad_offer(&a, buf, n));
    }
    else if (!strcmp(cmd, "reset")) rt_ad_reset(&a);
    else if (!strcmp(cmd, "lead")) { unsigned baud; sscanf(line, "%*s %u", &baud); printf("LEAD %u %u\n", baud, rt_de_lead_ticks(baud)); }
    else if (!strcmp(cmd, "t35")) { unsigned baud, bits; sscanf(line, "%*s %u %u", &baud, &bits); printf("T35 %u\n", rt_ad_t35_us(baud, bits)); }
  }
  printf("STATS frames_tx=%u dropped_frames=%u dropped_bytes=%u to_pc=%u own_skipped=%u events=%u pend=%u cur=%u frames_in=%u bytes_in=%u tx_done=%u tx_done_bad=%u\n", a.frames_tx, a.frames_dropped, a.bytes_dropped,
         a.bytes_to_pc, a.own_skipped, a.events, a.pend_n, a.cur_n, a.frames_in, a.bytes_in, a.tx_done, a.tx_done_bad);
  return 0;
}
