// Testbench top for rtutap_core: the core with its own clock (see uart_rx_top) on a modelled half-duplex RS-485 pair (as tx_top.v):
//   bus line  = remote_rxd & (de ? txd : 1)              wired-AND: the remote node and our driver (when DE is on); space (0) wins
//   rs485_rxd = (line delayed by echo_delay clocks) ^ echo_flip, forced high by echo_mute      (receiver /RE enabled: we hear our own frames)
// Not part of rtutap_core.
module core_top #(
    parameter CLK_PERIOD_PS = 10000,        // even, in ps
    parameter [31:0] CLK_HZ = 32'd100_000_000,
    parameter integer MODE_PRE_BITS = 14,
    parameter integer MODE_DEB_TICKS = (CLK_HZ / 50 + (2 ** MODE_PRE_BITS - 1) / 2) / (2 ** MODE_PRE_BITS - 1)     // the real 20 ms
) (
    output reg         clk,
    input  wire        rst,
    input  wire [3:0]  addr,
    input  wire [31:0] wdata,
    input  wire        we,
    input  wire        re,
    output wire [31:0] rdata,
    output wire        ready,
    output wire [1:0]  irq,
    input  wire        remote_rxd,          // the other node on the bus, idle high
    input  wire [5:0]  echo_delay,
    input  wire        echo_flip,
    input  wire        echo_mute,
    output wire        rs485_txd,
    output wire        rs485_de,
    output wire        line,
    output wire        rs485_rxd,
    input  wire [1:0]  mode_sw,             // {PIN_22, PIN_21}: the tests keep 00 (software control) unless they test the switches
    input  wire        sw2_pin
);
    reg [63:0] dsr;
    wire       line_d;

    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)
    initial dsr = {64{1'b1}};

    assign line      = remote_rxd & (rs485_de ? rs485_txd : 1'b1);
    always @(posedge clk) dsr <= {dsr[62:0], line};
    assign line_d    = (echo_delay == 6'd0) ? line : dsr[echo_delay - 6'd1];
    assign rs485_rxd = echo_mute ? 1'b1 : (line_d ^ echo_flip);

    rtutap_core #(.CLK_HZ(CLK_HZ), .MODE_PRE_BITS(MODE_PRE_BITS), .MODE_DEB_TICKS(MODE_DEB_TICKS)) u_core (
        .clk(clk), .rst(rst), .rs485_rxd(rs485_rxd), .rs485_txd(rs485_txd), .rs485_de(rs485_de), .mode_sw(mode_sw), .sw2_pin(sw2_pin),
        .addr(addr), .wdata(wdata), .we(we), .re(re), .rdata(rdata), .ready(ready), .irq(irq)
    );
endmodule
