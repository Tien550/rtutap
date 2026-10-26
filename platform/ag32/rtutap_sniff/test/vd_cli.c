// Host harness of rt_vd_pass_pattern: "<elapsed_us>" per line -> "<running> <lit hex>"
#include <stdio.h>
#include <stdlib.h>
#include "../src/rtutap_selftest.h"
int main(void) {
  char buf[64];
  while (fgets(buf, sizeof buf, stdin)) {
    uint8_t lit = 0xAA;
    int r = rt_vd_pass_pattern((uint32_t)strtoul(buf, 0, 10), &lit);
    printf("%d %X\n", r, r ? lit : 0xAA);
  }
  return 0;
}
