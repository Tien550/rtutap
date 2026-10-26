// RTUtap on the AG32 (Phase 7b, docs/phase7b_plan.md): the firmware behaves like a converter and starts nothing by itself.
//
//   The mode is chosen by the hardware switches PIN_22:PIN_21 (FPGA, docs/mode_ctrl.md); this firmware only follows the applied mode (STATUS[24:23]):
//     SNIFF    text monitor on UART0/COM17 (115200 8N1): one line per frame "[t] len=N CRC=OK|BAD  <bytes>" (+ rsp= for request/response pairs), WARN lines.
//              Bytes received on COM17 are never transmitted; only '?' (status) is accepted.
//     ADAPTER  transparent converter on UART0 at the bus config (9600 8E1): PC frames (end = UART0 silence >= t3.5) -> TX FIFO -> bus without append_crc;
//              bus bytes that are not our own echo -> raw to the PC. No text output. echo_check is OFF (build flag RT_ECHO_CHECK=1 turns it on).
//     LOOPBACK idle; 'T' (or a press of SW2) runs the self-test and prints "SELFTEST PASS|FAIL ..."; '?' status; service keys 'B' (baud sweep), 'L' (LED test), 'D' (DAP-Link check).
//   Switch position 00 (software control) behaves as SNIFF until the Phase 6 PC protocol exists.
//   LEDs (PIN_25..28): one per applied mode + a frame/activity LED. SW2 (PIN_29) is only read.
#include "board.h"
#include "rtutap_regs.h"
#include "rtutap_fmt.h"
#include "rtutap_adapter.h"
#include "rtutap_selftest.h"

#define BUS_BAUD        9600u
#define BUS_CHAR_BITS   11u                 // 8E1
#define CORE_CLK_HZ     100000000u
#define SELFTEST_CYCLES 10u
#define CYCLE_MS        200u
// DE_TIMING is in tick16 = 1/16 bit units (docs/registers.md). The Phase 7a/7b-WIP value 0x1010 meant 16 ticks = a whole bit (104 us at 9600 baud) before and after the frame: wrong,
// an RS-485 driver needs microseconds. 1 tick = 6.5 us at 9600 baud, 0.54 us at 115200.
#define DE_LEAD_TICKS   (rt_de_lead_ticks(BUS_BAUD))   // 1 at 9600 baud; grows with the baud rate, rule in rtutap_adapter.c
#define DE_TAIL_TICKS   1u

#ifndef RT_ECHO_CHECK
#define RT_ECHO_CHECK 0                     // the MAX3485 module ties DE and /RE to one EN pin: no echo while transmitting
#endif
#ifndef RT_FORWARD_OWN
#define RT_FORWARD_OWN 0                    // debug: forward our own echo to the PC as well (with a PIN_17 -> PIN_16 jumper)
#endif

enum { MODE_SNIFF = 0, MODE_ADAPTER = 1, MODE_LOOPBACK = 2, MODE_NONE = 9 };

// LEDs: logical bit -> LED index (PIN_25 + n); polarity and order come from the LED test (docs/ag32/BOARD.md); adjust here if the board differs
#define LED_BIT_SNIFF    0
#define LED_BIT_ADAPTER  1
#define LED_BIT_LOOPBACK 2
#define LED_BIT_FRAME    3
#ifndef LED_ACTIVE_HIGH
#define LED_ACTIVE_HIGH  0                  // the LEDs are active-low (pin low = on), measured by the owner with the LED test 2026-10-26
#endif

static int cur_mode = MODE_NONE;

// ---- console: non-blocking ring buffer in front of UART0 (text lines in SNIFF / LOOPBACK, raw bytes in ADAPTER) -----------------------------------
#define CON_SIZE 8192u
static char con_buf[CON_SIZE];
static unsigned con_head, con_tail;                 // head = write, tail = read
static uint32_t con_dropped_lines, con_dropped_reported;

static unsigned con_free(void) { return CON_SIZE - 1u - ((con_head - con_tail) & (CON_SIZE - 1u)); }

static void con_service(void) {
  while (con_head != con_tail && !UART_IsTxFifoFull(UART0)) {
    UART_TransmitData(UART0, (uint8_t)con_buf[con_tail]);
    con_tail = (con_tail + 1u) & (CON_SIZE - 1u);
  }
}

static void con_put_raw(uint8_t b) {
  if (con_free() < 1u) { con_dropped_lines++; return; }
  con_buf[con_head] = (char)b;
  con_head = (con_head + 1u) & (CON_SIZE - 1u);
}

