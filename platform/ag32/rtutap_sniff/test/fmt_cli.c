// Host harness of rtutap_fmt.c: reads "<hex64 event word>" per line on stdin, prints the formatter's lines, then a "STATS" line.
#include <stdio.h>
#include <stdlib.h>
#include "../src/rtutap_fmt.h"

static void emit(const char *line, void *ctx) { (void)ctx; puts(line); }

int main(void) {
  rt_fmt_t f;
  char buf[64];
  rt_fmt_init(&f, emit, 0);
  while (fgets(buf, sizeof buf, stdin)) {
    uint64_t w = strtoull(buf, 0, 16);
    if (buf[0] == '#') { rt_fmt_reset_stream(&f); continue; }
    rt_fmt_event(&f, (uint32_t)w, (uint32_t)(w >> 32));
  }
  printf("STATS events=%u frames=%u bad=%u tx_frames=%u tx_done=%u ovf=%u lost=%u errors=%u orphan=%u\n", f.events, f.frames, f.bad_crc, f.tx_frames,
         f.tx_done, f.overflow_events, f.lost_events, f.stream_errors, f.orphan_bytes);
  return 0;
}
