// Host harness of rtutap_usb.c. Commands on stdin, one per line (all numbers decimal unless marked hex):
//   uf <idle_us>                        init the frame queue
//   put <now_us> <hex bytes...>         rt_uf_put -> "TAKEN <k>"
//   gen <now_us> <count> <first>        rt_uf_put of count bytes first, first+1, ... (mod 256) -> "TAKEN <k>"
//   poll <now_us>                       rt_uf_poll
//   pop                                 oldest frame -> "FRAME <n> <hex bytes>" (released) or "NOFRAME"
//   room                                -> "ROOM <n>"
//   backlog <waiting>                   rt_uf_backlog
//   ufreset                             rt_uf_reset
//   ufstats                             -> "UF frames= bytes= idle= full= stalls= discarded_frames= discarded_bytes= ready= cur="
//   lc <rate> <stop> <parity> <bits>    rt_lc_to_bus -> "LC 0" or "LC 1 <baud> <parity> <stop>"
//   cfg <text to the end of the line>   rt_cfg_parse -> "CFG <rc> [<baud> <parity> <stop>]"
//   cmdinit / cmd <hex bytes...>        rt_cmd_feed per byte -> "KEY <hex>" / "CFGOK <baud> <parity> <stop>" / "CFGERR <rc>" / "UNKNOWN"
//   serial <32 hex digits>              rt_serial_from_uid -> "SERIAL <valid> <string>"
//   guard <cr hex> <sr hex>             rt_flash_uid_guard -> "GUARD <0|1>"
//   inc <baud> <clk_hz>                 rt_baud_inc -> "INC <value>"
//   bus <baud> <parity> <stop>          -> "BUS <line_cfg> <char_bits>"
//   eq <baud> <par> <stop> <baud> <par> <stop>   -> "EQ <0|1>"   (lc / cfg print "CLOBBERED" when a refused call changed its output)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/rtutap_usb.h"

static rt_uf_t uf;
static rt_cmd_t cmd;