static void con_line(const char *s) {
  unsigned n = 0;
  if (cur_mode == MODE_ADAPTER) return;             // ADAPTER never prints text: the UART0 stream belongs to the PC application
  while (s[n]) n++;
  if (con_free() < n + 2u) { con_dropped_lines++; return; }
  for (unsigned i = 0; i < n; i++) { con_buf[con_head] = s[i]; con_head = (con_head + 1u) & (CON_SIZE - 1u); }
  con_put_raw('\r');
  con_put_raw('\n');
}

static void con_flush(void) { while (con_head != con_tail) con_service(); while (UART_IsTxBusy(UART0)) {} }

static void emit_cb(const char *line, void *ctx) { (void)ctx; con_line(line); }

// formatted notes without printf: "text" + decimal + "text"
static void note_u(const char *a, uint32_t v, const char *b) {
  char t[96]; unsigned n = 0, k;
  char d[12]; unsigned nd = 0;
  while (a[n] && n < 60) { t[n] = a[n]; n++; }
  do { d[nd++] = (char)('0' + v % 10u); v /= 10u; } while (v);
  while (nd) t[n++] = d[--nd];
  for (k = 0; b[k] && n < 94; k++) t[n++] = b[k];
  t[n] = 0;
  con_line(t);
}

static void note_x(const char *a, uint32_t v) {
  static const char h[] = "0123456789ABCDEF";
  char t[64]; unsigned n = 0;
  while (a[n] && n < 40) { t[n] = a[n]; n++; }
  t[n++] = '0'; t[n++] = 'x';
  for (int k = 28; k >= 0; k -= 4) t[n++] = h[(v >> k) & 15u];
  t[n] = 0;
  con_line(t);
}

// ---- UART0 format -------------------------------------------------------------------------------------------------------------------------------
#define LCR_8N1 (UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_NONE | UART_LCR_FIFO_16)
#define LCR_8E1 (UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_EVEN | UART_LCR_FIFO_16)

// UART_SetBaudRate only writes IBRD / FBRD; as on the PL011 the divisor takes effect with a write to LCR_H (found by the first baud sweep, docs/phase7a_plan.md)
static void uart0_set_format(uint32_t baud, uint32_t lcr) {
  UART_SetBaudRate(UART0, (UART_BaudRateTypeDef)baud);
  UART0->LCR_H = lcr;
}
static void uart0_set_baud(uint32_t baud) { uart0_set_format(baud, LCR_8N1); }

// ---- LEDs -----------------------------------------------------------------------------------------------------------------------------------------
static uint8_t led_shadow = 0xFF;
static uint32_t led_frame_until, drop_led_until;
static int led_frame_on;

static void led_write(uint8_t lit) {
  uint8_t pins = LED_ACTIVE_HIGH ? (uint8_t)(lit & 0xFu) : (uint8_t)(~lit & 0xFu);
  if (pins != led_shadow) { led_shadow = pins; WR_REG(RT_LED, pins); }
}
static void led_pulse(void) { led_frame_until = UTIL_GetUSec() + 40000u; led_frame_on = 1; }
static void led_update(void) {
  uint8_t lit = 0;
  if (led_frame_on && (int32_t)(UTIL_GetUSec() - led_frame_until) >= 0) led_frame_on = 0;
  if (cur_mode == MODE_SNIFF) lit |= 1u << LED_BIT_SNIFF;
  else if (cur_mode == MODE_ADAPTER) { if ((int32_t)(UTIL_GetUSec() - drop_led_until) >= 0) lit |= 1u << LED_BIT_ADAPTER; }   // dark for 300 ms after a dropped PC frame / byte
  else if (cur_mode == MODE_LOOPBACK) lit |= 1u << LED_BIT_LOOPBACK;
  if (led_frame_on) lit |= 1u << LED_BIT_FRAME;
  led_write(lit);
}

// ---- RTUtap -----------------------------------------------------------------------------------------------------------------------------------
static rt_fmt_t fmt;
static rt_adapter_t ad;
static rt_selftest_t st;
static int st_active;
static uint32_t prev_status, tx_done_seen;
static int pending_key;

