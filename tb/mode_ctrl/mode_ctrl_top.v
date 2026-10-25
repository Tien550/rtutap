// Testbench top for mode_ctrl: the module with its own clock (see regs_top). Not part of rtutap_core.
module mode_ctrl_top #(
    parameter CLK_PERIOD_PS = 10000,         // even, in ps
    parameter [31:0] CLK_HZ = 32'd100_000_000,
    parameter integer PRE_BITS = 4,
    parameter integer DEB_TICKS = 13
) (
    output reg         clk,
    input  wire        rst,
    input  wire [1:0]  sw_pins,
    input  wire        btn_pin,
    input  wire [1:0]  ctrl_mode,
    input  wire        tx_idle,
    output wire [1:0]  mode_applied,
    output wire        abort_req,
    output wire [1:0]  sw_db,
    output wire        pending,
    output wire        btn_pressed,
    output wire        chk_next_ok,
    output wire        chk_desired_ok
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    mode_ctrl #(.CLK_HZ(CLK_HZ), .PRE_BITS(PRE_BITS), .DEB_TICKS(DEB_TICKS)) u (
        .clk(clk), .rst(rst), .sw_pins(sw_pins), .btn_pin(btn_pin), .ctrl_mode(ctrl_mode), .tx_idle(tx_idle),
        .mode_applied(mode_applied), .abort_req(abort_req), .sw_db(sw_db), .pending(pending), .btn_pressed(btn_pressed),
        .chk_next_ok(chk_next_ok), .chk_desired_ok(chk_desired_ok)
    );
endmodule
