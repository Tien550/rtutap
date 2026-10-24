// Testbench top for crc16_modbus with its own clock (see baud_gen_top). Not part of rtutap_core.
module crc16_top #(
    parameter CLK_PERIOD_PS = 10000     // even, in ps
) (
    output reg         clk,
    input  wire        rst,
    input  wire        clear,
    input  wire        valid,
    input  wire [7:0]  data,
    output wire [15:0] crc,
    output wire        ok
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    crc16_modbus u_crc (.clk(clk), .rst(rst), .clear(clear), .valid(valid), .data(data), .crc(crc), .ok(ok));
endmodule
