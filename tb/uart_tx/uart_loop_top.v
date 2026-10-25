// Testbench top for the TX -> RX loopback: one baud_gen feeds uart_tx and uart_rx, txd drives rxd. Own clock (see uart_rx_top).
// Not part of rtutap_core.
module uart_loop_top #(
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg         clk,
    input  wire        rst,
    input  wire [31:0] baud_inc,
    input  wire [2:0]  line_cfg,
    input  wire        in_valid,
    input  wire [7:0]  in_data,
    output wire        in_ready,
    output wire        busy,
    output wire        char_done,
    output wire        rx_valid,
    output wire [7:0]  rx_data,
    output wire        rx_parity_err,
    output wire        rx_framing_err,
    output wire        rx_brk,
    output wire        rx_start_edge,
    output wire        rx_busy,
    output wire        rx_rxd_s
);
    wire tick16;
    wire txd;

    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    baud_gen #(.ACC_W(32)) u_baud (
        .clk(clk), .rst(rst), .baud_inc(baud_inc), .tick16(tick16)
    );

    uart_tx u_tx (
        .clk(clk), .rst(rst), .tick16(tick16), .line_cfg(line_cfg),
        .in_valid(in_valid), .in_data(in_data), .in_ready(in_ready),
        .txd(txd), .busy(busy), .char_done(char_done)
    );

    uart_rx u_rx (
        .clk(clk), .rst(rst), .tick16(tick16), .rxd(txd), .line_cfg(line_cfg),
        .start_edge(rx_start_edge), .valid(rx_valid), .data(rx_data),
        .parity_err(rx_parity_err), .framing_err(rx_framing_err), .brk(rx_brk), .busy(rx_busy),
        .rxd_s(rx_rxd_s)
    );
endmodule
