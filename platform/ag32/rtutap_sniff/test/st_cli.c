// Host harness of rtutap_selftest.c: "<hex64 event word>" per line on stdin -> the formatter -> the self-test judge. Prints the frame lines, then "VD <RT_VD_*>" (the LED verdict), then the verdict line.
//   first line: "cycles <n> [extra_errors <m>]"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/rtutap_fmt.h"
#include "../src/rtutap_selftest.h"

static rt_selftest_t st;
static void emit(const char *line, void *ctx) { (void)ctx; puts(line); }
static void on_frame(const rt_frame_info_t *fi, void *ctx) { (void)ctx; rt_st_frame(&st, fi); }

int main(void) {
  rt_fmt_t f;
  char buf[128];
  unsigned cycles = 10, extra = 0, seen_done = 0;
  rt_fmt_init(&f, emit, 0);
  f.on_frame = on_frame;
  if (fgets(buf, sizeof buf, stdin)) sscanf(buf, "cycles %u extra_errors %u", &cycles, &extra);
  rt_st_begin(&st, cycles);
  while (fgets(buf, sizeof buf, stdin)) {
    uint64_t w = strtoull(buf, 0, 16);
    rt_fmt_event(&f, (uint32_t)w, (uint32_t)(w >> 32));
    if (f.tx_done != seen_done) { seen_done = f.tx_done; rt_st_tx_done(&st, f.last_tx_done_bytes, f.last_tx_done_flags); }
  }
  st.extra_errors = extra + f.stream_errors + f.overflow_events;
  char res[256];
  int passed = rt_st_result(&st, res, sizeof res);
  printf("VD %d\n", rt_vd_from_result(passed));          // the LED verdict the firmware would show for this result
  puts(res);
  return 0;
}
