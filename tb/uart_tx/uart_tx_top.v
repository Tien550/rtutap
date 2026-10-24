// Testbench top for uart_tx: baud_gen + uart_tx, with its own clock (see uart_rx_top). Not part of rtutap_core.
module uart_tx_top #(
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg         clk,
    input  wire        rst,
    input  wire [31:0] baud_inc,
    input  wire [2:0]  line_cfg,
    input  wire        in_valid,
    input  wire [7:0]  in_data,
    output wire        in_ready,
    output wire        txd,
    output wire        busy,
    output wire        char_done
);
    wire tick16;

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
endmodule
