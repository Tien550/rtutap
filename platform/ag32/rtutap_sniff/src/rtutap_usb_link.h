// USB CDC link of the firmware (Phase 7c, docs/phase7c_usb_plan.md): the thin hardware part. TinyUSB device on USB0 (USB1 connector), one CDC interface = the RTUtap data port.
// The logic (frame boundaries, line coding, commands) is rtutap_usb.c; main.c glues both. Only built with RT_LINK_USB = 1.
#ifndef RTUTAP_USB_LINK_H
#define RTUTAP_USB_LINK_H

#include <stdint.h>
#include "rtutap_usb.h"

#ifndef RT_LINK_USB
#define RT_LINK_USB 1                              // 1: the data port is the USB CDC (default); 0: UART0 / COM17 as in Phase 7b (bring-up, DAP-Link only; -DRT_LINK_USB=0)
#endif

extern char rt_usb_serial[RT_SERIAL_LEN + 1u];    // USB serial number string (flash unique ID, or the fallback)
// what the unique-ID read saw (printed in the banner): state, the four raw words, CR and SR before the read
enum { RT_UID_NOT_TRIED = 0, RT_UID_OK = 1, RT_UID_REFUSED = 2, RT_UID_INVALID = 3 };
extern uint32_t rt_usb_uid_raw[4], rt_usb_uid_cr, rt_usb_uid_sr, rt_usb_uid_cr_after;
extern int rt_usb_uid_state;

// Reads the 128-bit flash unique ID: the ONE flash-controller access of this firmware (CLAUDE.md hard-rule exception of 2026-10-26; the read with the flash locked returns zeros). Once at boot, before USB starts,
// interrupts off: FLASH_Unlock() (the two KEYR keys), rt_flash_uid_guard() on CR / SR, FLASH_GetUniqueID(), FLASH_Lock() at once. Returns 1 when a plausible ID was read, 0 otherwise (refused, or all 0x00 / 0xFF):
// the serial is then the fallback string.
int rt_usb_uid_read(uint8_t uid[16]);

void rt_usb_init(void);                           // serial string, tusb_init (the D+ pull-up goes on: the host starts enumerating)
void rt_usb_task(void);                           // tud_task(): call at least every few hundred microseconds

int rt_usb_mounted(void);
int rt_usb_open(void);                            // mounted and the host has the port open (DTR)

unsigned rt_usb_rx_avail(void);
unsigned rt_usb_rx_read(uint8_t *d, unsigned n);
unsigned rt_usb_tx_free(void);
unsigned rt_usb_tx_write(const uint8_t *d, unsigned n);   // non-blocking, returns the number of bytes accepted
void rt_usb_tx_flush(void);
void rt_usb_tx_clear(void);

// events recorded by the TinyUSB callbacks; every take clears the flag
int rt_usb_take_open(void);                       // the host opened the port (DTR 0 -> 1)
int rt_usb_take_umount(void);                     // the USB device was reset / unplugged / suspended into unconfigured state
int rt_usb_take_line_coding(uint32_t *rate, uint8_t *stop, uint8_t *parity, uint8_t *bits);   // a SET_LINE_CODING arrived (the last one wins)

typedef struct { uint32_t mounts, umounts, suspends, resumes, dtr_edges, line_codings, uid_ok, uid_refused; } rt_usb_stats_t;
extern volatile rt_usb_stats_t rt_usb_stats;

#endif