// Diagnostic counters of the ADAPTER (the mode prints nothing): totals over all mode changes, readable (a) with the key '?' after switching to SNIFF / LOOPBACK and (b) from the running
// board through the debugger without touching the switches (scripts/read_diag.ps1 reads `rt_diag`).
typedef struct {
  uint32_t magic;                                          // 0x44494147 'DIAG'
  uint32_t pc_bytes, pc_frames, frames_tx, frames_dropped, bytes_dropped, tx_done, tx_done_bad, last_tx_done_flags, bytes_to_pc;
  uint32_t uart_pe, uart_fe, uart_be, uart_oe;             // UART0 receive errors (flags of the DR word), whole run
  uint32_t st_tx_overflow, st_tx_wr_rejected, st_tx_mode_rejected, st_ev_overflow;   // STATUS flags seen in ADAPTER
  uint32_t mode_changes, loops;
} rt_diag_t;
volatile rt_diag_t rt_diag = { 0x44494147u };
static rt_diag_t diag_base;                                // totals of the earlier ADAPTER runs (rt_ad_init clears the live counters)

static void diag_sync(void) {
  rt_diag.pc_bytes = diag_base.pc_bytes + ad.bytes_in;
  rt_diag.pc_frames = diag_base.pc_frames + ad.frames_in;
  rt_diag.frames_tx = diag_base.frames_tx + ad.frames_tx;
  rt_diag.frames_dropped = diag_base.frames_dropped + ad.frames_dropped;
  rt_diag.bytes_dropped = diag_base.bytes_dropped + ad.bytes_dropped;
  rt_diag.tx_done = diag_base.tx_done + ad.tx_done;
  rt_diag.tx_done_bad = diag_base.tx_done_bad + ad.tx_done_bad;
  if (ad.tx_done) rt_diag.last_tx_done_flags = ad.last_tx_done_flags;
  rt_diag.bytes_to_pc = diag_base.bytes_to_pc + ad.bytes_to_pc;
}
static void diag_rebase(void) {                            // before rt_ad_init
  diag_sync();
  diag_base.pc_bytes = rt_diag.pc_bytes; diag_base.pc_frames = rt_diag.pc_frames; diag_base.frames_tx = rt_diag.frames_tx;
  diag_base.frames_dropped = rt_diag.frames_dropped; diag_base.bytes_dropped = rt_diag.bytes_dropped; diag_base.tx_done = rt_diag.tx_done;
  diag_base.tx_done_bad = rt_diag.tx_done_bad; diag_base.bytes_to_pc = rt_diag.bytes_to_pc;
}

static uint32_t baud_inc_for(uint32_t baud) {
  return (uint32_t)((((uint64_t)16u * baud << 32) + CORE_CLK_HZ / 2u) / CORE_CLK_HZ);
}

static const char *mode_name(int m) { return m == MODE_SNIFF ? "SNIFF" : m == MODE_ADAPTER ? "ADAPTER" : m == MODE_LOOPBACK ? "LOOPBACK" : "?"; }

static void on_frame(const rt_frame_info_t *fi, void *ctx) {
  (void)ctx;
  led_pulse();
  if (st_active) rt_st_frame(&st, fi);
}

static void ts_note(const char *text) {
  uint32_t lo = RD_REG(RT_TS_LO), hi = RD_REG(RT_TS_HI) & 0xFFu;
  rt_fmt_note(&fmt, ((uint64_t)hi << 32) | lo, text);
}

// ---- ADAPTER glue ---------------------------------------------------------------------------------------------------------------------------
static void ad_tx_frame(void *ctx, const uint8_t *d, unsigned n) {
  (void)ctx;
  WR_REG(RT_TX_CTRL, RT_TX_FLUSH);                          // idle: clears stale TX status flags and the FIFO
  for (unsigned i = 0; i < n; i++) WR_REG(RT_TX_FIFO, d[i]);
  WR_REG(RT_TX_CTRL, RT_TX_SEND);                           // no append_crc: the PC application already added the CRC
}
static int ad_tx_idle(void *ctx) { (void)ctx; return RT_ST_TX_STATE(RD_REG(RT_STATUS)) == 0u; }
static void ad_to_pc(void *ctx, uint8_t b) { (void)ctx; con_put_raw(b); led_pulse(); }

