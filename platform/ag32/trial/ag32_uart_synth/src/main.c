#include "board.h"

// Register window of the FPGA IP (logic/probe_ip.v)
#define PROBE_VERSION  (MMIO_BASE + 0x00)
#define PROBE_COUNTER  (MMIO_BASE + 0x04)
#define PROBE_SCRATCH  (MMIO_BASE + 0x08)

#define EXPECTED_VERSION 0x00010000u

int main(void)
{
  board_init(); // clocks, interrupts, console UART0 (LOGGER_UART from platformio.ini)

  printf("\nAG32 probe: DEVICE_ID=0x%08lx SYSCLK=%lu Hz\n",
         (unsigned long)SYS->DEVICE_ID, (unsigned long)SYS_GetSysClkFreq());

  uint32_t version = RD_REG(PROBE_VERSION);
  printf("VERSION=0x%08lx %s\n", (unsigned long)version, version == EXPECTED_VERSION ? "OK" : "MISMATCH");

  WR_REG(PROBE_SCRATCH, 0xA5A5C3C3u);
  uint32_t scratch = RD_REG(PROBE_SCRATCH);
  printf("SCRATCH write/read 0x%08lx %s\n", (unsigned long)scratch, scratch == 0xA5A5C3C3u ? "OK" : "MISMATCH");

  for (int i = 0; ; ++i) {
    uint32_t c0 = RD_REG(PROBE_COUNTER);
    UTIL_IdleMs(100);
    uint32_t c1 = RD_REG(PROBE_COUNTER);
    printf("[%d] COUNTER %lu -> %lu  delta=%lu (expect ~%lu for 100 ms)\n", i,
           (unsigned long)c0, (unsigned long)c1, (unsigned long)(c1 - c0),
           (unsigned long)(BOARD_BUS_FREQUENCY / 10));
    UTIL_IdleMs(900);
  }
}
