// RTUtap on the AG32 (Phase 7c, docs/phase7c_usb_plan.md; Phase 7b: docs/phase7b_plan.md): the firmware behaves like a converter and starts nothing by itself.
//
//   The mode is chosen by the hardware switches PIN_22:PIN_21 (FPGA, docs/mode_ctrl.md); this firmware only follows the applied mode (STATUS[24:23]).
//   DATA PORT (RT_LINK_USB = 1, default): the USB CDC on the board's USB1 connector (TinyUSB, rtutap_usb_link.c). UART0 / COM17 (DAP-Link) is the DEBUG LOG: a mirror of every text line,
//   plus, new, the ADAPTER diagnostics (line coding events, counters); its RX bytes are service keys in every mode. RT_LINK_USB = 0 (-DRT_LINK_USB=0): the Phase 7b behaviour, UART0 is the data port.
//     SNIFF    text monitor (115200 8N1 irrelevant on USB): one line per frame "[t] len=N CRC=OK|BAD  <bytes>" (+ rsp= for request/response pairs), WARN lines.
//              Bytes from the PC are never transmitted: a key ('?' status) or the command `@CFG <baud> <N|E|O> <1|2>` (bus configuration, answered by "CFG OK ..." / "CFG ERR ...").
//     ADAPTER  transparent converter: PC frames -> TX FIFO -> bus without append_crc; bus bytes that are not our own echo -> raw to the PC. No text on the data port.
//              USB: a frame is one application write, it ends after 3 ms without a new byte (rtutap_usb.c); the bus configuration is the host's SET_LINE_CODING (8N/E/O, 1/2 stop, 1200-115200;
//              anything else is refused visibly: no transmission, LED blinks, UART0 log). UART0 link: a frame ends after UART0 silence >= t3.5. echo_check is OFF (RT_ECHO_CHECK=1 turns it on).
//     LOOPBACK idle; 'T' (or a press of SW2) runs the self-test (needs the default bus config 9600 8E1) and prints "SELFTEST PASS|FAIL ..."; '?' status; service keys 'L' (LED test),
//              and with the UART0 link 'B' (baud sweep), 'D' (DAP-Link check).
//   Switch position 00 (software control) behaves as SNIFF until the Phase 6 PC protocol exists.
//   LEDs (PIN_25..28): one per applied mode + a frame/activity LED. SW2 (PIN_29) is only read.
#include "board.h"
#include "rtutap_regs.h"
#include "rtutap_fmt.h"
#include "rtutap_adapter.h"
#include "rtutap_selftest.h"
#include "rtutap_usb_link.h"

#define CORE_CLK_HZ     100000000u
#define SELFTEST_CYCLES 10u
#define CYCLE_MS        200u
// DE_TIMING is in tick16 = 1/16 bit units (docs/registers.md). The Phase 7a/7b-WIP value 0x1010 meant 16 ticks = a whole bit (104 us at 9600 baud) before and after the frame: wrong,
// an RS-485 driver needs microseconds. 1 tick = 6.5 us at 9600 baud, 0.54 us at 115200.
#define DE_LEAD_TICKS   (rt_de_lead_ticks(bus_cfg.baud))   // 1 at 9600 baud; grows with the baud rate, rule in rtutap_adapter.c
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
static rt_buscfg_t bus_cfg = RT_BUSCFG_DEFAULT;     // the bus configuration: 9600 8E1 at boot; ADAPTER follows the host's line coding, SNIFF / LOOPBACK the `@CFG` command (USB link)
static int lc_rejected;                             // ADAPTER (USB link): the host asked for a line coding the bus cannot do -> no transmission, LED blinks
static const char *bus_src = "boot default";           // where the current bus configuration came from (shown in the banner so a stale one is obvious)

// ---- diagnostics ----------------------------------------------------------------------------------------------------------------------------------
// Counters of the ADAPTER (the mode prints nothing on the data port): totals over all mode changes, readable (a) with the key '?' (UART0 log, or the data port in the text modes) and
// (b) from the running board through the debugger without touching the switches (scripts/read_diag.ps1 reads `rt_diag`). New fields are only ever appended.
typedef struct {
  uint32_t magic;                                          // 0x44494147 'DIAG'
  uint32_t pc_bytes, pc_frames, frames_tx, frames_dropped, bytes_dropped, tx_done, tx_done_bad, last_tx_done_flags, bytes_to_pc;
  uint32_t uart_pe, uart_fe, uart_be, uart_oe;             // UART0 receive errors (flags of the DR word), whole run
  uint32_t st_tx_overflow, st_tx_wr_rejected, st_tx_mode_rejected, st_ev_overflow;   // STATUS flags seen in ADAPTER
  uint32_t mode_changes, loops;
  uint32_t lc_changes, lc_rejected_events, usb_refused_bytes, uf_frames, uf_stalls, uf_discarded_frames, usb_mounts, usb_umounts, usb_opens, console_dropped, cfg_changes, log_dropped;   // Phase 7c
} rt_diag_t;
volatile rt_diag_t rt_diag = { 0x44494147u };
static rt_diag_t diag_base;                                // totals of the earlier ADAPTER runs (rt_ad_init clears the live counters)

