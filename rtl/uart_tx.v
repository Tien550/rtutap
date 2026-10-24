// UART transmitter: 8 data bits, parity none/even/odd, 1 or 2 stop bits, driven by the 16x baud tick.
//
//   line_cfg[1:0] parity: 0 none, 1 even, 2 odd (3 = none)      line_cfg[2] 1 = two stop bits
//   (same encoding as uart_rx; line_cfg and data are latched when the character is accepted)
//
// Handshake: a character is accepted on the clock where in_valid && in_ready. There is one holding register, so
// in_ready is high while it is empty: the holding register empties when its character starts, which leaves the whole
// character time to supply the next one, and consecutive characters then follow with zero idle bits.
// Start bits begin on a tick16, bits last exactly 16 ticks. All registers reset to 0 and 0 is the idle state, so a
// design that powers up with every register 0 (FPGA configuration, no reset pulse) also has an idle line.
// busy: high from accept until the end of the last stop bit (also while a character waits for the next tick16);
//   it rises at least one clock before txd falls, which auto_de relies on to raise DE in time.
// char_done: one-clock pulse at the end of the last stop bit (the same tick on which a waiting character starts).
module uart_tx (
    input  wire       clk,
    input  wire       rst,          // synchronous, active high
    input  wire       tick16,       // 16x baud tick from baud_gen
    input  wire [2:0] line_cfg,
    input  wire       in_valid,
    input  wire [7:0] in_data,
    output wire       in_ready,
    output wire       txd,          // idle high
    output wire       busy,
    output reg        char_done
);
    reg        txd_low;             // txd inverted, so the all-zero power-up state (no reset) is an idle line
    reg        hold_full;
    reg  [7:0] hold_data;
    reg  [2:0] hold_cfg;
    reg        active;              // a character is on the line
    reg  [3:0] tc;                  // ticks within the current bit
    reg  [3:0] left;                // bits still to send after the current one
    reg [10:0] sr;                  // the bits after the current one, LSB next

    wire       par_en  = (hold_cfg[1:0] == 2'd1) | (hold_cfg[1:0] == 2'd2);
    wire       par_odd = (hold_cfg[1:0] == 2'd2);
    wire       par_bit = (^hold_data) ^ par_odd;
    // start, 8 data bits LSB first, parity (or, without parity, the first stop bit), stop bit(s); every stop bit is 1,
    // so the same 12-bit frame serves all line configs and only the bit count differs.
    wire [11:0] frame  = {2'b11, par_en ? par_bit : 1'b1, hold_data, 1'b0};
    wire [3:0]  nbits  = 4'd10 + {3'b000, par_en} + {3'b000, hold_cfg[2]};

    assign txd      = ~txd_low;
    assign in_ready = ~hold_full;
    assign busy     = active | hold_full;

    always @(posedge clk) begin
        if (rst) begin
            txd_low   <= 1'b0;
            active    <= 1'b0;
            hold_full <= 1'b0;
            char_done <= 1'b0;
        end else begin
            char_done <= 1'b0;

            if (in_valid && !hold_full) begin
                hold_data <= in_data;
                hold_cfg  <= line_cfg;
                hold_full <= 1'b1;
            end

            if (tick16) begin
                if (!active) begin
                    if (hold_full) begin                        // start a character
                        txd_low   <= ~frame[0];
                        sr        <= frame[11:1];
                        left      <= nbits - 4'd1;
                        tc        <= 4'd0;
                        active    <= 1'b1;
                        hold_full <= 1'b0;
                    end
                end else begin
                    tc <= tc + 4'd1;
                    if (tc == 4'd15) begin                      // end of the current bit
                        if (left != 4'd0) begin
                            txd_low <= ~sr[0];
                            sr   <= {1'b1, sr[10:1]};
                            left <= left - 4'd1;
                        end else begin                          // end of the last stop bit
                            char_done <= 1'b1;
                            if (hold_full) begin                // next character without a gap
                                txd_low   <= ~frame[0];
                                sr        <= frame[11:1];
                                left      <= nbits - 4'd1;
                                hold_full <= 1'b0;
                            end else begin
                                txd_low <= 1'b0;
                                active  <= 1'b0;
                            end
                        end
                    end
                end
            end
        end
    end
endmodule