// start the core in `mode` (the applied mode of the switches): run = 0, configuration, run = 1; UART0 follows the mode
static void enter_mode(int mode) {
  static const rt_ad_ops_t ops = { ad_tx_frame, ad_tx_idle, ad_to_pc };
  cur_mode = mode;
  WR_REG(RT_CTRL, 0);                                       // run = 0: everything except the register block in reset
  con_head = con_tail = 0;                                  // whatever was queued for the old mode is meaningless now
  uart0_set_format(mode == MODE_ADAPTER ? BUS_BAUD : 115200u, mode == MODE_ADAPTER ? LCR_8E1 : LCR_8N1);
  while (!UART_IsRxFifoEmpty(UART0)) (void)UART0->DR;
  WR_REG(RT_BAUD_CFG, baud_inc_for(BUS_BAUD));
  WR_REG(RT_LINE_CFG, 1u);                                  // 8E1
  WR_REG(RT_TIMING, 0);                                     // automatic T1.5 / T3.5
  WR_REG(RT_DE_TIMING, (DE_TAIL_TICKS << 8) | DE_LEAD_TICKS); // 1/16-bit units (tick16): 1 tick = 6.5 us at 9600 baud
  WR_REG(RT_STATUS, RT_ST_EV_OVERFLOW);                     // clear the sticky overflow
  WR_REG(RT_DROP_COUNT, 0);
  // CTRL.mode only counts at switch position 00 (applied mode = SNIFF there until Phase 6); at every other position it is ignored: write the applied mode
  WR_REG(RT_CTRL, RT_CTRL_RUN | RT_CTRL_MODE(mode) | (RT_ECHO_CHECK ? 0u : RT_CTRL_ECHO_OFF));
  rt_fmt_reset_stream(&fmt);
  diag_rebase();
  rt_diag.mode_changes++;
  rt_ad_init(&ad, &ops, 0, rt_ad_t35_us(BUS_BAUD, BUS_CHAR_BITS), RT_FORWARD_OWN);
  st_active = 0;
  pending_key = 0;
  prev_status = 0;
  tx_done_seen = fmt.tx_done;
  if (mode != MODE_ADAPTER) {
    char t[64]; unsigned n = 0;
    const char *a = "== mode "; while (*a) t[n++] = *a++;
    a = mode_name(mode); while (*a) t[n++] = *a++;
    a = mode == MODE_SNIFF ? " (key: ?) ==" : " (keys: ? T B L D, SW2 = T) =="; while (*a) t[n++] = *a++;
    t[n] = 0;
    con_line(t);
  }
}

// status edges: line_low_long (live), sticky / TX error flags
static void check_status(uint32_t st_reg) {
  uint32_t ch = st_reg ^ prev_status;
  if (cur_mode == MODE_ADAPTER) {                           // silent: count the flags (rt_diag) and keep the sticky overflow from latching forever
    if (st_reg & RT_ST_EV_OVERFLOW) { rt_diag.st_ev_overflow++; WR_REG(RT_STATUS, RT_ST_EV_OVERFLOW); }
    if (ch & st_reg & RT_ST_TX_OVERFLOW) rt_diag.st_tx_overflow++;
    if (ch & st_reg & RT_ST_TX_WR_REJ)   rt_diag.st_tx_wr_rejected++;
    if (ch & st_reg & RT_ST_TX_MODE_REJ) rt_diag.st_tx_mode_rejected++;
    prev_status = st_reg & ~RT_ST_EV_OVERFLOW;
    return;
  }
  if (ch & RT_ST_LINE_LOW) ts_note((st_reg & RT_ST_LINE_LOW) ? "WARN line_low_long asserted (RX low for t3.5 or more: A/B polarity, bias, cable)" : "line_low_long cleared");
  if (st_reg & RT_ST_EV_OVERFLOW) { ts_note("WARN ev_overflow (events were dropped)"); WR_REG(RT_STATUS, RT_ST_EV_OVERFLOW); st_reg &= ~RT_ST_EV_OVERFLOW; }
  if (ch & st_reg & RT_ST_TX_OVERFLOW) ts_note("WARN tx_overflow");
  if (ch & st_reg & RT_ST_TX_WR_REJ)   ts_note("WARN tx_wr_rejected");
  if (ch & st_reg & RT_ST_TX_MODE_REJ) ts_note("WARN tx_mode_rejected");
  prev_status = st_reg;
}

static void drain(void) {
  for (unsigned i = 0; i < 64u; i++) {
    uint32_t sr = RD_REG(RT_STATUS);
    check_status(sr);
    if (!(sr & RT_ST_EV_NONEMPTY)) break;
    uint32_t lo = RD_REG(RT_EVENT_LO);
    uint32_t hi = RD_REG(RT_EVENT_HI);                      // the HI read pops
    if (cur_mode == MODE_ADAPTER) { rt_ad_event(&ad, lo, hi); continue; }
    rt_fmt_event(&fmt, lo, hi);
    if (fmt.tx_done != tx_done_seen) { tx_done_seen = fmt.tx_done; if (st_active) rt_st_tx_done(&st, fmt.last_tx_done_bytes, fmt.last_tx_done_flags); }
  }
}