int main(void) {
  char line[1024];
  rt_uf_init(&uf, RT_UF_IDLE_US);
  rt_cmd_init(&cmd);
  while (fgets(line, sizeof line, stdin)) {
    char c[16];
    unsigned long a, b, d, e;
    if (sscanf(line, "%15s", c) != 1) continue;
    const char *rest = line + strlen(c) + (line[strlen(c)] ? 1 : 0);
    if (!strcmp(c, "uf")) { sscanf(rest, "%lu", &a); rt_uf_init(&uf, (uint32_t)a); }
    else if (!strcmp(c, "put") || !strcmp(c, "gen")) {
      static uint8_t buf[4096];
      unsigned n = 0;
      char *end;
      a = strtoul(rest, &end, 10);
      if (!strcmp(c, "gen")) { b = strtoul(end, &end, 10); d = strtoul(end, &end, 10); for (unsigned i = 0; i < b; i++) buf[n++] = (uint8_t)(d + i); }
      else for (;;) { while (*end == ' ') end++; if (*end == '\n' || *end == 0) break; buf[n++] = (uint8_t)strtoul(end, &end, 16); }
      printf("TAKEN %u\n", rt_uf_put(&uf, buf, n, (uint32_t)a));
    }
    else if (!strcmp(c, "poll")) { sscanf(rest, "%lu", &a); rt_uf_poll(&uf, (uint32_t)a); }
    else if (!strcmp(c, "pop")) {
      unsigned n;
      const uint8_t *f = rt_uf_peek(&uf, &n);
      if (!f) printf("NOFRAME\n");
      else { printf("FRAME %u", n); for (unsigned i = 0; i < n; i++) printf(" %02x", f[i]); printf("\n"); rt_uf_release(&uf); }
    }
    else if (!strcmp(c, "room")) printf("ROOM %u\n", rt_uf_room(&uf));
    else if (!strcmp(c, "backlog")) { sscanf(rest, "%lu", &a); rt_uf_backlog(&uf, (unsigned)a); }
    else if (!strcmp(c, "ufreset")) rt_uf_reset(&uf);
    else if (!strcmp(c, "ufstats"))
      printf("UF frames=%u bytes=%u idle=%u full=%u stalls=%u discarded_frames=%u discarded_bytes=%u ready=%u cur=%u\n", uf.frames, uf.bytes, uf.closed_idle, uf.closed_full, uf.stalls,
             uf.discarded_frames, uf.discarded_bytes, uf.ready, uf.cur_n);
    else if (!strcmp(c, "lc")) {
      rt_buscfg_t o = { 7, 7, 7 };
      sscanf(rest, "%lu %lu %lu %lu", &a, &b, &d, &e);
      if (rt_lc_to_bus((uint32_t)a, (uint8_t)b, (uint8_t)d, (uint8_t)e, &o)) printf("LC 1 %u %u %u\n", o.baud, o.parity, o.stop);
      else printf(o.baud == 7 && o.parity == 7 && o.stop == 7 ? "LC 0\n" : "LC 0 CLOBBERED\n");
    }
    else if (!strcmp(c, "cfg")) {
      char t[512];
      rt_buscfg_t o = { 7, 7, 7 };
      strncpy(t, rest, sizeof t - 1); t[sizeof t - 1] = 0;
      t[strcspn(t, "\n")] = 0;
      int rc = rt_cfg_parse(t, &o);
      if (rc == RT_CFG_OK) printf("CFG 0 %u %u %u\n", o.baud, o.parity, o.stop);
      else if (o.baud == 7 && o.parity == 7 && o.stop == 7) printf("CFG %d\n", rc);
      else printf("CFG %d CLOBBERED\n", rc);
    }
    else if (!strcmp(c, "cmdinit")) rt_cmd_init(&cmd);
    else if (!strcmp(c, "cmd")) {
      char *end = (char *)rest;
      for (;;) {
        while (*end == ' ') end++;
        if (*end == '\n' || *end == 0) break;
        uint8_t byte = (uint8_t)strtoul(end, &end, 16);
        rt_cmd_result_t r;
        memset(&r, 0, sizeof r);
        switch (rt_cmd_feed(&cmd, byte, &r)) {
          case RT_CMD_KEY: printf("KEY %02x\n", r.key); break;
          case RT_CMD_CFG: printf("CFGOK %u %u %u\n", r.cfg.baud, r.cfg.parity, r.cfg.stop); break;
          case RT_CMD_CFG_ERR: printf("CFGERR %d\n", r.err); break;
          case RT_CMD_UNKNOWN: printf("UNKNOWN\n"); break;
          default: break;
        }
      }
    }
    else if (!strcmp(c, "serial")) {
      uint8_t uid[16];
      char s[40];
      char hx[3] = { 0, 0, 0 };
      for (unsigned i = 0; i < 16; i++) { hx[0] = rest[2 * i]; hx[1] = rest[2 * i + 1]; uid[i] = (uint8_t)strtoul(hx, 0, 16); }
      int v = rt_serial_from_uid(uid, s);
      printf("SERIAL %d %s\n", v, s);
    }
    else if (!strcmp(c, "guard")) { sscanf(rest, "%lx %lx", &a, &b); printf("GUARD %d\n", rt_flash_uid_guard((uint32_t)a, (uint32_t)b)); }
    else if (!strcmp(c, "inc")) { sscanf(rest, "%lu %lu", &a, &b); printf("INC %u\n", rt_baud_inc((uint32_t)a, (uint32_t)b)); }
    else if (!strcmp(c, "eq")) { rt_buscfg_t x, y; unsigned p1, s1, p2, s2; sscanf(rest, "%u %u %u %u %u %u", &x.baud, &p1, &s1, &y.baud, &p2, &s2); x.parity = (uint8_t)p1; x.stop = (uint8_t)s1; y.parity = (uint8_t)p2; y.stop = (uint8_t)s2; printf("EQ %d\n", rt_buscfg_equal(&x, &y)); }
    else if (!strcmp(c, "bus")) { rt_buscfg_t o; sscanf(rest, "%lu %lu %lu", &a, &b, &d); o.baud = (uint32_t)a; o.parity = (uint8_t)b; o.stop = (uint8_t)d; printf("BUS %u %u\n", rt_buscfg_line_cfg(&o), rt_buscfg_char_bits(&o)); }
  }
  return 0;
}
