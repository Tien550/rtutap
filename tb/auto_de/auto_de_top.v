// Testbench top for auto_de: baud_gen + uart_tx + auto_de with their own clock (see uart_rx_top). The testbench plays the role of
// tx_path: it drives req and feeds the characters. Not part of rtutap_core.
module auto_de_top #(
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg         clk,
    input  wire        rst,
    input  wire [31:0] baud_inc,
    input  wire [2:0]  line_cfg,
    input  wire [7:0]  lead,
    input  wire [7:0]  tail,
    input  wire        req,
    input  wire        in_valid,
    input  wire [7:0]  in_data,
    output wire        in_ready,
    output wire        de,
    output wire        lead_done,
    output wire        txd,
    output wire        busy,
    output wire        char_done,
    output wire        tick16
);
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

    auto_de u_de (
        .clk(clk), .rst(rst), .tick16(tick16), .lead(lead), .tail(tail),
        .req(req), .busy(busy), .de_core(de), .lead_done(lead_done)
    );
endmodule