// bytes from the PC on UART0: ADAPTER = data, SNIFF / LOOPBACK = at most one key per pass (never transmitted)
static void service_uart_rx(void) {
  while (!UART_IsRxFifoEmpty(UART0)) {
    uint32_t d = UART0->DR;
    if (d & UART_DR_PE) rt_diag.uart_pe++;
    if (d & UART_DR_FE) rt_diag.uart_fe++;
    if (d & UART_DR_BE) rt_diag.uart_be++;
    if (d & UART_DR_OE) rt_diag.uart_oe++;
    if (cur_mode == MODE_ADAPTER) { rt_ad_pc_byte(&ad, (uint8_t)d, UTIL_GetUSec()); led_pulse(); }
    else pending_key = (int)(d & 0xFFu);
  }
}

// microsecond timer: the SDK's 1 ms tick made a nominal 20 ms wait end up to 1 ms early (measured 19.78 ms, docs/phase7a_plan.md)
static void pump(uint32_t ms) {
  uint32_t t0 = UTIL_GetUSec();
  do { drain(); con_service(); service_uart_rx(); led_update(); } while ((uint32_t)(UTIL_GetUSec() - t0) < ms * 1000u);
}

static void print_status(void) {
  uint32_t sr = RD_REG(RT_STATUS);
  note_u("STATUS switch=", RT_ST_SW_DB(sr), RT_ST_SW_DB(sr) == 3u ? " (11 SNIFF)" : RT_ST_SW_DB(sr) == 1u ? " (01 ADAPTER)" : RT_ST_SW_DB(sr) == 2u ? " (10 LOOPBACK)" : " (00 software control = SNIFF)");
  note_u("STATUS applied mode=", RT_ST_APPLIED(sr), cur_mode == MODE_SNIFF ? " SNIFF" : cur_mode == MODE_LOOPBACK ? " LOOPBACK" : " ?");
  note_u("STATUS mode pending=", (sr & RT_ST_PENDING) ? 1u : 0u, "");
  note_u("STATUS bus config: baud=", BUS_BAUD, " 8E1");
  note_u("STATUS echo_check=", RT_ECHO_CHECK, "");
  note_x("STATUS register=", sr);
  note_u("STATUS tx_state=", RT_ST_TX_STATE(sr), "");
  note_u("STATUS bus_idle=", (sr & RT_ST_BUS_IDLE) ? 1u : 0u, "");
  note_u("STATUS line_low_long=", (sr & RT_ST_LINE_LOW) ? 1u : 0u, "");
  note_u("STATUS drop_count=", RD_REG(RT_DROP_COUNT) & 0xFFFFu, "");
  note_u("STATUS frames=", fmt.frames, "");
  note_u("STATUS bad_crc=", fmt.bad_crc, "");
  note_u("STATUS overflow_events=", fmt.overflow_events, "");
  note_u("STATUS stream_errors=", fmt.stream_errors, "");
  note_u("STATUS console_dropped_lines=", con_dropped_lines, "");
  diag_sync();
  note_u("ADAPTER pc_bytes=", rt_diag.pc_bytes, "");
  note_u("ADAPTER pc_frames=", rt_diag.pc_frames, " (closed by silence)");
  note_u("ADAPTER frames_tx=", rt_diag.frames_tx, "");
  note_u("ADAPTER frames_dropped=", rt_diag.frames_dropped, "  <- PC frames lost in the one-frame queue");
  note_u("ADAPTER bytes_dropped=", rt_diag.bytes_dropped, "  <- bytes beyond 256 in a frame");
  note_u("ADAPTER tx_done=", rt_diag.tx_done, "");
  note_u("ADAPTER tx_done_bad=", rt_diag.tx_done_bad, "  <- TX_DONE with a flag (collision, echo_missing, aborted, backed_off)");
  note_u("ADAPTER bytes_to_pc=", rt_diag.bytes_to_pc, "");
  note_u("UART0 parity errors=", rt_diag.uart_pe, "");
  note_u("UART0 framing errors=", rt_diag.uart_fe, "");
  note_u("UART0 break errors=", rt_diag.uart_be, "");
  note_u("UART0 overrun errors=", rt_diag.uart_oe, "");
  note_u("ADAPTER tx_overflow=", rt_diag.st_tx_overflow, "");
  note_u("ADAPTER tx_wr_rejected=", rt_diag.st_tx_wr_rejected, "");
  note_u("ADAPTER tx_mode_rejected=", rt_diag.st_tx_mode_rejected, "");
  note_u("ADAPTER ev_overflow=", rt_diag.st_ev_overflow, "");
  note_u("mode changes=", rt_diag.mode_changes, "");
}

