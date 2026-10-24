// Testbench top for baud_gen with its own clock (see uart_rx_top). Not part of rtutap_core.
module baud_gen_top #(
    parameter ACC_W = 32,
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg              clk,
    input  wire             rst,
    input  wire [ACC_W-1:0] baud_inc,
    output wire             tick16
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    baud_gen #(.ACC_W(ACC_W)) u_baud (.clk(clk), .rst(rst), .baud_inc(baud_inc), .tick16(tick16));
endmodule
