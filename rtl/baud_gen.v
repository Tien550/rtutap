// Fractional 16x baud tick generator (phase accumulator).
//
// tick16 pulses for one clock at 16 * baud on average:
//   baud_inc = round(16 * baud * 2^ACC_W / CLK_HZ)       (computed by the host / firmware)
// Tick spacing is always floor or ceil of 2^ACC_W / baud_inc clocks, so 16 ticks (one bit) never drift by more than
// one clock. baud_inc = 0 stops the generator. baud_inc may change at any time (the accumulator is kept).
module baud_gen #(
    parameter ACC_W = 32
) (
    input  wire             clk,
    input  wire             rst,       // synchronous, active high
    input  wire [ACC_W-1:0] baud_inc,
    output reg              tick16
);
    reg  [ACC_W-1:0] acc;
    wire [ACC_W:0]   sum = {1'b0, acc} + {1'b0, baud_inc};

    always @(posedge clk) begin
        if (rst) begin
            acc    <= {ACC_W{1'b0}};
            tick16 <= 1'b0;
        end else begin
            acc    <= sum[ACC_W-1:0];
            tick16 <= sum[ACC_W];
        end
    end
endmodule
