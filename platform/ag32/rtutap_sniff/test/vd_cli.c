// Host harness of rt_vd_pattern: "<verdict 0|1|2> <elapsed_us>" per line -> "<running> <lit hex>"
#include <stdio.h>
#include <stdlib.h>
#include "../src/rtutap_selftest.h"
int main(void) {
  char buf[64];
  unsigned v;
  unsigned long e;
  while (fgets(buf, sizeof buf, stdin)) {
    uint8_t lit = 0xAA;
    if (sscanf(buf, "%u %lu", &v, &e) != 2) continue;
    int r = rt_vd_pattern((int)v, (uint32_t)e, &lit);
    printf("%d %X\n", r, r ? lit : 0xAA);
  }
  return 0;
}
