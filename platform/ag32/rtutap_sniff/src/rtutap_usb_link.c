// USB CDC link, hardware part (see rtutap_usb_link.h). Derived from the SDK example usb/cdc_msc (TinyUSB), reduced to one CDC.
#include "rtutap_usb_link.h"
#if RT_LINK_USB
#include "bsp/board_api.h"
#include "tusb.h"
#include "system.h"
#include "flash.h"

char rt_usb_serial[RT_SERIAL_LEN + 1u] = RT_SERIAL_FALLBACK;
volatile rt_usb_stats_t rt_usb_stats;
uint32_t rt_usb_uid_raw[4], rt_usb_uid_cr, rt_usb_uid_sr, rt_usb_uid_cr_after;
int rt_usb_uid_state;

static volatile int ev_open, ev_umount, ev_lc, dtr_now;
static volatile uint32_t lc_rate;
static volatile uint8_t lc_stop, lc_parity, lc_bits;

// ---- TinyUSB callbacks ---------------------------------------------------------------------------------------------------------------------------------
void tud_mount_cb(void) { rt_usb_stats.mounts++; }
void tud_umount_cb(void) { rt_usb_stats.umounts++; ev_umount = 1; dtr_now = 0; }
void tud_suspend_cb(bool remote_wakeup_en) { (void)remote_wakeup_en; rt_usb_stats.suspends++; }
void tud_resume_cb(void) { rt_usb_stats.resumes++; }

void tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts) {
  (void)itf; (void)rts;
  if (dtr && !dtr_now) ev_open = 1;
  dtr_now = dtr;
  rt_usb_stats.dtr_edges++;
}

void tud_cdc_line_coding_cb(uint8_t itf, cdc_line_coding_t const *p) {
  (void)itf;
  lc_rate = p->bit_rate; lc_stop = p->stop_bits; lc_parity = p->parity; lc_bits = p->data_bits;
  ev_lc = 1;
  rt_usb_stats.line_codings++;
}

// ---- unique ID -------------------------------------------------------------------------------------------------------------------------------------------
int rt_usb_uid_read(uint8_t uid[16]) {
  uint32_t id[4] = { 0, 0, 0, 0 }, prev;
  rt_usb_uid_cr = FLASH->CR; rt_usb_uid_sr = FLASH->SR;
  if (!rt_flash_uid_guard(rt_usb_uid_cr, rt_usb_uid_sr)) { rt_usb_stats.uid_refused++; rt_usb_uid_state = RT_UID_REFUSED; return 0; }
  // The ONE flash-controller access of this firmware (CLAUDE.md, hard-rule exception of 2026-10-26): unlock (writes the two KEYR keys only), the four reads, lock at once.
  // With the flash locked the same reads return all zeros (measured 2026-10-26: CR = 0x80, UID = 0). Option bytes / read protection are never touched.
  __asm__ volatile("csrrci %0, mstatus, 8" : "=r"(prev) : : "memory");          // MIE off for the whole sequence
  FLASH_Unlock();
  if (rt_flash_uid_guard(FLASH->CR, FLASH->SR)) FLASH_GetUniqueID(id);           // 4 x FLASH_FlexRead(0x4B): CR.READ + CR.STRT with CR bits 0..5 verified clear
  FLASH_Lock();
  rt_usb_uid_cr_after = FLASH->CR;
  if (prev & 8u) __asm__ volatile("csrsi mstatus, 8" : : : "memory");
  for (unsigned w = 0; w < 4u; w++) rt_usb_uid_raw[w] = id[w];
  for (unsigned w = 0; w < 4u; w++) for (unsigned k = 0; k < 4u; k++) uid[4u * w + k] = (uint8_t)(id[w] >> (24u - 8u * k));
  if (!rt_uid_valid(uid)) { rt_usb_uid_state = RT_UID_INVALID; return 0; }
  rt_usb_uid_state = RT_UID_OK;
  rt_usb_stats.uid_ok++;
  return 1;
}

void rt_usb_init(void) {
  uint8_t uid[16] = { 0 };
  (void)rt_usb_uid_read(uid);
  (void)rt_serial_from_uid(uid, rt_usb_serial);
  tusb_rhport_init_t dev_init = { .role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO };
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  if (board_init_after_tusb) board_init_after_tusb();
}

void rt_usb_task(void) { tud_task(); }

int rt_usb_mounted(void) { return tud_mounted(); }
int rt_usb_open(void) { return tud_mounted() && tud_cdc_connected(); }

unsigned rt_usb_rx_avail(void) { return tud_cdc_available(); }
unsigned rt_usb_rx_read(uint8_t *d, unsigned n) { return tud_cdc_read(d, n); }
unsigned rt_usb_tx_free(void) { return tud_cdc_write_available(); }
unsigned rt_usb_tx_write(const uint8_t *d, unsigned n) { return tud_cdc_write(d, n); }
void rt_usb_tx_flush(void) { tud_cdc_write_flush(); }
void rt_usb_tx_clear(void) { tud_cdc_write_clear(); }

int rt_usb_take_open(void) { int e = ev_open; ev_open = 0; return e; }
int rt_usb_take_umount(void) { int e = ev_umount; ev_umount = 0; return e; }
int rt_usb_take_line_coding(uint32_t *rate, uint8_t *stop, uint8_t *parity, uint8_t *bits) {
  if (!ev_lc) return 0;
  ev_lc = 0;
  *rate = lc_rate; *stop = lc_stop; *parity = lc_parity; *bits = lc_bits;
  return 1;
}

#endif // RT_LINK_USB
