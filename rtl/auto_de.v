// Automatic driver-enable (DE) for the RS-485 transceiver, docs/auto_de.md.
//
// tx_path raises `req` when it has decided to transmit and holds it until the last character has been accepted by uart_tx.
//   * DE (de_core) rises in the clock req is seen. After `lead` tick16 (1/16 bit) lead_done is high: tx_path presents the first character
//     only then. uart_tx starts a character on the next tick16 after it accepts it, so DE-rise -> start bit is in [lead, lead + 1] ticks.
//   * DE stays high while req or uart_tx.busy: between the characters of a frame it cannot drop, whatever the data pattern.
//   * When req and busy are both low after at least one character, the tail runs: DE falls `tail` tick16 after the end of the last stop
//     bit (busy falls at that tick16; tail 0 = the clock after). If req is withdrawn before any character was sent (back-off, abort in
//     the lead) DE falls at once, without a tail.
//   * lead and tail are taken when req rises (tail is latched, lead is loaded into the counter): a register change takes effect at the
//     next frame. A new req during the tail keeps DE high, cancels the tail and skips the lead (DE is already on).
// All registers reset to 0 and 0 is the idle state (DE off), so an FPGA that powers up with every register 0 has DE low.
// The pin-level gate (DE = de_core & mode == ADAPTER) is in tx_path, not here.
module auto_de (
    input  wire       clk,
    input  wire       rst,          // synchronous, active high
    input  wire       tick16,
    input  wire [7:0] lead,         // tick16 units (1/16 bit), 0..255
    input  wire [7:0] tail,
    input  wire       req,
    input  wire       busy,         // uart_tx: a character is on the line or waiting for its tick
    output wire       de_core,
    output wire       lead_done     // DE is on and the lead has elapsed: characters may be presented
);
    reg       de_r;
    reg       lead_ok;
    reg       used;                 // a character has been sent since req rose
    reg       tail_run;
    reg [7:0] cnt;                  // lead, then tail: counts down in tick16
    reg [7:0] lat_tail;

    assign de_core   = de_r;
    assign lead_done = de_r & lead_ok & ~tail_run;

    always @(posedge clk) begin
        if (rst) begin
            de_r     <= 1'b0;
            lead_ok  <= 1'b0;
            used     <= 1'b0;
            tail_run <= 1'b0;
            cnt      <= 8'd0;
            lat_tail <= 8'd0;
        end else if (req && !de_r) begin                        // DE on, start the lead
            de_r     <= 1'b1;
            lead_ok  <= (lead == 8'd0);
            used     <= 1'b0;
            tail_run <= 1'b0;
            cnt      <= lead;
            lat_tail <= tail;
        end else if (de_r) begin
            if (busy) used <= 1'b1;
            if (req && tail_run) begin                          // re-request during the tail: DE stays on, no lead
                tail_run <= 1'b0;
                lat_tail <= tail;
            end else if (!req && !busy && !used) begin          // withdrawn before any character: off, no tail
                de_r    <= 1'b0;
                lead_ok <= 1'b0;
            end else if (!lead_ok) begin                        // lead
                if (tick16) begin
                    cnt <= cnt - 8'd1;
                    if (cnt == 8'd1) lead_ok <= 1'b1;
                end
            end else if (!tail_run) begin
                if (!req && !busy) begin                        // the last character has ended
                    if (lat_tail == 8'd0) begin
                        de_r    <= 1'b0;
                        lead_ok <= 1'b0;
                    end else begin
                        tail_run <= 1'b1;
                        cnt      <= lat_tail;
                    end
                end
            end else if (tick16) begin                          // tail
                cnt <= cnt - 8'd1;
                if (cnt == 8'd1) begin
                    de_r     <= 1'b0;
                    lead_ok  <= 1'b0;
                    tail_run <= 1'b0;
                end
            end
        end
    end
endmodule
