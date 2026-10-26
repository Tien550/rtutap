// ADAPTER mode, transparent converter (Phase 7b, docs/phase7b_plan.md §2.2). Pure C, no SDK includes: host-tested (platform/ag32/rtutap_sniff/test/).
//
//   PC -> bus: bytes from UART0 RX (COM17) are collected into a frame; the frame ends after UART0 silence >= t3.5; it is written to the TX FIFO and sent WITHOUT append_crc
//              (the PC application already added the CRC). One frame is kept while the transmitter is busy; further frames are dropped and counted.
//   bus -> PC: BYTE events of the event stream that are not our own transmission (own_tx flag clear) are forwarded raw to UART0 TX. SOF / EOF / TX_DONE / OVERFLOW are consumed silently.
//              Bytes with a parity / framing error are forwarded too (the PC's CRC check rejects the frame). No text output at all.
#ifndef RTUTAP_ADAPTER_H
#define RTUTAP_ADAPTER_H

#include <stdint.h>

#define RT_AD_MAX_FRAME 256u         // TX FIFO depth

typedef struct {
  void (*tx_frame)(void *ctx, const uint8_t *d, unsigned n);   // write n bytes to TX_FIFO, then TX_CTRL = send (no CRC append)
  int  (*tx_idle)(void *ctx);                                  // 1 when tx_path is idle (STATUS.tx_state == 0)
  void (*to_pc)(void *ctx, uint8_t b);                         // one byte to UART0 TX
} rt_ad_ops_t;

typedef struct {
  rt_ad_ops_t ops;
  void *ctx;
  uint32_t t35_us;
  int forward_own;                   // debug: also forward our own echo (build flag RT_FORWARD_OWN)
  uint8_t cur[RT_AD_MAX_FRAME];
  unsigned cur_n;
  uint32_t last_us;
  uint8_t pend[RT_AD_MAX_FRAME];
  unsigned pend_n;
  // statistics
  uint32_t frames_tx, frames_dropped, bytes_dropped, bytes_to_pc, own_skipped, events;
  uint32_t frames_in, bytes_in;           // PC frames closed by the silence / bytes received from the PC (frames_in = frames_tx + frames_dropped + one still queued)
  uint32_t tx_done, tx_done_bad, last_tx_done_flags;   // TX_DONE events seen / with any flag set (collision, echo_missing, aborted, backed_off)
} rt_adapter_t;

void rt_ad_init(rt_adapter_t *a, const rt_ad_ops_t *ops, void *ctx, uint32_t t35_us, int forward_own);
void rt_ad_reset(rt_adapter_t *a);                              // drop everything in flight (mode change); keeps the statistics
void rt_ad_pc_byte(rt_adapter_t *a, uint8_t b, uint32_t now_us);   // a byte received from the PC on UART0
void rt_ad_poll(rt_adapter_t *a, uint32_t now_us);              // frame end by silence, hand over to the transmitter
// USB link (docs/phase7c_usb_plan.md): a complete frame from the USB framer (rtutap_usb.h) goes straight to the hand-over slot; 0 = the slot is still occupied (the caller keeps the frame queued, nothing is lost).
// The transmitter itself still starts it from rt_ad_poll() once tx_idle().
int rt_ad_offer(rt_adapter_t *a, const uint8_t *d, unsigned n);
void rt_ad_event(rt_adapter_t *a, uint32_t lo, uint32_t hi);    // one 64-bit event word of the core
uint32_t rt_ad_t35_us(uint32_t baud, unsigned char_bits);
// DE lead for DE_TIMING in tick16 (1/16 bit) units: the driver needs tPZL/tPZH (MAX3485: 90 ns max, 120 ns for clones) before the start bit; rule = max(1, ceil(150 ns / tick16)), docs/ag32/OPEN_QUESTIONS.md B8
unsigned rt_de_lead_ticks(uint32_t baud);       // t3.5 of the bus config (fixed 1750 us above 19200 baud)

#endif