// ---- console: non-blocking ring buffer in front of the data port (text lines in SNIFF / LOOPBACK, raw bytes in ADAPTER) ---------------------------------
#define CON_SIZE 8192u
static char con_buf[CON_SIZE];
static unsigned con_head, con_tail;                 // head = write, tail = read
static uint32_t con_dropped_lines, con_dropped_reported;

static unsigned con_free(void) { return CON_SIZE - 1u - ((con_head - con_tail) & (CON_SIZE - 1u)); }

#if RT_LINK_USB
// UART0 = debug log: its own ring, text only, never blocks the loop
#define LOG_SIZE 4096u
static char log_buf[LOG_SIZE];
static unsigned log_head, log_tail;

static void log_service(void) {
  while (log_head != log_tail && !UART_IsTxFifoFull(UART0)) {
    UART_TransmitData(UART0, (uint8_t)log_buf[log_tail]);
    log_tail = (log_tail + 1u) & (LOG_SIZE - 1u);
  }
}

static void log_line(const char *s) {
  unsigned n = 0;
  while (s[n]) n++;
  if (LOG_SIZE - 1u - ((log_head - log_tail) & (LOG_SIZE - 1u)) < n + 2u) { rt_diag.log_dropped++; return; }
  for (unsigned i = 0; i < n; i++) { log_buf[log_head] = s[i]; log_head = (log_head + 1u) & (LOG_SIZE - 1u); }
  log_buf[log_head] = '\r'; log_head = (log_head + 1u) & (LOG_SIZE - 1u);
  log_buf[log_head] = '\n'; log_head = (log_head + 1u) & (LOG_SIZE - 1u);
}

static void con_service(void) {
  log_service();
  if (con_head == con_tail) return;
  if (!(cur_mode == MODE_ADAPTER ? rt_usb_mounted() : rt_usb_open())) {      // nobody is listening: do not keep stale data for the next host
    rt_diag.console_dropped += (con_head - con_tail) & (CON_SIZE - 1u);
    con_head = con_tail;
    return;
  }
  unsigned room = rt_usb_tx_free();
  while (con_head != con_tail && room) {
    unsigned n = (con_head > con_tail ? con_head : CON_SIZE) - con_tail;     // contiguous part
    if (n > room) n = room;
    unsigned w = rt_usb_tx_write((const uint8_t *)&con_buf[con_tail], n);
    if (!w) break;
    con_tail = (con_tail + w) & (CON_SIZE - 1u);
    room -= w;
  }
  rt_usb_tx_flush();
}
#else
static void con_service(void) {
  while (con_head != con_tail && !UART_IsTxFifoFull(UART0)) {
    UART_TransmitData(UART0, (uint8_t)con_buf[con_tail]);
    con_tail = (con_tail + 1u) & (CON_SIZE - 1u);
  }
}
#endif

static void con_put_raw(uint8_t b) {
  if (con_free() < 1u) { con_dropped_lines++; return; }
  con_buf[con_head] = (char)b;
  con_head = (con_head + 1u) & (CON_SIZE - 1u);
}

// a line of text for the user: the data port in SNIFF / LOOPBACK; the UART0 log mirrors it (USB link), in ADAPTER it only goes to the log (USB link) or nowhere (UART0 link: the stream belongs to the PC application)
static void con_line(const char *s) {
  unsigned n = 0;
#if RT_LINK_USB
  log_line(s);
#endif
  if (cur_mode == MODE_ADAPTER) return;
  while (s[n]) n++;
  if (con_free() < n + 2u) { con_dropped_lines++; return; }
  for (unsigned i = 0; i < n; i++) { con_buf[con_head] = s[i]; con_head = (con_head + 1u) & (CON_SIZE - 1u); }
  con_put_raw('\r');
  con_put_raw('\n');
}

#if !RT_LINK_USB
static void con_flush(void) { while (con_head != con_tail) con_service(); while (UART_IsTxBusy(UART0)) {} }
#endif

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

#if RT_LINK_USB
static void note_s(const char *a, const char *b) {
  char t[120]; unsigned n = 0, k;
  for (k = 0; a[k] && n < 60; k++) t[n++] = a[k];
  for (k = 0; b[k] && n < 118; k++) t[n++] = b[k];
  t[n] = 0;
  con_line(t);
}
#endif

static unsigned put_u(char *t, unsigned n, uint32_t v) {
  char d[12]; unsigned nd = 0;
  do { d[nd++] = (char)('0' + v % 10u); v /= 10u; } while (v);
  while (nd) t[n++] = d[--nd];
  return n;
}