// ---- LOOPBACK self-test (key 'T' or SW2) ----------------------------------------------------------------------------------------------------------
// wait until the transmitter has reported TX_DONE (counted by the formatter) or 100 ms pass
static int send_frame(const uint8_t *p, unsigned n, int append_crc) {
  uint32_t done0 = fmt.tx_done, t0 = UTIL_GetMSec();
  while (RT_ST_TX_STATE(RD_REG(RT_STATUS)) != 0u && (uint32_t)(UTIL_GetMSec() - t0) < 100u) pump(0);
  WR_REG(RT_TX_CTRL, RT_TX_FLUSH);
  for (unsigned i = 0; i < n; i++) WR_REG(RT_TX_FIFO, p[i]);
  WR_REG(RT_TX_CTRL, RT_TX_SEND | (append_crc ? RT_TX_APPEND_CRC : 0u));
  t0 = UTIL_GetMSec();
  while (fmt.tx_done == done0 && (uint32_t)(UTIL_GetMSec() - t0) < 100u) pump(0);
  if (fmt.tx_done == done0) { ts_note("ERROR no TX_DONE within 100 ms"); return 0; }
  return 1;
}

static void run_selftest(void) {
  char res[200];
  uint32_t base_errors = fmt.stream_errors + fmt.overflow_events, base_drop = con_dropped_lines;
  con_line("SELFTEST start (LOOPBACK, 10 cycles: request, response after 20 ms, every 5th cycle a frame with a wrong CRC)");
  rt_st_begin(&st, SELFTEST_CYCLES);
  tx_done_seen = fmt.tx_done;
  st_active = 1;
  pump(30);
  for (uint32_t i = 0; i < SELFTEST_CYCLES; i++) {
    uint32_t c0 = UTIL_GetMSec();
    if (send_frame(RT_ST_REQ, sizeof RT_ST_REQ, 1)) {
      pump(RT_ST_RESPONSE_DELAY_MS);
      send_frame(RT_ST_RESP, sizeof RT_ST_RESP, 1);
      if (i % RT_ST_BAD_EVERY == RT_ST_BAD_EVERY - 1u) { pump(RT_ST_RESPONSE_DELAY_MS); send_frame(RT_ST_BAD, sizeof RT_ST_BAD, 0); }
    }
    uint32_t used = UTIL_GetMSec() - c0;
    pump(used < CYCLE_MS ? CYCLE_MS - used : 1u);
  }
  pump(30);
  st.extra_errors = (fmt.stream_errors + fmt.overflow_events - base_errors) + (con_dropped_lines - base_drop);
  st_active = 0;
  rt_st_result(&st, res, sizeof res);
  con_line(res);
}

// ---- service keys, LOOPBACK mode only --------------------------------------------------------------------------------------------------------------

// baud sweep of the DAP-Link COM port (key 'B', scripts/baud_sweep.ps1): 200 numbered lines per rate, announced at 115200
static void baud_sweep(void) {
  static const uint32_t bauds[] = { 230400, 460800, 921600, 1000000, 1500000, 2000000, 3000000 };
  con_line("BAUDSWEEP begin");
  for (unsigned i = 0; i < sizeof bauds / sizeof bauds[0]; i++) {
    uint32_t b = bauds[i];
    note_u("BAUDTEST ", b, " start");
    con_flush();
    UTIL_IdleMs(600);                                       // the PC re-opens the port at b
    uart0_set_baud(b);
    for (unsigned seq = 0; seq < 200u; seq++) {
      char t[96]; unsigned n = 0;
      t[n++] = 'B'; t[n++] = 'T'; t[n++] = ' ';
      for (int k = 3; k >= 0; k--) t[n++] = (char)('0' + (seq / (k == 3 ? 1000u : k == 2 ? 100u : k == 1 ? 10u : 1u)) % 10u);
      t[n++] = ' ';
      for (unsigned k = 0; k < 64u; k++) t[n++] = (char)('A' + ((seq + k) % 26u));
      t[n] = 0;
      con_line(t);
      con_flush();
    }
    UTIL_IdleMs(100);
    uart0_set_baud(115200);
    UTIL_IdleMs(600);                                       // the PC returns to 115200
    note_u("BAUDTEST ", b, " end");
    con_flush();
  }
  con_line("BAUDSWEEP done");
}

