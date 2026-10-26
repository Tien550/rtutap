// Pure-C logic of the USB link (Phase 7c, docs/phase7c_usb_plan.md): ADAPTER frame boundaries from a USB byte stream, USB line coding -> bus config, the `@CFG` text command,
// the key/command parser of the text modes, the USB serial number. No hardware access: built for the PC by platform/ag32/rtutap_sniff/test/test_usb.py (gcc, ASan/UBSan) and
// for the AG32 by the firmware.
#ifndef RTUTAP_USB_H
#define RTUTAP_USB_H

#include <stdint.h>

// ---- ADAPTER frame boundaries (plan §2.2 as amended by "Results — step A") ----------------------------------------------------------------------------
// A PC frame is one application write. USB delivers it as 64-byte packets (a byte-by-byte writer: N packets of one byte, up to 0.5 ms apart; a multiple of 64 bytes: no ZLP), so
// packet sizes say nothing: a frame ends when no new byte has arrived for `idle_us` (3 ms), or at RT_UF_FRAME_MAX bytes. The frames wait in RT_UF_SLOTS slots; a full queue
// accepts no bytes (rt_uf_room() = 0), the caller then leaves them in the TinyUSB FIFO, the endpoint is NAKed and the host's write blocks: nothing is dropped.
#define RT_UF_FRAME_MAX  256u               // Modbus RTU ADU limit, size of the transmitter's FIFO
#define RT_UF_SLOTS      8u                 // complete frames + the one being assembled
#define RT_UF_IDLE_US    3000u              // 6x the largest inter-packet gap measured inside one write (0.5 ms, docs/bench/2026-10-26_usb_timing_*.md)

typedef struct {
  uint8_t buf[RT_UF_SLOTS][RT_UF_FRAME_MAX];
  uint16_t len[RT_UF_SLOTS];                // length of every complete slot
  unsigned rd;                              // oldest complete slot
  unsigned ready;                           // number of complete slots; the slot (rd + ready) % RT_UF_SLOTS is being assembled while ready < RT_UF_SLOTS
  unsigned cur_n;                           // bytes in the slot being assembled (invariant: cur_n > 0 only while ready < RT_UF_SLOTS)
  uint32_t last_us;                         // time of the last accepted bytes
  uint32_t idle_us;
  uint32_t frames, bytes, closed_idle, closed_full, stalls, discarded_frames, discarded_bytes;   // statistics (kept by rt_uf_reset)
  int stalled;                              // the last put was refused for lack of room (counts one stall per refusal episode)
} rt_uf_t;

void rt_uf_init(rt_uf_t *f, uint32_t idle_us);
void rt_uf_reset(rt_uf_t *f);                                                    // drop everything (mode change, line coding change, USB reset); counted
unsigned rt_uf_room(const rt_uf_t *f);                                           // bytes that rt_uf_put() can take now (0 = queue full: leave the data in the USB FIFO)
unsigned rt_uf_put(rt_uf_t *f, const uint8_t *d, unsigned n, uint32_t now_us);   // returns the number of bytes taken (<= n); all of them count as arrived at now_us
void rt_uf_backlog(rt_uf_t *f, unsigned waiting);                                // bytes still waiting in the USB FIFO: counts a stall (back-pressure episode) when the queue is full
void rt_uf_poll(rt_uf_t *f, uint32_t now_us);                                 // closes the frame in assembly after the idle time (now_us may be older than the last stamp)
const uint8_t *rt_uf_peek(const rt_uf_t *f, unsigned *n);                        // oldest complete frame or 0
void rt_uf_release(rt_uf_t *f);                                                  // drop the frame returned by rt_uf_peek()

// ---- bus configuration, line coding, @CFG --------------------------------------------------------------------------------------------------------------
#define RT_BAUD_MIN 1200u
#define RT_BAUD_MAX 115200u

typedef struct {
  uint32_t baud;
  uint8_t parity;                           // 0 none, 1 even, 2 odd (the LINE_CFG[1:0] encoding)
  uint8_t stop;                             // 1 or 2
} rt_buscfg_t;