// "9600 8E1"
static unsigned put_bus(char *t, unsigned n, const rt_buscfg_t *c) {
  n = put_u(t, n, c->baud);
  t[n++] = ' '; t[n++] = '8'; t[n++] = c->parity == 1u ? 'E' : c->parity == 2u ? 'O' : 'N'; t[n++] = (char)('0' + c->stop);
  return n;
}

// ---- UART0 format -------------------------------------------------------------------------------------------------------------------------------
#define LCR_8N1 (UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_NONE | UART_LCR_FIFO_16)
#define LCR_8E1 (UART_LCR_DATABITS_8 | UART_LCR_STOPBITS_1 | UART_LCR_PARITY_EVEN | UART_LCR_FIFO_16)

// UART_SetBaudRate only writes IBRD / FBRD; as on the PL011 the divisor takes effect with a write to LCR_H (found by the first baud sweep, docs/phase7a_plan.md)
static void uart0_set_format(uint32_t baud, uint32_t lcr) {
  UART_SetBaudRate(UART0, (UART_BaudRateTypeDef)baud);
  UART0->LCR_H = lcr;
}
#if !RT_LINK_USB
static void uart0_set_baud(uint32_t baud) { uart0_set_format(baud, LCR_8N1); }
#endif

// ---- LEDs -----------------------------------------------------------------------------------------------------------------------------------------
static uint8_t led_shadow = 0xFF;
static uint32_t led_frame_until, drop_led_until;
static int led_frame_on;
// Self-test verdict on the LEDs (field triage without a PC, rtutap_selftest.h): the verdict comes ONLY from rt_st_result() via rt_vd_from_result().
// PASS = all four LEDs blink together 3 times, FAIL = all four blink once (400 ms on / 400 ms off each); then the mode display resumes.
static int vd_state;                                       // RT_VD_NONE / PASS / FAIL
static uint32_t vd_t0;

static void led_write(uint8_t lit) {
  uint8_t pins = LED_ACTIVE_HIGH ? (uint8_t)(lit & 0xFu) : (uint8_t)(~lit & 0xFu);
  if (pins != led_shadow) { led_shadow = pins; WR_REG(RT_LED, pins); }
}
static void led_pulse(void) { led_frame_until = UTIL_GetUSec() + 40000u; led_frame_on = 1; }
static void led_update(void) {
  uint8_t lit = 0;
  uint32_t now = UTIL_GetUSec();
  if (led_frame_on && (int32_t)(now - led_frame_until) >= 0) led_frame_on = 0;
  if (cur_mode == MODE_SNIFF) lit |= 1u << LED_BIT_SNIFF;
  else if (cur_mode == MODE_ADAPTER) {
    if (lc_rejected) { if ((now / 100000u) & 1u) lit |= 1u << LED_BIT_ADAPTER; }      // refused line coding: blinks at 5 Hz
    else if ((int32_t)(now - drop_led_until) >= 0) lit |= 1u << LED_BIT_ADAPTER;       // dark for 300 ms after a dropped PC frame / byte
  }
  else if (cur_mode == MODE_LOOPBACK) lit |= 1u << LED_BIT_LOOPBACK;
  if (led_frame_on) lit |= 1u << LED_BIT_FRAME;
  if (vd_state != RT_VD_NONE) { uint8_t o; if (rt_vd_pattern(vd_state, now - vd_t0, &o)) lit = o; else vd_state = RT_VD_NONE; }     // the blink replaces the mode display while it runs
  led_write(lit);
}

// ---- RTUtap -----------------------------------------------------------------------------------------------------------------------------------
static rt_fmt_t fmt;
static rt_adapter_t ad;
static rt_selftest_t st;
static int st_active;
static uint32_t prev_status, tx_done_seen;
static int pending_key;

#if RT_LINK_USB
static rt_uf_t uf;                                         // ADAPTER: frames from the USB byte stream
static rt_cmd_t cmdp;                                      // SNIFF / LOOPBACK: keys and `@CFG` lines from the USB byte stream
static rt_buscfg_t cfg_req;                                // an accepted `@CFG`, applied by the main loop
static int cfg_req_pending;
static int lc_host_valid;                                  // a SET_LINE_CODING arrived since the host connected
static uint32_t lc_host_rate;
static uint8_t lc_host_stop, lc_host_par, lc_host_bits;
#endif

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
#if RT_LINK_USB
  rt_diag.uf_frames = uf.frames;
  rt_diag.uf_stalls = uf.stalls;
  rt_diag.uf_discarded_frames = uf.discarded_frames;
  rt_diag.usb_mounts = rt_usb_stats.mounts;