// DAP-Link COM bridge check (key 'D', Phase 7b step 1, docs/phase7b_dlcheck.md, scripts/dlcheck.ps1): does the PC-side COM format (parity) reach UART0, and does the bridge keep a PC
// write contiguous? UART0 runs 9600 8E1 during the check. Frames are separated by >= 30 ms of silence; every byte is timestamped (µs) when it is read from the RX FIFO.
// A 1-byte frame 'P' makes the firmware send a 256-byte pattern twice (bus -> PC direction at 8E1), 'Q' ends the check; the table is printed at 115200 8N1 afterwards.
#define DL_MAX_FRAMES 128u
typedef struct { uint16_t n, pe, fe, be, oe, gap2, gap4, first_big; uint32_t maxgap; } dl_rec_t;
static dl_rec_t dl_rec[DL_MAX_FRAMES];

static void dlcheck(void) {
  unsigned nrec = 0;
  con_line("DLCHECK start fmt=8E1 baud=9600");
  con_flush();
  UTIL_IdleMs(700);                                         // the PC re-opens the port at 9600
  uart0_set_format(9600, LCR_8E1);
  while (!UART_IsRxFifoEmpty(UART0)) (void)UART0->DR;
  UART_ClearErrors(UART0);
  uint32_t t_end = UTIL_GetUSec() + 60u * 1000000u;          // overall limit 60 s
  int quit = 0;
  while (!quit && (int32_t)(t_end - UTIL_GetUSec()) > 0) {
    dl_rec_t r = {0};
    uint32_t last = 0;
    uint8_t first_byte = 0;
    int got = 0;
    for (;;) {                                               // one frame: until 30 ms of silence after the last byte
      if (!UART_IsRxFifoEmpty(UART0)) {
        uint32_t now = UTIL_GetUSec();
        uint32_t d = UART0->DR;
        if (d & UART_DR_PE) r.pe++;
        if (d & UART_DR_FE) r.fe++;
        if (d & UART_DR_BE) r.be++;
        if (d & UART_DR_OE) r.oe++;
        if (got) {
          uint32_t gap = now - last;
          if (gap > r.maxgap) r.maxgap = gap;
          if (gap > 2000u) { r.gap2++; if (!r.first_big) r.first_big = r.n; }
          if (gap > 4000u) r.gap4++;
        } else first_byte = (uint8_t)d;
        got = 1; last = now; r.n++;
      } else if (got && (uint32_t)(UTIL_GetUSec() - last) > 30000u) break;
      else if (!got && (int32_t)(t_end - UTIL_GetUSec()) <= 0) break;
    }
    if (!got) break;
    if (r.n == 1 && first_byte == 'Q') { quit = 1; break; }
    if (r.n == 1 && first_byte == 'P') {
      for (unsigned rep = 0; rep < 2u; rep++) for (unsigned i = 0; i < 256u; i++) UART_SendCh(UART0, (unsigned char)i);
      while (UART_IsTxBusy(UART0)) {}
      continue;
    }
    if (nrec < DL_MAX_FRAMES) dl_rec[nrec++] = r;
  }
  UTIL_IdleMs(300);
  uart0_set_format(115200, LCR_8N1);
  UTIL_IdleMs(1500);                                         // the PC returns to 115200 8N1
  for (unsigned i = 0; i < nrec; i++) {
    char t[120];
    unsigned n = 0;
    const char *lab = "DL ";
    while (*lab) t[n++] = *lab++;
    uint32_t v[9] = { i, dl_rec[i].n, dl_rec[i].pe, dl_rec[i].fe, dl_rec[i].be, dl_rec[i].oe, dl_rec[i].maxgap, dl_rec[i].gap2, dl_rec[i].gap4 };
    for (unsigned k = 0; k < 9; k++) {
      char d[12]; unsigned nd = 0; uint32_t x = v[k];
      do { d[nd++] = (char)('0' + x % 10u); x /= 10u; } while (x);
      while (nd) t[n++] = d[--nd];
      t[n++] = ' ';
    }
    t[n] = 0;
    con_line(t);
    con_flush();
  }
  con_line("DLCHECK done");
  con_flush();
}

