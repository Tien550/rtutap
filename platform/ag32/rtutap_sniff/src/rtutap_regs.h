// RTUtap register map (docs/registers.md is normative). CPU window MMIO_BASE = 0x60000000, 32-bit word accesses.
#ifndef RTUTAP_REGS_H
#define RTUTAP_REGS_H

#define RT_BASE        0x60000000u
#define RT_VERSION     (RT_BASE + 0x00)   // RO  0x00010001
#define RT_CLK_HZ      (RT_BASE + 0x04)   // RO  core clock in Hz
#define RT_CTRL        (RT_BASE + 0x08)   // RW  [0] run [2:1] mode [3] echo_off [4] irq_ev_en [5] irq_flt_en
#define RT_BAUD_CFG    (RT_BASE + 0x0C)   // WO  baud_inc
#define RT_LINE_CFG    (RT_BASE + 0x10)   // RW  [1:0] parity 0 none 1 even 2 odd, [2] two stop bits
#define RT_TIMING      (RT_BASE + 0x14)   // WO  [15:0] T15 us, [31:16] T35 us, 0 = automatic
#define RT_DE_TIMING   (RT_BASE + 0x18)   // WO  [7:0] lead, [15:8] tail (1/16 bit)
#define RT_STATUS      (RT_BASE + 0x1C)   // RO  see below, [1] W1C
#define RT_EVENT_LO    (RT_BASE + 0x20)   // RO
#define RT_EVENT_HI    (RT_BASE + 0x24)   // RO  the read pops the event
#define RT_DROP_COUNT  (RT_BASE + 0x2C)   // RO  16 bit saturating, any write clears
#define RT_TX_FIFO     (RT_BASE + 0x30)   // WO  one byte per write
#define RT_TX_CTRL     (RT_BASE + 0x34)   // WO  pulses
#define RT_TS_LO       (RT_BASE + 0x38)   // RO  the read latches TS_HI
#define RT_TS_HI       (RT_BASE + 0x3C)   // RO

// platform window (address bit 6, wrapper logic/rtutap_platform_ip.v): write-only, any word of the window; reads are not defined
#define RT_LED         (RT_BASE + 0x40)   // WO  [3:0] = led3..led0 = PIN_28..PIN_25 levels (1 = pin high), reset 0

#define RT_CTRL_RUN        (1u << 0)
#define RT_MODE_SNIFF      0u
#define RT_MODE_ADAPTER    1u             // NOT used by the Phase 7a firmware (sniff-only scope, no transceiver)
#define RT_MODE_LOOPBACK   2u
#define RT_CTRL_MODE(m)    ((uint32_t)(m) << 1)
#define RT_CTRL_ECHO_OFF   (1u << 3)
#define RT_CTRL_IRQ_EV_EN  (1u << 4)
#define RT_CTRL_IRQ_FLT_EN (1u << 5)

#define RT_ST_EV_NONEMPTY  (1u << 0)
#define RT_ST_EV_OVERFLOW  (1u << 1)
#define RT_ST_LINE_LOW     (1u << 2)
#define RT_ST_BUS_IDLE     (1u << 3)
#define RT_ST_TX_STATE(s)  (((s) >> 4) & 7u)
#define RT_ST_TX_OVERFLOW  (1u << 7)
#define RT_ST_TX_WR_REJ    (1u << 8)
#define RT_ST_TX_MODE_REJ  (1u << 9)
#define RT_ST_TX_COUNT(s)  (((s) >> 11) & 0x1FFu)
#define RT_ST_RUN          (1u << 20)
#define RT_ST_SW_DB(s)     (((s) >> 21) & 3u)   // debounced switch {PIN_22, PIN_21}: 11 SNIFF, 01 ADAPTER, 10 LOOPBACK, 00 software control
#define RT_ST_APPLIED(s)   (((s) >> 23) & 3u)   // applied mode: 0 SNIFF, 1 ADAPTER, 2 LOOPBACK
#define RT_ST_PENDING      (1u << 25)
#define RT_ST_BTN          (1u << 26)           // SW2 pressed

#define RT_TX_SEND         (1u << 0)
#define RT_TX_APPEND_CRC   (1u << 1)
#define RT_TX_ABORT        (1u << 2)
#define RT_TX_FLUSH        (1u << 3)

#endif