#define RT_BUSCFG_DEFAULT { 9600u, 1u, 1u } // 9600 8E1

int rt_buscfg_equal(const rt_buscfg_t *a, const rt_buscfg_t *b);
unsigned rt_buscfg_line_cfg(const rt_buscfg_t *c);                                // LINE_CFG register value
unsigned rt_buscfg_char_bits(const rt_buscfg_t *c);                               // start + 8 + parity + stop
uint32_t rt_baud_inc(uint32_t baud, uint32_t clk_hz);                             // BAUD_CFG value (16 x oversampling tick, 32-bit phase accumulator)

// USB CDC SET_LINE_CODING (bit_rate, stop_bits 0 = 1 / 1 = 1.5 / 2 = 2, parity 0 none / 1 odd / 2 even / 3 mark / 4 space, data_bits) -> bus config.
// Returns 1 and fills `out` when the setting is supported (8 data bits, N / E / O, 1 or 2 stop bits, 1200..115200 baud), else 0 and `out` is not touched.
int rt_lc_to_bus(uint32_t bit_rate, uint8_t stop_bits, uint8_t parity, uint8_t data_bits, rt_buscfg_t *out);

enum { RT_CFG_OK = 0, RT_CFG_ERR_SYNTAX = 1, RT_CFG_ERR_BAUD = 2, RT_CFG_ERR_PARITY = 3, RT_CFG_ERR_STOP = 4 };
// `@CFG <baud> <N|E|O> <1|2>` (a line without its terminator). Case-insensitive parity letter, blanks between the fields, nothing after the last field.
int rt_cfg_parse(const char *line, rt_buscfg_t *out);                             // RT_CFG_OK or an RT_CFG_ERR_*; `out` is only written on success
const char *rt_cfg_err_text(int err);

// ---- command / key parser of the text modes -------------------------------------------------------------------------------------------------------------
// Bytes from the PC in SNIFF / LOOPBACK: a line that starts with '@' is a command (collected up to CR / LF, at most RT_CMD_MAX characters), any other byte is a one-letter key
// ('?', 'T', ...); CR and LF alone are ignored (a terminal sends "?\r\n").
#define RT_CMD_MAX 63u
enum { RT_CMD_NONE = 0, RT_CMD_KEY = 1, RT_CMD_CFG = 2, RT_CMD_CFG_ERR = 3, RT_CMD_UNKNOWN = 4 };
typedef struct {
  char line[RT_CMD_MAX + 1u];
  unsigned n;
  int collecting, overlong;
  uint32_t unknown, overlong_lines;
} rt_cmd_t;
typedef struct {
  int key;                                  // RT_CMD_KEY
  rt_buscfg_t cfg;                          // RT_CMD_CFG
  int err;                                  // RT_CMD_CFG_ERR: RT_CFG_ERR_*
} rt_cmd_result_t;

void rt_cmd_init(rt_cmd_t *c);
int rt_cmd_feed(rt_cmd_t *c, uint8_t b, rt_cmd_result_t *r);                      // returns RT_CMD_*; the result is valid for KEY / CFG / CFG_ERR

// ---- identity ---------------------------------------------------------------------------------------------------------------------------------------
#define RT_SERIAL_LEN 32u
#define RT_SERIAL_FALLBACK "RTUTAP-00000000"
int rt_uid_valid(const uint8_t uid[16]);                                          // not all 0x00 and not all 0xFF
// 32 upper-case hex digits of the 16 ID bytes (byte 0 first) + NUL into `out` (RT_SERIAL_LEN + 1 bytes); an invalid ID gives the fallback string. Returns 1 for a real ID.
int rt_serial_from_uid(const uint8_t uid[16], char *out);
// Guard for the flash-controller read of the unique ID (docs/phase7c_usb_plan.md "D4"): the read starts with CR.STRT, which also starts erase / program / option-byte commands
// when one of CR bits 0..5 (PG, SER, MER, BER, OPTPG, OPTER) is set; refused as well: STRT / OPTWRE / READ / FASTPG already set, controller busy (SR.BSY). 1 = safe to read.
int rt_flash_uid_guard(uint32_t cr, uint32_t sr);


#endif
