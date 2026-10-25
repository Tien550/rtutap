// Testbench top for timestamp with its own clock (see uart_rx_top). Not part of rtutap_core.
module timestamp_top #(
    parameter CLK_PERIOD_PS = 10000,        // even, in ps
    parameter CLK_HZ        = 100_000_000,
    parameter TS_W          = 40,
    parameter [31:0] TS_INIT_HI = 32'd0,    // TS_INIT in two halves: the simulators' -G/-P options only carry 32-bit values reliably
    parameter [31:0] TS_INIT_LO = 32'd0
) (
    output reg             clk,
    input  wire            rst,
    input  wire            ev_grant,
    output wire            tick_us,
    output wire [TS_W-1:0] ts,
    output wire            rollover,
    output wire [11:0]     epoch,
    output wire            ev_valid,
    output wire [63:0]     ev_word
);
    // -G overrides arrive as unsized 32-bit constants: no concatenation, and the width lint is waived for this one line
    // verilator lint_off WIDTHEXPAND
    localparam [63:0] TS_INIT = 64'd4294967296 * TS_INIT_HI + TS_INIT_LO;
    // verilator lint_on WIDTHEXPAND

    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    timestamp #(.CLK_HZ(CLK_HZ), .TS_W(TS_W), .TS_INIT(TS_INIT[TS_W-1:0])) u_ts (
        .clk(clk), .rst(rst), .ev_grant(ev_grant),
        .tick_us(tick_us), .ts(ts), .rollover(rollover), .epoch(epoch),
        .ev_valid(ev_valid), .ev_word(ev_word)
    );
endmodule
