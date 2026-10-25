// Testbench top for uart_rx: baud_gen + uart_rx, with its own clock (HDL delays are ~10x faster than a cocotb Clock;
// the build adds --timing for Verilator, see simrun). Not part of rtutap_core.
module uart_rx_top #(
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg         clk,
    input  wire        rst,
    input  wire [31:0] baud_inc,
    input  wire        rxd,
    input  wire [2:0]  line_cfg,
    output wire        start_edge,
    output wire        valid,
    output wire [7:0]  data,
    output wire        parity_err,
    output wire        framing_err,
    output wire        brk,
    output wire        busy,
    output wire        rxd_s
);
    wire tick16;

    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    baud_gen #(.ACC_W(32)) u_baud (
        .clk(clk), .rst(rst), .baud_inc(baud_inc), .tick16(tick16)
    );

    uart_rx u_rx (
        .clk(clk), .rst(rst), .tick16(tick16), .rxd(rxd), .line_cfg(line_cfg),
        .start_edge(start_edge), .valid(valid), .data(data),
        .parity_err(parity_err), .framing_err(framing_err), .brk(brk), .busy(busy),
        .rxd_s(rxd_s)
    );
endmodule
