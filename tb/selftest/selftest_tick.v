// Scaffold self-test DUT (Phase 0): 1 us tick generator.
// Proves the flow end to end (parameter passing, clocks 12/48/100 MHz, Icarus and Verilator).
// Not part of rtutap_core.
module selftest_tick #(
    parameter CLK_HZ = 100_000_000
) (
    input  wire clk,
    input  wire rst,    // synchronous, active high
    output reg  tick    // one-clock pulse every microsecond
);
    localparam [31:0] CYCLES_PER_US = CLK_HZ / 1_000_000;
    localparam [31:0] LAST          = CYCLES_PER_US - 32'd1;

    reg [31:0] cnt;

    always @(posedge clk) begin
        if (rst) begin
            cnt  <= 32'd0;
            tick <= 1'b0;
        end else if (cnt == LAST) begin
            cnt  <= 32'd0;
            tick <= 1'b1;
        end else begin
            cnt  <= cnt + 32'd1;
            tick <= 1'b0;
        end
    end
endmodule
