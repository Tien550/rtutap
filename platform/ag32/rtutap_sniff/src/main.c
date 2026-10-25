// Phase 7a on-board self-test (docs/phase7a_plan.md): RTUtap core in SNIFF / LOOPBACK, one text line per frame on UART0 (COM17, 115200).
// No bus transceiver is needed: in LOOPBACK the transmitter's TXD feeds the receiver inside the FPGA; DE stays 0 (CTRL.mode != ADAPTER).
//
// Phases (repeat forever): SNIFF 6 s (PIN_25 idle, expects no frame; a jumper PIN_25 -> GND shows line_low_long) then LOOPBACK 20 s of cycles:
//   request 01 03 00 00 00 01 (+CRC 84 0A) -> TX_DONE -> 20 ms -> response 01 03 02 12 34 (+CRC) -> every 5th cycle 20 ms -> bad-CRC frame.
// Keys on UART0 RX: 'B' = baud sweep of the DAP-Link COM port (docs/hw_test.md), 'S' = status line.
#include "board.h"
#include "rtutap_regs.h"
#include "rtutap_fmt.h"

#define BUS_BAUD        9600u
#define CORE_CLK_HZ     100000000u
#define SNIFF_PHASE_MS  6000u
#define LOOP_PHASE_MS   20000u
#define CYCLE_MS        200u
#define RESP_DELAY_MS   20u
#define BAD_EVERY       5u
#define STATUS_EVERY_MS 10000u

// ---- console: non-blocking ring buffer in front of UART0, so the 20 ms schedule is not held up by printing --------------------------------------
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

static void con_line(const char *s) {
  unsigned n = 0;
  while (s[n]) n++;
  if (con_free() < n + 2u) { con_dropped_lines++; return; }
  for (unsigned i = 0; i < n; i++) { con_buf[con_head] = s[i]; con_head = (con_head + 1u) & (CON_SIZE - 1u); }
  con_buf[con_head] = '\r'; con_head = (con_head + 1u) & (CON_SIZE - 1u);
  con_buf[con_head] = '\n'; con_head = (con_head + 1u) & (CON_SIZE - 1u);
}

static void con_flush(void) { while (con_head != con_tail) con_service(); while (UART_IsTxBusy(UART0)) {} }

static void emit_cb(const char *line, void *ctx) { (void)ctx; con_line(line); }

// formatted notes without printf: "text" + decimal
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

// ---- RTUtap -----------------------------------------------------------------------------------------------------------------------------------
static rt_fmt_t fmt;
static uint32_t prev_status;
static int line_low_seen;

static uint32_t baud_inc_for(uint32_t baud) {
  return (uint32_t)((((uint64_t)16u * baud << 32) + CORE_CLK_HZ / 2u) / CORE_CLK_HZ);
}

static void rt_start(unsigned mode) {
  WR_REG(RT_CTRL, 0);                                       // run = 0: everything except the register block in reset
  WR_REG(RT_BAUD_CFG, baud_inc_for(BUS_BAUD));
  WR_REG(RT_LINE_CFG, 1u);                                  // 8E1
  WR_REG(RT_TIMING, 0);                                     // automatic T1.5 / T3.5
  WR_REG(RT_DE_TIMING, 0x1010u);                            // lead / tail = 1 bit (not used: DE stays 0 outside ADAPTER)
  WR_REG(RT_STATUS, RT_ST_EV_OVERFLOW);                     // clear the sticky overflow
  WR_REG(RT_DROP_COUNT, 0);
  WR_REG(RT_CTRL, RT_CTRL_RUN | RT_CTRL_MODE(mode));       // interrupts stay disabled: the firmware polls
  rt_fmt_reset_stream(&fmt);
  prev_status = 0;
}

static void ts_note(const char *text) {
  uint32_t lo = RD_REG(RT_TS_LO), hi = RD_REG(RT_TS_HI) & 0xFFu;
  rt_fmt_note(&fmt, ((uint64_t)hi << 32) | lo, text);
}

