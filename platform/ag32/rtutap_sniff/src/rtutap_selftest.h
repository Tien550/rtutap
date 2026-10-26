// LOOPBACK self-test (Phase 7b: runs only on key 'T' or SW2). Pure C, host-tested. The firmware sends `cycles` cycles of
//   request 01 03 00 00 00 01 (+CRC 84 0A), 20 ms after its TX_DONE the response 01 03 02 12 34 (+CRC B5 33), and in every 5th cycle 20 ms later a frame with a wrong CRC (DE AD, no append),
// and judges the frames the receiver reports (rt_frame_info_t): bytes, CRC flags, own_tx, response time (rsp), TX_DONE counts and flags, no other frames.
#ifndef RTUTAP_SELFTEST_H
#define RTUTAP_SELFTEST_H

#include <stddef.h>
#include <stdint.h>
#include "rtutap_fmt.h"

extern const uint8_t RT_ST_REQ[6], RT_ST_RESP[5], RT_ST_BAD[7];   // what the firmware writes to the TX FIFO (REQ / RESP with append_crc, BAD without)
#define RT_ST_RESPONSE_DELAY_MS 20u
#define RT_ST_BAD_EVERY 5u

typedef struct {
  unsigned cycles;
  unsigned req_ok, resp_ok, bad_ok, other;          // classified frames
  unsigned flag_errors;                             // right bytes with a wrong CRC flag / own_tx missing / error flags
  unsigned rsp_n, rsp_out_of_range;
  uint32_t rsp_min_us, rsp_max_us;
  unsigned tx_done, tx_done_bad;
  uint32_t extra_errors;                            // stream errors, overflow, console drops reported by the caller
} rt_selftest_t;

void rt_st_begin(rt_selftest_t *st, unsigned cycles);
void rt_st_frame(rt_selftest_t *st, const rt_frame_info_t *fi);
void rt_st_tx_done(rt_selftest_t *st, unsigned bytes, unsigned flags);
// the verdict line ("SELFTEST PASS ..." / "SELFTEST FAIL ... reasons"); returns 1 for PASS
int rt_st_result(const rt_selftest_t *st, char *line, size_t size);

// Verdict on the LEDs (field triage without a PC). PASS: all four LEDs blink together RT_VD_BLINKS times, RT_VD_HALF_US on / RT_VD_HALF_US off, then the normal mode display resumes.
// FAIL: one LED (the caller picks it) stays solid until the next self-test or a button press. Both are pure functions of the time since the verdict.
#define RT_VD_BLINKS  3u
#define RT_VD_HALF_US 400000u
// PASS pattern: returns 1 while the pattern runs and sets *lit to 0xF (on phase) or 0x0 (off phase) -- the caller shows *lit instead of the mode display; returns 0 when it is over.
int rt_vd_pass_pattern(uint32_t elapsed_us, uint8_t *lit);

#endif
