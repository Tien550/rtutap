// Testbench top for regs: the register block with its own clock (see uart_rx_top); every port is a top-level port so the testbench plays the rest of the core.
// Not part of rtutap_core.
module regs_top #(
    parameter CLK_PERIOD_PS = 10000,    // even, in ps
    parameter [31:0] CLK_HZ = 32'd100_000_000
) (
    output reg         clk,
    input  wire        rst,
    input  wire [3:0]  addr,
    input  wire [31:0] wdata,
    input  wire        we,
    input  wire        re,
    output wire [31:0] rdata,
    output wire        ready,
    output wire        run,
    output wire [1:0]  mode,
    output wire        echo_off,
    output wire [31:0] baud_inc,
    output wire [2:0]  line_cfg,
    output wire [15:0] t15_ovr,
    output wire [15:0] t35_ovr,
    output wire [7:0]  de_lead,
    output wire [7:0]  de_tail,
    output wire        tx_wr_en,
    output wire [7:0]  tx_wr_data,
    output wire        tx_send,
    output wire        tx_append,
    output wire        tx_abort,
    output wire        tx_flush,
    input  wire [63:0] ev_head,
    input  wire        ev_nonempty,
    input  wire [15:0] drop_count,
    input  wire        ev_dropped,
    output wire        ev_pop,
    output wire        drop_clr,
    input  wire [39:0] ts,
    input  wire        line_low_long,
    input  wire        bus_idle,
    input  wire [2:0]  tx_state,
    input  wire        tx_overflow,
    input  wire        tx_wr_rejected,
    input  wire        tx_mode_rejected,
    input  wire [8:0]  tx_fifo_count,
    input  wire [1:0]  sw_db,
    input  wire [1:0]  mode_applied,
    input  wire        mode_pending,
    input  wire        btn_pressed,
    output wire [1:0]  irq
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    regs #(.CLK_HZ(CLK_HZ)) u (
        .clk(clk), .rst(rst), .addr(addr), .wdata(wdata), .we(we), .re(re), .rdata(rdata), .ready(ready),
        .run(run), .mode(mode), .echo_off(echo_off), .baud_inc(baud_inc), .line_cfg(line_cfg), .t15_ovr(t15_ovr), .t35_ovr(t35_ovr),
        .de_lead(de_lead), .de_tail(de_tail),
        .tx_wr_en(tx_wr_en), .tx_wr_data(tx_wr_data), .tx_send(tx_send), .tx_append(tx_append), .tx_abort(tx_abort), .tx_flush(tx_flush),
        .ev_head(ev_head), .ev_nonempty(ev_nonempty), .drop_count(drop_count), .ev_dropped(ev_dropped), .ev_pop(ev_pop), .drop_clr(drop_clr),
        .ts(ts), .line_low_long(line_low_long), .bus_idle(bus_idle), .tx_state(tx_state), .tx_overflow(tx_overflow),
        .tx_wr_rejected(tx_wr_rejected), .tx_mode_rejected(tx_mode_rejected), .tx_fifo_count(tx_fifo_count),
        .sw_db(sw_db), .mode_applied(mode_applied), .mode_pending(mode_pending), .btn_pressed(btn_pressed), .irq(irq)
    );
endmodule
