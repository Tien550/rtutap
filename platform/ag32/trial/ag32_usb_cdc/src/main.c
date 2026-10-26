// Feasibility trial for the board's second Type-C "USB1" (docs/usb1_feasibility.md): TinyUSB device, one CDC (virtual COM port), derived from the SDK example usb/cdc_msc
// (EX/usb/cdc_msc/src/main.c). Console: UART0 / COM17 at 115200 (the DAP-Link): USB events, the USB controller's PORTSC, line coding / DTR, byte counts.
//   CDC: every received byte is echoed; once per second a line "RTUtap USB trial alive n" is sent to the PC when the port is open (DTR).
#include <stdio.h>
#include "bsp/board_api.h"
#include "tusb.h"
#include "system.h"
#include "util.h"
#include "usb.h"

static volatile uint32_t ev_mount, ev_umount, ev_suspend, ev_resume, ev_dtr, rx_bytes, tx_bytes;
static volatile int last_dtr = -1, last_rts = -1;

void tud_mount_cb(void)   { ev_mount++; }
void tud_umount_cb(void)  { ev_umount++; }
void tud_suspend_cb(bool remote_wakeup_en) { (void)remote_wakeup_en; ev_suspend++; }
void tud_resume_cb(void)  { ev_resume++; }

void tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts) {
  (void)itf;
  last_dtr = dtr; last_rts = rts;
  ev_dtr++;
}

static void cdc_task(void) {
  // echo only what fits into the TX FIFO (tud_cdc_write returns the accepted count; ignoring it loses data when the host reads slowly)
  uint32_t room = tud_cdc_write_available();
  if (room && tud_cdc_available()) {
    char buf[64];
    uint32_t n = tud_cdc_read(buf, room < sizeof buf ? room : sizeof buf);
    rx_bytes += n;
    tx_bytes += tud_cdc_write(buf, n);
    tud_cdc_write_flush();
  }
}

int main(void) {
  board_init();
  printf("\r\nUSB CDC trial: SYSCLK=%lu Hz, device %s\r\n", (unsigned long)SYS_GetSysClkFreq(), "AGRV2KL48 / USB0 device");

  tusb_rhport_init_t dev_init = { .role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO };
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  if (board_init_after_tusb) board_init_after_tusb();
  printf("tusb_init done; USBCMD=0x%08lx PORTSC=0x%08lx\r\n", (unsigned long)USB->USBCMD, (unsigned long)USB->PORTSC);

  uint32_t t_last = UTIL_GetMSec(), n_alive = 0, portsc_last = 0xFFFFFFFFu;
  for (;;) {
    tud_task();
    cdc_task();
    uint32_t portsc = USB->PORTSC;
    uint32_t now = UTIL_GetMSec();
    // PORTSC bits 11:10 are the live D+/D- line status and flip with every packet: not an event (printing them blocked the loop and flooded the console)
    if ((portsc & ~0xC00u) != (portsc_last & ~0xC00u)) {
      printf("[%lu ms] PORTSC=0x%08lx (connect=%d speed=%lu) USBSTS=0x%08lx mounted=%d suspended=%d\r\n", (unsigned long)now, (unsigned long)portsc,
             (int)((portsc & USB_PORTSC_CCS) != 0), (unsigned long)((portsc & USB_PORTSC_PSPD) >> USB_PORTSC_PSPD_OFFSET), (unsigned long)USB->USBSTS,
             (int)tud_mounted(), (int)tud_suspended());
      portsc_last = portsc;
    }
    if ((uint32_t)(now - t_last) >= 1000u) {
      t_last = now;
      if (tud_cdc_connected() && rx_bytes == 0) {                  // the alive line only until the PC has sent something (the echo tests compare the stream byte by byte)
        char line[48];
        int n = snprintf(line, sizeof line, "RTUtap USB trial alive %lu\r\n", (unsigned long)n_alive++);
        tx_bytes += tud_cdc_write(line, (uint32_t)n);
        tud_cdc_write_flush();
      }
      printf("[%lu ms] mount=%lu umount=%lu suspend=%lu resume=%lu dtr_events=%lu (dtr=%d rts=%d) rx=%lu tx=%lu ready=%d connected=%d\r\n", (unsigned long)now,
             (unsigned long)ev_mount, (unsigned long)ev_umount, (unsigned long)ev_suspend, (unsigned long)ev_resume, (unsigned long)ev_dtr, last_dtr, last_rts,
             (unsigned long)rx_bytes, (unsigned long)tx_bytes, (int)tud_cdc_ready(), (int)tud_cdc_connected());
    }
  }
}
