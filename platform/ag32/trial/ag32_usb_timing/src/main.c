// Host-timing measurement for the USB CDC link (docs/phase7c_usb_plan.md step A): how do the PC's writes arrive as USB OUT packets?
// For every OUT packet the device records the time (microseconds, UTIL_GetUSec) and the number of new bytes (0 = a zero-length packet: TinyUSB calls tud_cdc_rx_cb for it when the RX FIFO is not empty,
// cdc_device.c:463-479, so the FIFO is NOT drained during a burst). A burst ends after 30 ms without a packet: the device then sends ONE text line to the PC over the same CDC and drains the FIFO:
//   B n=<packets> bytes=<total> xor=<XX> zlp=<count> min=<us> max=<us> h=<8 gap-histogram buckets> sizes=<first 40> gaps=<first 40>
// gap buckets (us): <500, <1000, <1500, <2000, <3000, <5000, <10000, >=10000. The main loop never prints or blocks, so the timestamps are accurate to a few microseconds.
// No RS-485, no RTUtap logic: this trial replaces the FPGA logic of the board (stub IP).
#include <stdio.h>
#include "bsp/board_api.h"
#include "tusb.h"
#include "system.h"
#include "util.h"
#include "uart.h"

#define MAX_PK 1024u
#define BURST_END_US 30000u

static uint32_t pk_t[MAX_PK];
static uint16_t pk_n[MAX_PK];
static unsigned npk;
static uint32_t last_t, prev_avail;
static volatile uint32_t total_pk;

void tud_cdc_rx_cb(uint8_t itf) {
  uint32_t now = UTIL_GetUSec();
  uint32_t avail = tud_cdc_n_available(itf);
  uint32_t delta = avail - prev_avail;
  prev_avail = avail;
  if (npk < MAX_PK) { pk_t[npk] = now; pk_n[npk] = (uint16_t)delta; npk++; }
  last_t = now;
  total_pk++;
}

static void send_text(const char *s, unsigned n) {
  while (n) {
    uint32_t w = tud_cdc_write(s, n);
    s += w; n -= w;
    tud_cdc_write_flush();
    tud_task();
  }
}

static void report_burst(void) {
  uint8_t x = 0;
  uint32_t bytes = 0;
  unsigned zlp = 0;
  uint32_t gmin = 0xFFFFFFFFu, gmax = 0, h[8] = {0};
  static const uint32_t edge[7] = { 500, 1000, 1500, 2000, 3000, 5000, 10000 };
  for (unsigned i = 0; i < npk; i++) {
    bytes += pk_n[i];
    if (pk_n[i] == 0) zlp++;
    if (i) {
      uint32_t g = pk_t[i] - pk_t[i - 1];
      if (g < gmin) gmin = g;
      if (g > gmax) gmax = g;
      unsigned b = 0;
      while (b < 7 && g >= edge[b]) b++;
      h[b]++;
    }
  }
  // drain the FIFO (content check: XOR of all bytes)
  while (tud_cdc_available()) { int c = tud_cdc_read_char(); if (c >= 0) x ^= (uint8_t)c; }
  static char line[1400];
  int n = snprintf(line, sizeof line, "B n=%u bytes=%lu xor=%02X zlp=%u min=%lu max=%lu h=%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu sizes=", npk, (unsigned long)bytes, x, zlp,
                   (unsigned long)(npk > 1 ? gmin : 0), (unsigned long)gmax, (unsigned long)h[0], (unsigned long)h[1], (unsigned long)h[2], (unsigned long)h[3],
                   (unsigned long)h[4], (unsigned long)h[5], (unsigned long)h[6], (unsigned long)h[7]);
  for (unsigned i = 0; i < npk && i < 40 && n < (int)sizeof line - 80; i++) n += snprintf(line + n, sizeof line - n, "%s%u", i ? "," : "", (unsigned)pk_n[i]);
  n += snprintf(line + n, sizeof line - n, " gaps=");
  for (unsigned i = 1; i < npk && i < 41 && n < (int)sizeof line - 40; i++) n += snprintf(line + n, sizeof line - n, "%s%lu", i > 1 ? "," : "", (unsigned long)(pk_t[i] - pk_t[i - 1]));
  n += snprintf(line + n, sizeof line - n, "\n");
  send_text(line, (unsigned)n);
  for (int k = 0; k < n; k++) { while (UART_IsTxFifoFull(UART0)) {} UART_TransmitData(UART0, (uint8_t)line[k]); }   // the same line on UART0 (COM17), without stdio: lets an application that owns the CDC port (QModMaster, rtutap) be measured
  npk = 0;
  prev_avail = 0;
}

int main(void) {
  board_init();
  printf("\r\nUSB timing trial: SYSCLK=%lu Hz (OUT packet log, one result line per burst on the CDC port)\r\n", (unsigned long)SYS_GetSysClkFreq());
  tusb_rhport_init_t dev_init = { .role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO };
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  for (;;) {
    tud_task();
    if (npk && (uint32_t)(UTIL_GetUSec() - last_t) >= BURST_END_US) report_burst();
  }
}