// LED polarity / order check (key 'L'): 11 steps of 3 s, the pin levels of PIN_25..PIN_28 are printed for every step (raw pin levels, not the logical mode / frame indication)
static void led_test(void) {
  static const uint8_t steps[] = { 0x0, 0x1, 0x2, 0x4, 0x8, 0xF, 0xE, 0xD, 0xB, 0x7, 0x0 };
  con_line("LEDTEST start: 3 s per step; pins PIN_25 PIN_26 PIN_27 PIN_28 (H = pin driven high)");
  for (unsigned i = 0; i < sizeof steps; i++) {
    uint8_t v = steps[i];
    WR_REG(RT_LED, v);
    char t[80]; unsigned n = 0;
    const char *a = "LEDTEST step ";
    while (*a) t[n++] = *a++;
    t[n++] = (char)('0' + i / 10); t[n++] = (char)('0' + i % 10);
    t[n++] = ':';
    for (unsigned k = 0; k < 4; k++) { t[n++] = ' '; t[n++] = 'P'; t[n++] = 'I'; t[n++] = 'N'; t[n++] = '_'; t[n++] = '2'; t[n++] = (char)('5' + k); t[n++] = '='; t[n++] = (v >> k) & 1u ? 'H' : 'L'; }
    t[n] = 0;
    con_line(t);
    uint32_t t0 = UTIL_GetUSec();
    while ((uint32_t)(UTIL_GetUSec() - t0) < 3000000u) { drain(); con_service(); service_uart_rx(); }       // no led_update(): the pins show the test pattern
  }
  con_line("LEDTEST done (all pins low)");
  led_shadow = 0xFF;                                         // the logical indication takes over again
}

int main(void) {
  board_init();                                              // clocks, console UART0 at 115200 (LOGGER_UART)
  rt_fmt_init(&fmt, emit_cb, 0);
  fmt.on_frame = on_frame;
  UTIL_IdleMs(40);                                           // the mode switches are debounced for 20 ms after the FPGA starts
  led_write(0);

  uint32_t sr = RD_REG(RT_STATUS);
  int mode = (int)RT_ST_APPLIED(sr);
  if (mode > MODE_LOOPBACK) mode = MODE_SNIFF;
  uint32_t ver = RD_REG(RT_VERSION), clk = RD_REG(RT_CLK_HZ);
  enter_mode(mode);
  if (mode != MODE_ADAPTER) {                                // ADAPTER is silent
    con_line("RTUtap AG32 firmware (Phase 7b): converter / monitor, nothing starts by itself");
    note_u("DEVICE_ID=", SYS->DEVICE_ID, "");
    note_u("SYSCLK=", SYS_GetSysClkFreq(), " Hz");
    note_u("VERSION=", ver, ver == 0x00010001u ? " OK" : " MISMATCH");
    note_u("CLK_HZ=", clk, clk == CORE_CLK_HZ ? " OK" : " MISMATCH");
    note_u("switch (PIN_22:PIN_21)=", RT_ST_SW_DB(sr), " (11 SNIFF, 01 ADAPTER, 10 LOOPBACK, 00 = SNIFF for now)");
  }

  int cand = mode, btn_raw = 0, btn_state = 0;
  uint32_t cand_t = UTIL_GetUSec(), btn_t = cand_t;
  for (;;) {
    drain();
    service_uart_rx();
    uint32_t now = UTIL_GetUSec();                           // AFTER the bytes were stamped (rt_ad_poll also tolerates an older value)
    if (cur_mode == MODE_ADAPTER) {
      uint32_t dropped = ad.frames_dropped + ad.bytes_dropped;
      rt_ad_poll(&ad, now);
      if (ad.frames_dropped + ad.bytes_dropped != dropped) drop_led_until = now + 300000u;
      diag_sync();
    }
    rt_diag.loops++;
    con_service();
    led_update();

    sr = RD_REG(RT_STATUS);
    int applied = (int)RT_ST_APPLIED(sr);
    if (applied > MODE_LOOPBACK) applied = MODE_SNIFF;
    if (applied != cur_mode) {                               // follow the switches once the applied mode has been stable for 50 ms
      if (applied != cand) { cand = applied; cand_t = now; }
      else if ((uint32_t)(now - cand_t) >= 50000u) enter_mode(applied);
    } else cand = applied;

    int raw = (sr & RT_ST_BTN) ? 1 : 0;                      // SW2, debounced 30 ms; a press in LOOPBACK = key 'T'
    if (raw != btn_raw) { btn_raw = raw; btn_t = now; }
    else if (raw != btn_state && (uint32_t)(now - btn_t) >= 30000u) { btn_state = raw; if (raw && cur_mode == MODE_LOOPBACK) pending_key = 'T'; }

    if (pending_key && cur_mode != MODE_ADAPTER) {
      int k = pending_key;
      pending_key = 0;
      if (k == '?') print_status();
      else if (cur_mode == MODE_LOOPBACK) {
        if (k == 'T' || k == 't') run_selftest();
        else if (k == 'B') baud_sweep();
        else if (k == 'L') led_test();
        else if (k == 'D') dlcheck();
      }
    }
    if (con_dropped_lines != con_dropped_reported && cur_mode != MODE_ADAPTER) { note_u("WARN console dropped lines=", con_dropped_lines, ""); con_dropped_reported = con_dropped_lines; }
  }
}