// status edges: line_low_long (live), sticky/TX error flags
static void check_status(uint32_t st) {
  uint32_t ch = st ^ prev_status;
  if (ch & RT_ST_LINE_LOW) { ts_note((st & RT_ST_LINE_LOW) ? "line_low_long ASSERTED" : "line_low_long CLEARED"); if (st & RT_ST_LINE_LOW) line_low_seen = 1; }
  if (st & RT_ST_EV_OVERFLOW) { ts_note("STATUS ev_overflow"); WR_REG(RT_STATUS, RT_ST_EV_OVERFLOW); st &= ~RT_ST_EV_OVERFLOW; }
  if (ch & st & RT_ST_TX_OVERFLOW) ts_note("STATUS tx_overflow");
  if (ch & st & RT_ST_TX_WR_REJ)   ts_note("STATUS tx_wr_rejected");
  if (ch & st & RT_ST_TX_MODE_REJ) ts_note("STATUS tx_mode_rejected");
  prev_status = st;
}

static void drain(void) {
  for (unsigned i = 0; i < 64u; i++) {
    uint32_t st = RD_REG(RT_STATUS);
    check_status(st);
    if (!(st & RT_ST_EV_NONEMPTY)) break;
    uint32_t lo = RD_REG(RT_EVENT_LO);
    uint32_t hi = RD_REG(RT_EVENT_HI);                      // the HI read pops
    rt_fmt_event(&fmt, lo, hi);
  }
}

static int key_pending;
static void poll_key(void) {
  if (!UART_IsRxFifoEmpty(UART0)) key_pending = UART_ReceiveData(UART0);
}

// microsecond timer: the SDK's 1 ms tick made a nominal 20 ms wait end up to 1 ms early (measured 19.78 ms, docs/phase7a_plan.md)
static void pump(uint32_t ms) {
  uint32_t t0 = UTIL_GetUSec();
  do { drain(); con_service(); poll_key(); } while ((uint32_t)(UTIL_GetUSec() - t0) < ms * 1000u);
}

// wait until the transmitter has reported TX_DONE (counted by the formatter) or 100 ms pass
static int send_frame(const uint8_t *p, unsigned n, int append_crc) {
  uint32_t done0 = fmt.tx_done, t0 = UTIL_GetMSec();
  while (RT_ST_TX_STATE(RD_REG(RT_STATUS)) != 0u && (uint32_t)(UTIL_GetMSec() - t0) < 100u) { drain(); con_service(); }
  for (unsigned i = 0; i < n; i++) WR_REG(RT_TX_FIFO, p[i]);
  WR_REG(RT_TX_CTRL, RT_TX_SEND | (append_crc ? RT_TX_APPEND_CRC : 0u));
  t0 = UTIL_GetMSec();
  while (fmt.tx_done == done0 && (uint32_t)(UTIL_GetMSec() - t0) < 100u) { drain(); con_service(); }
  if (fmt.tx_done == done0) { ts_note("ERROR no TX_DONE within 100 ms"); return 0; }
  return 1;
}

static const uint8_t REQ[]  = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01 };
static const uint8_t RESP[] = { 0x01, 0x03, 0x02, 0x12, 0x34 };
static const uint8_t BAD[]  = { 0x01, 0x03, 0x02, 0x12, 0x34, 0xDE, 0xAD };   // wrong CRC on purpose, sent without append

static void status_line(void) {
  note_u("STATUS frames=", fmt.frames, "");
  note_u("STATUS bad_crc=", fmt.bad_crc, "");
  note_u("STATUS tx_frames=", fmt.tx_frames, "");
  note_u("STATUS tx_done=", fmt.tx_done, "");
  note_u("STATUS overflow_events=", fmt.overflow_events, "");
  note_u("STATUS lost_events=", fmt.lost_events, "");
  note_u("STATUS stream_errors=", fmt.stream_errors, "");
  note_u("STATUS orphan_bytes=", fmt.orphan_bytes, "");
  note_u("STATUS drop_count=", RD_REG(RT_DROP_COUNT) & 0xFFFFu, "");
  note_u("STATUS console_dropped_lines=", con_dropped_lines, "");
}

// UART_SetBaudRate only writes IBRD / FBRD; as on the PL011 the divisor takes effect with a write to LCR_H (the sweep found this on the first run: no change of baud without it)
static void uart0_set_baud(uint32_t baud) {
  UART_SetBaudRate(UART0, (UART_BaudRateTypeDef)baud);
  UART0->LCR_H = UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_NONE | UART_LCR_FIFO_16;
}

// ---- baud sweep of the DAP-Link COM port (key 'B') -------------------------------------------------------------------------------------------------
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