#endif
}
static void diag_rebase(void) {                            // before rt_ad_init
  diag_sync();
  diag_base.pc_bytes = rt_diag.pc_bytes; diag_base.pc_frames = rt_diag.pc_frames; diag_base.frames_tx = rt_diag.frames_tx;
  diag_base.frames_dropped = rt_diag.frames_dropped; diag_base.bytes_dropped = rt_diag.bytes_dropped; diag_base.tx_done = rt_diag.tx_done;
  diag_base.tx_done_bad = rt_diag.tx_done_bad; diag_base.bytes_to_pc = rt_diag.bytes_to_pc;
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
static int ad_tx_idle(void *ctx) { (void)ctx; return !lc_rejected && RT_ST_TX_STATE(RD_REG(RT_STATUS)) == 0u; }
static void ad_to_pc(void *ctx, uint8_t b) { (void)ctx; con_put_raw(b); led_pulse(); }

static void print_mode_line(void) {
  char t[120]; unsigned n = 0;
  const char *a = "== mode "; while (*a) t[n++] = *a++;
  a = mode_name(cur_mode); while (*a) t[n++] = *a++;
  if (cur_mode != MODE_ADAPTER) { a = cur_mode == MODE_SNIFF ? " (key: ?)" : " (keys: ? T L F, SW2 = T)"; while (*a) t[n++] = *a++; }
  a = " bus "; while (*a) t[n++] = *a++;
  n = put_bus(t, n, &bus_cfg);
  a = " =="; while (*a) t[n++] = *a++;
  t[n] = 0;
  con_line(t);
}

static void print_banner(void) {
  uint32_t sr = RD_REG(RT_STATUS), ver = RD_REG(RT_VERSION), clk = RD_REG(RT_CLK_HZ);
  con_line("RTUtap AG32 firmware (Phase 7c): converter / monitor, nothing starts by itself");
  note_u("DEVICE_ID=", SYS->DEVICE_ID, "");
  note_u("SYSCLK=", SYS_GetSysClkFreq(), " Hz");
  note_u("VERSION=", ver, ver == 0x00010001u ? " OK" : " MISMATCH");
  note_u("CLK_HZ=", clk, clk == CORE_CLK_HZ ? " OK" : " MISMATCH");
  note_u("switch (PIN_22:PIN_21)=", RT_ST_SW_DB(sr), " (11 SNIFF, 01 ADAPTER, 10 LOOPBACK, 00 = SNIFF for now)");
  {
    char t[120]; unsigned n = 0;
    const char *a = "BUS CONFIG "; while (*a) t[n++] = *a++;
    n = put_bus(t, n, &bus_cfg);
    a = " (source: "; while (*a) t[n++] = *a++;
    for (a = bus_src; *a; ) t[n++] = *a++;
    a = "; change with @CFG <baud> <N|E|O> <1|2>)"; while (*a) t[n++] = *a++;
    t[n] = 0;
    con_line(t);
  }
#if RT_LINK_USB
  note_s("USB serial=", rt_usb_serial);
  {
    static const char *const us[] = { "not tried", "ok", "refused by the guard (CR / SR below)", "invalid (all 0x00 or all 0xFF)" };
    note_s("USB flash UID read (unlock, read, lock): ", us[rt_usb_uid_state & 3]);
    note_x("USB flash UID word0=", rt_usb_uid_raw[0]); note_x("USB flash UID word1=", rt_usb_uid_raw[1]);
    note_x("USB flash UID word2=", rt_usb_uid_raw[2]); note_x("USB flash UID word3=", rt_usb_uid_raw[3]);
    note_x("USB flash CR before the read=", rt_usb_uid_cr); note_x("USB flash SR before the read=", rt_usb_uid_sr); note_x("USB flash CR after the lock=", rt_usb_uid_cr_after);
  }
#endif
}

// start the core in `mode` (the applied mode of the switches): run = 0, configuration, run = 1; UART0 follows the mode (UART0 link)
static void enter_mode(int mode) {
  static const rt_ad_ops_t ops = { ad_tx_frame, ad_tx_idle, ad_to_pc };
  cur_mode = mode;
  vd_state = RT_VD_NONE;
#if RT_LINK_USB
  lc_rejected = 0;
  if (mode == MODE_ADAPTER && lc_host_valid) {              // the host's last SET_LINE_CODING (sent when it opened the port, maybe in another mode) is the ADAPTER's bus configuration
    rt_buscfg_t c;
    if (rt_lc_to_bus(lc_host_rate, lc_host_stop, lc_host_par, lc_host_bits, &c)) { bus_cfg = c; bus_src = "USB line coding in ADAPTER"; } else lc_rejected = 1;
  }
  rt_uf_reset(&uf);                                         // queued PC frames of the old mode / configuration are dropped (counted in uf.discarded_*)
  rt_cmd_init(&cmdp);
#endif
  WR_REG(RT_CTRL, 0);                                       // run = 0: everything except the register block in reset
  con_head = con_tail = 0;                                  // whatever was queued for the old mode is meaningless now
#if !RT_LINK_USB
  uart0_set_format(mode == MODE_ADAPTER ? bus_cfg.baud : 115200u, mode == MODE_ADAPTER ? LCR_8E1 : LCR_8N1);
  while (!UART_IsRxFifoEmpty(UART0)) (void)UART0->DR;
#endif
  WR_REG(RT_BAUD_CFG, rt_baud_inc(bus_cfg.baud, CORE_CLK_HZ));
  WR_REG(RT_LINE_CFG, rt_buscfg_line_cfg(&bus_cfg));
  WR_REG(RT_TIMING, 0);                                     // automatic T1.5 / T3.5
  WR_REG(RT_DE_TIMING, (DE_TAIL_TICKS << 8) | DE_LEAD_TICKS); // 1/16-bit units (tick16): 1 tick = 6.5 us at 9600 baud
  WR_REG(RT_STATUS, RT_ST_EV_OVERFLOW);                     // clear the sticky overflow
  WR_REG(RT_DROP_COUNT, 0);
  // CTRL.mode only counts at switch position 00 (applied mode = SNIFF there until Phase 6); at every other position it is ignored: write the applied mode
  WR_REG(RT_CTRL, RT_CTRL_RUN | RT_CTRL_MODE(mode) | (RT_ECHO_CHECK ? 0u : RT_CTRL_ECHO_OFF));
  rt_fmt_reset_stream(&fmt);
  diag_rebase();
  rt_diag.mode_changes++;
  rt_ad_init(&ad, &ops, 0, rt_ad_t35_us(bus_cfg.baud, rt_buscfg_char_bits(&bus_cfg)), RT_FORWARD_OWN);
  st_active = 0;
  pending_key = 0;
  prev_status = 0;
  tx_done_seen = fmt.tx_done;
  print_mode_line();
  if (lc_rejected) con_line("ADAPTER: the host's line coding is not supported (8 data bits, N/E/O, 1/2 stop, 1200-115200 baud): no transmission until a supported one is set");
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

// bytes on UART0 RX. UART0 link: ADAPTER = data, SNIFF / LOOPBACK = at most one key per pass (never transmitted). USB link: UART0 is the debug port, its bytes are keys in every mode.
static void service_uart_rx(void) {
  while (!UART_IsRxFifoEmpty(UART0)) {
    uint32_t d = UART0->DR;
#if RT_LINK_USB
    if ((d & 0xFFu) != '\r' && (d & 0xFFu) != '\n') pending_key = (int)(d & 0xFFu);
#else
    if (d & UART_DR_PE) rt_diag.uart_pe++;
    if (d & UART_DR_FE) rt_diag.uart_fe++;
    if (d & UART_DR_BE) rt_diag.uart_be++;
    if (d & UART_DR_OE) rt_diag.uart_oe++;
    if (cur_mode == MODE_ADAPTER) { rt_ad_pc_byte(&ad, (uint8_t)d, UTIL_GetUSec()); led_pulse(); }
    else pending_key = (int)(d & 0xFFu);
#endif
  }
}

#if RT_LINK_USB
// ---- USB link ----------------------------------------------------------------------------------------------------------------------------------------
static void log_bus_event(const char *what) {
  char t[100]; unsigned n = 0;
  const char *a = what; while (*a) t[n++] = *a++;
  n = put_bus(t, n, &bus_cfg);
  t[n] = 0;
  log_line(t);
}

// ADAPTER: the host changed the line coding. Supported -> the bus follows (core restart, queued frames dropped); unsupported -> refuse visibly, the bus configuration stays
static void usb_line_coding_changed(void) {
  rt_buscfg_t c;
  int was_rejected = lc_rejected, restart = 0;
  if (rt_lc_to_bus(lc_host_rate, lc_host_stop, lc_host_par, lc_host_bits, &c)) {
    lc_rejected = 0;
    if (!rt_buscfg_equal(&c, &bus_cfg)) { bus_cfg = c; bus_src = "USB line coding in ADAPTER"; restart = 1; }
  } else {
    lc_rejected = 1;
  }
  if (lc_rejected && !was_rejected) {
    char t[100]; unsigned n = 0;
    const char *a = "USB line coding not supported: "; while (*a) t[n++] = *a++;
    n = put_u(t, n, lc_host_rate); a = " baud, "; while (*a) t[n++] = *a++;
    n = put_u(t, n, lc_host_bits); a = " data bits, parity code "; while (*a) t[n++] = *a++;
    n = put_u(t, n, lc_host_par); a = ", stop code "; while (*a) t[n++] = *a++;
    n = put_u(t, n, lc_host_stop); a = " -> ADAPTER does not transmit"; while (*a) t[n++] = *a++;
    t[n] = 0;
    log_line(t);
    rt_diag.lc_rejected_events++;
    rt_uf_reset(&uf);                                        // nothing queued may leave later, after a supported line coding: it was written for the other bus configuration
    if (ad.pend_n) ad.frames_dropped++;
    rt_ad_reset(&ad);
  }
  if (was_rejected && !lc_rejected) log_bus_event("USB line coding supported again, bus ");
  if (restart) { rt_diag.lc_changes++; enter_mode(MODE_ADAPTER); }       // prints the mode line (bus configuration) on the log
}

static void usb_events(void) {
  static uint32_t mounts_seen;
  static int usb_configured, banner_pending;
  static uint32_t banner_at;
  uint32_t r; uint8_t stp, par, bits;
  if (rt_usb_stats.mounts != mounts_seen) { mounts_seen = rt_usb_stats.mounts; usb_configured = 1; log_line("USB: configured by the host"); }
  if (rt_usb_take_umount()) {                                // cable pulled / host reset / suspend into unconfigured: nothing queued is meaningful any more
    rt_diag.usb_umounts++;
    rt_uf_reset(&uf);
    rt_cmd_init(&cmdp);
    if (cur_mode == MODE_ADAPTER) { if (ad.pend_n) ad.frames_dropped++; rt_ad_reset(&ad); }   // frames already on the bus finish on their own
    lc_host_valid = 0;
    lc_rejected = 0;
    if (usb_configured) { usb_configured = 0; log_line("USB: not configured (cable pulled, host reset or suspend)"); }
  }
  if (rt_usb_take_line_coding(&r, &stp, &par, &bits)) {
    lc_host_rate = r; lc_host_stop = stp; lc_host_par = par; lc_host_bits = bits; lc_host_valid = 1;
    if (cur_mode == MODE_ADAPTER) usb_line_coding_changed();      // SNIFF / LOOPBACK ignore the line coding (they take it over when ADAPTER starts)
  }
  if (rt_usb_take_open()) {                                  // the host opened the port: start with a clean slate
    rt_diag.usb_opens++;
    rt_usb_tx_clear();
    con_head = con_tail = 0;
    if (cur_mode != MODE_ADAPTER) { rt_cmd_init(&cmdp); banner_at = UTIL_GetMSec() + 250u; banner_pending = 1; }   // the banner follows after 250 ms: a host library may purge its receive buffer right after the open
    else log_line("USB: port opened by the host");
  }
  if (banner_pending && (int32_t)(UTIL_GetMSec() - banner_at) >= 0) {
    banner_pending = 0;
    if (cur_mode != MODE_ADAPTER && rt_usb_open()) { print_banner(); print_mode_line(); }
  }
}

// bytes from the PC on the CDC: ADAPTER = data (frames by the idle rule), SNIFF / LOOPBACK = keys and `@CFG` lines (never transmitted on the bus)
static void service_usb_rx(void) {
  uint8_t chunk[64];
  if (cur_mode == MODE_ADAPTER) {
    for (;;) {
      unsigned avail = rt_usb_rx_avail(), room = lc_rejected ? sizeof chunk : rt_uf_room(&uf);
      if (!avail || !room) break;                            // queue full: the bytes stay in the USB FIFO, the endpoint NAKs and the host's write waits (lossless)
      unsigned want = avail < room ? avail : room;
      if (want > sizeof chunk) want = sizeof chunk;
      unsigned n = rt_usb_rx_read(chunk, want);
      if (!n) break;
      if (lc_rejected) { rt_diag.usb_refused_bytes += n; continue; }     // refused line coding: read and discard, nothing reaches the bus
      rt_uf_put(&uf, chunk, n, UTIL_GetUSec());
      led_pulse();
    }
    { uint32_t st0 = uf.stalls; rt_uf_backlog(&uf, rt_usb_rx_avail()); if (uf.stalls != st0) drop_led_until = UTIL_GetUSec() + 100000u; }   // back-pressure episode: ADAPTER LED dark for 100 ms
    return;
  }
  while (rt_usb_rx_avail()) {
    unsigned n = rt_usb_rx_read(chunk, sizeof chunk);
    if (!n) break;
    for (unsigned i = 0; i < n; i++) {
      rt_cmd_result_t r;
      switch (rt_cmd_feed(&cmdp, chunk[i], &r)) {
        case RT_CMD_KEY: pending_key = r.key; break;
        case RT_CMD_CFG: cfg_req = r.cfg; cfg_req_pending = 1; break;
        case RT_CMD_CFG_ERR: note_s("CFG ERR ", rt_cfg_err_text(r.err)); break;
        case RT_CMD_UNKNOWN: con_line("CFG ERR unknown command (known: @CFG <baud> <N|E|O> <1|2>)"); break;
        default: break;
      }
    }
  }
}

static void usb_stats_log(uint32_t now_ms) {                 // ADAPTER, UART0 log: one line every 10 s while frames flow
  static uint32_t t_last, frames_last, bytes_last;
  if ((uint32_t)(now_ms - t_last) < 10000u) return;
  t_last = now_ms;
  diag_sync();
  if (rt_diag.pc_frames == frames_last && rt_diag.bytes_to_pc == bytes_last) return;
  frames_last = rt_diag.pc_frames; bytes_last = rt_diag.bytes_to_pc;
  char t[160]; unsigned n = 0;
  const char *a = "ADAPTER "; while (*a) t[n++] = *a++;
  n = put_bus(t, n, &bus_cfg);
  const struct { const char *k; uint32_t v; } kv[] = { { " pc_frames=", rt_diag.pc_frames }, { " frames_tx=", rt_diag.frames_tx }, { " dropped=", rt_diag.frames_dropped }, { " bytes_to_pc=", rt_diag.bytes_to_pc },
                                                        { " tx_done_bad=", rt_diag.tx_done_bad }, { " stalls=", rt_diag.uf_stalls }, { " discarded=", rt_diag.uf_discarded_frames } };
  for (unsigned i = 0; i < sizeof kv / sizeof kv[0]; i++) { a = kv[i].k; while (*a) t[n++] = *a++; n = put_u(t, n, kv[i].v); }
  t[n] = 0;
  log_line(t);
}
#endif

// all inputs and outputs of the data port, one pass
static void io_in(void) {
  service_uart_rx();
#if RT_LINK_USB
  rt_usb_task();
  usb_events();
  service_usb_rx();
#endif
}

// microsecond timer: the SDK's 1 ms tick made a nominal 20 ms wait end up to 1 ms early (measured 19.78 ms, docs/phase7a_plan.md)
static void pump(uint32_t ms) {
  uint32_t t0 = UTIL_GetUSec();
  do { drain(); con_service(); io_in(); led_update(); } while ((uint32_t)(UTIL_GetUSec() - t0) < ms * 1000u);
}

static void print_status(void) {
  uint32_t sr = RD_REG(RT_STATUS);
  char t[100]; unsigned n = 0;
  const char *a = "STATUS bus config: "; while (*a) t[n++] = *a++;
  n = put_bus(t, n, &bus_cfg); t[n] = 0;
  note_u("STATUS switch=", RT_ST_SW_DB(sr), RT_ST_SW_DB(sr) == 3u ? " (11 SNIFF)" : RT_ST_SW_DB(sr) == 1u ? " (01 ADAPTER)" : RT_ST_SW_DB(sr) == 2u ? " (10 LOOPBACK)" : " (00 software control = SNIFF)");
  note_u("STATUS applied mode=", RT_ST_APPLIED(sr), cur_mode == MODE_SNIFF ? " SNIFF" : cur_mode == MODE_ADAPTER ? " ADAPTER" : cur_mode == MODE_LOOPBACK ? " LOOPBACK" : " ?");
  note_u("STATUS mode pending=", (sr & RT_ST_PENDING) ? 1u : 0u, "");
  con_line(t);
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
  note_u("ADAPTER pc_frames=", rt_diag.pc_frames, RT_LINK_USB ? " (closed by the 3 ms idle rule)" : " (closed by silence)");
  note_u("ADAPTER frames_tx=", rt_diag.frames_tx, "");
  note_u("ADAPTER frames_dropped=", rt_diag.frames_dropped, "  <- PC frames lost in the one-frame queue (UART0 link; the USB link is lossless)");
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
#if RT_LINK_USB
  note_u("USB mounts=", rt_usb_stats.mounts, "");
  note_u("USB unmounts=", rt_usb_stats.umounts, "");
  note_u("USB port opens=", rt_diag.usb_opens, "");
  note_u("USB line codings=", rt_usb_stats.line_codings, "");
  note_u("USB line codings refused=", rt_diag.lc_rejected_events, "  <- ADAPTER refuses unsupported ones");
  note_u("USB bus config changes (line coding)=", rt_diag.lc_changes, "");
  note_u("USB bus config changes (@CFG)=", rt_diag.cfg_changes, "");
  note_u("USB frame queue stalls=", uf.stalls, "  <- back-pressure episodes (host writes blocked by a full queue)");
  note_u("USB frames discarded=", uf.discarded_frames, "  <- queued frames dropped by a mode / line coding change or USB reset");
  note_u("USB bytes refused (bad line coding)=", rt_diag.usb_refused_bytes, "");
  note_u("USB console bytes discarded (no host)=", rt_diag.console_dropped, "");
  note_u("UART0 log lines dropped=", rt_diag.log_dropped, "");
  note_u("USB flash UID ok=", rt_usb_stats.uid_ok, rt_usb_stats.uid_ok ? " (serial = unique ID)" : " (fallback serial)");
#endif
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

static void run_selftest(int inject_fault) {
  char res[200];
  uint32_t base_errors = fmt.stream_errors + fmt.overflow_events, base_drop = con_dropped_lines;
  static const rt_buscfg_t def = RT_BUSCFG_DEFAULT;
  if (!rt_buscfg_equal(&bus_cfg, &def)) { con_line("SELFTEST SKIPPED: the timing checks need the default bus configuration 9600 8E1 (`@CFG 9600 E 1`)"); return; }
  vd_state = RT_VD_NONE;
  if (inject_fault) con_line("SELFTEST FAULT INJECTION: the wrong-CRC frame is sent with a VALID CRC, the judge must report FAIL");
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
      if (i % RT_ST_BAD_EVERY == RT_ST_BAD_EVERY - 1u) { pump(RT_ST_RESPONSE_DELAY_MS); send_frame(RT_ST_BAD, sizeof RT_ST_BAD, inject_fault); }
    }
    uint32_t used = UTIL_GetMSec() - c0;
    pump(used < CYCLE_MS ? CYCLE_MS - used : 1u);
  }
  pump(30);
  st.extra_errors = (fmt.stream_errors + fmt.overflow_events - base_errors) + (con_dropped_lines - base_drop);
  st_active = 0;
  vd_state = rt_vd_from_result(rt_st_result(&st, res, sizeof res));
  vd_t0 = UTIL_GetUSec();
  con_line(res);
}

// ---- service keys, LOOPBACK mode only --------------------------------------------------------------------------------------------------------------

#if !RT_LINK_USB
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
#endif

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
    while ((uint32_t)(UTIL_GetUSec() - t0) < 3000000u) { drain(); con_service(); io_in(); }       // no led_update(): the pins show the test pattern
  }
  con_line("LEDTEST done (all pins low)");
  led_shadow = 0xFF;                                         // the logical indication takes over again
}

