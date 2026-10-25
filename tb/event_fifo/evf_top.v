// Testbench top for event_fifo: the FIFO with its own clock (see uart_rx_top) and its internal state exposed for the checks. Not part of rtutap_core.
module evf_top #(
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg         clk,
    input  wire        rst,
    input  wire        in_v,
    input  wire [63:0] in_word,
    input  wire [39:0] ts,
    input  wire        pop,
    input  wire        drop_clr,
    output wire [63:0] head,
    output wire        nonempty,
    output wire        dropped,
    output wire [15:0] drop_count,
    output wire [8:0]  cnt,
    output wire [11:0] drop_run,
    output wire        sat
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    event_fifo u (
        .clk(clk), .rst(rst), .in_v(in_v), .in_word(in_word), .ts(ts), .pop(pop), .drop_clr(drop_clr),
        .head(head), .nonempty(nonempty), .dropped(dropped), .drop_count(drop_count)
    );

    assign cnt      = u.cnt;
    assign drop_run = u.drop_run;
    assign sat      = u.sat;
endmodule