// ---- DAP-Link COM bridge check (key 'D', Phase 7b step 1, docs/phase7b_plan.md): does the PC-side COM format (parity) reach UART0, and does the bridge keep a PC write
// contiguous? UART0 runs 9600 8E1 during the check. Frames are separated by >= 30 ms of silence; every byte is timestamped (µs) when it is read from the RX FIFO.
// A 1-byte frame 'P' makes the firmware send a 256-byte pattern twice (bus -> PC direction at 8E1), 'Q' ends the check; the table is printed at 115200 8N1 afterwards.
#define DL_MAX_FRAMES 128u
typedef struct { uint16_t n, pe, fe, be, oe, gap2, gap4, first_big; uint32_t maxgap; } dl_rec_t;
static dl_rec_t dl_rec[DL_MAX_FRAMES];

static void uart0_set_format(uint32_t baud, uint32_t lcr) {
  UART_SetBaudRate(UART0, (UART_BaudRateTypeDef)baud);
  UART0->LCR_H = lcr;
}

static void dlcheck(void) {
  const uint32_t LCR_8E1 = UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_EVEN | UART_LCR_FIFO_16;
  const uint32_t LCR_8N1 = UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_NONE | UART_LCR_FIFO_16;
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

int main(void) {
  board_init();                                             // clocks, console UART0 at 115200 (LOGGER_UART)
  rt_fmt_init(&fmt, emit_cb, 0);

  uint32_t ver = RD_REG(RT_VERSION), clk = RD_REG(RT_CLK_HZ);
  con_line("RTUtap Phase 7a self-test (AG32, LOOPBACK/SNIFF, DE must stay low)");
  note_u("DEVICE_ID=", SYS->DEVICE_ID, "");
  note_u("SYSCLK=", SYS_GetSysClkFreq(), " Hz");
  note_u("VERSION=", ver, ver == 0x00010001u ? " OK" : " MISMATCH");
  note_u("CLK_HZ=", clk, clk == CORE_CLK_HZ ? " OK" : " MISMATCH");
  con_flush();

  uint32_t last_status = UTIL_GetMSec();
  uint32_t cycle_no = 0;
  for (;;) {
    // ---- SNIFF phase: RX pin only; nothing is transmitted, no frame is expected ----
    rt_start(RT_MODE_SNIFF);
    con_line("== phase SNIFF (PIN_25 idle: no frame expected; jumper to GND -> line_low_long) ==");
    uint32_t t0 = UTIL_GetMSec();
    while ((uint32_t)(UTIL_GetMSec() - t0) < SNIFF_PHASE_MS) { pump(10); if (key_pending) break; }

    // ---- LOOPBACK phase ----
    if (!key_pending) {
      rt_start(RT_MODE_LOOPBACK);
      con_line("== phase LOOPBACK (9600 8E1, request / response / every 5th cycle a bad-CRC frame) ==");
      pump(30);                                             // cold-start silence (t3.5) before the first send
      t0 = UTIL_GetMSec();
      for (uint32_t i = 0; (uint32_t)(UTIL_GetMSec() - t0) < LOOP_PHASE_MS && !key_pending; i++, cycle_no++) {
        uint32_t c0 = UTIL_GetMSec();
        if (send_frame(REQ, sizeof REQ, 1)) {
          pump(RESP_DELAY_MS);
          send_frame(RESP, sizeof RESP, 1);
          if (i % BAD_EVERY == BAD_EVERY - 1u) { pump(RESP_DELAY_MS); send_frame(BAD, sizeof BAD, 0); }
        }
        uint32_t used = UTIL_GetMSec() - c0;
        pump(used < CYCLE_MS ? CYCLE_MS - used : 1u);
      }
      pump(30);
    }

    if ((uint32_t)(UTIL_GetMSec() - last_status) >= STATUS_EVERY_MS || key_pending) { status_line(); last_status = UTIL_GetMSec(); }
    if (con_dropped_lines != con_dropped_reported) { note_u("NOTE console dropped lines=", con_dropped_lines, ""); con_dropped_reported = con_dropped_lines; }
    if (key_pending) {
      int k = key_pending; key_pending = 0;
      if (k == 'B' || k == 'b') baud_sweep();
      else if (k == 'D') dlcheck();
    }
  }
}