int main(void) {
  board_init();                                              // clocks, console UART0 at 115200 (LOGGER_UART)
  rt_fmt_init(&fmt, emit_cb, 0);
  fmt.on_frame = on_frame;
#if RT_LINK_USB
  rt_uf_init(&uf, RT_UF_IDLE_US);
  rt_cmd_init(&cmdp);
#endif
  UTIL_IdleMs(40);                                           // the mode switches are debounced for 20 ms after the FPGA starts
  led_write(0);

  uint32_t sr = RD_REG(RT_STATUS);
  int mode = (int)RT_ST_APPLIED(sr);
  if (mode > MODE_LOOPBACK) mode = MODE_SNIFF;
  enter_mode(mode);
#if RT_LINK_USB
  rt_usb_init();                                             // reads the flash unique ID (guarded, read-only), then the D+ pull-up goes on: the host starts enumerating
#endif
  print_banner();                                            // UART0 log (USB link: the data port gets it again when the host opens the port); ADAPTER on the UART0 link prints nothing

  int cand = mode, btn_raw = 0, btn_state = 0;
  uint32_t cand_t = UTIL_GetUSec(), btn_t = cand_t;
  for (;;) {
    drain();
    io_in();
    uint32_t now = UTIL_GetUSec();                           // AFTER the bytes were stamped (rt_ad_poll / rt_uf_poll also tolerate an older value)
    if (cur_mode == MODE_ADAPTER) {
      uint32_t dropped = ad.frames_dropped + ad.bytes_dropped;
#if RT_LINK_USB
      rt_uf_poll(&uf, now);                                  // a frame whose bytes were quiet for 3 ms is complete
      if (!ad.pend_n) {                                      // hand a complete frame over (the transmitter itself starts it once it is idle)
        unsigned fl;
        const uint8_t *f = rt_uf_peek(&uf, &fl);
        if (f && rt_ad_offer(&ad, f, fl)) rt_uf_release(&uf);
      }
      usb_stats_log(UTIL_GetMSec());
#endif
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
    else if (raw != btn_state && (uint32_t)(now - btn_t) >= 30000u) { btn_state = raw; if (raw) vd_state = RT_VD_NONE; if (raw && cur_mode == MODE_LOOPBACK) pending_key = 'T'; }

#if RT_LINK_USB
    if (cfg_req_pending) {                                   // `@CFG` (SNIFF / LOOPBACK): new bus configuration, the core restarts with it
      cfg_req_pending = 0;
      if (cur_mode != MODE_ADAPTER) {
        char t[100]; unsigned n = 0;
        const char *a = "CFG OK "; while (*a) t[n++] = *a++;
        bus_cfg = cfg_req;
        bus_src = "@CFG";
        rt_diag.cfg_changes++;
        enter_mode(cur_mode);
        n = put_bus(t, n, &bus_cfg); t[n] = 0;
        con_line(t);
      }
    }
#endif

    if (pending_key && (RT_LINK_USB || cur_mode != MODE_ADAPTER)) {
      int k = pending_key;
      pending_key = 0;
      if (k == '?') print_status();
      else if (cur_mode == MODE_LOOPBACK) {
        if (k == 'T' || k == 't') run_selftest(0);
        else if (k == 'L') led_test();
        else if (k == 'F') run_selftest(1);                 // real self-test with an injected fault: must end FAIL (checks the whole verdict path, not only the display)
#if !RT_LINK_USB
        else if (k == 'B') baud_sweep();
        else if (k == 'D') dlcheck();
#endif
      }
    }
    if (con_dropped_lines != con_dropped_reported && cur_mode != MODE_ADAPTER) { note_u("WARN console dropped lines=", con_dropped_lines, ""); con_dropped_reported = con_dropped_lines; }
  }
}
