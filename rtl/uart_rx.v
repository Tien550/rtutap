// UART receiver: 8 data bits, parity none/even/odd, 1 or 2 stop bits, 16x oversampling.
//
// Every bit is the 3-sample majority of the ticks 7, 8, 9 after the bit's nominal start (tick 0 = the tick counter
// reset at the falling edge), i.e. around the bit centre. line_cfg is latched at the start edge:
//   line_cfg[1:0] parity: 0 none, 1 even, 2 odd (3 = none)      line_cfg[2] 1 = two stop bits
//
// start_edge: one-clock pulse ~3 clocks after a falling edge of rxd, fired ONLY while the receiver is idle and hunting
//   for a start bit (never on edges inside a character). It is not qualified: a glitch shorter than half a bit also
//   fires it and then produces no valid. Latch a timestamp on every start_edge; a valid always belongs to the last one.
// valid: one-clock pulse at the centre of the last stop bit; data / parity_err / framing_err / brk are held until the
//   next valid. brk = every bit of the character incl. the stop bit(s) read low (data 0, framing_err set, parity_err 0).
// Start detection is edge-triggered (rxd was high, now low), so after a framing error, a break or a reset the receiver
//   produces nothing more until the line has been high again: a line held low through reset yields no character.
// rxd_s: the synchronized line, exactly rxd delayed by two clocks. It is not reset (see below). frame_detector uses it to
//   pause its idle timers while the line is low, so the design has a single synchronizer for rxd.
// A start bit that does not hold low at its centre (majority) is dropped and the receiver goes back to hunting;
//   a real start edge inside that ~9/16 bit window is missed.
module uart_rx (
    input  wire       clk,
    input  wire       rst,          // synchronous, active high
    input  wire       tick16,       // 16x baud tick from baud_gen
    input  wire       rxd,          // asynchronous serial input, idle high
    input  wire [2:0] line_cfg,
    output reg        start_edge,
    output reg        valid,
    output reg  [7:0] data,
    output reg        parity_err,
    output reg        framing_err,
    output reg        brk,
    output wire       busy,         // high from start_edge until valid / false-start drop
    output wire       rxd_s         // rxd after the 2-FF synchronizer (2 clocks late): the one synchronized copy of the line
);
    reg       recv;                         // 0 = idle / hunting for a start edge, 1 = receiving a character
    reg       rx_s1, rx_s2, rx_q;           // 2-FF synchronizer + edge-detect delay
    reg [3:0] tc;                           // ticks since the start edge, wraps once per bit
    reg [3:0] bc;                           // bit index: 0 start, 1..8 data, 9 parity (if enabled), then stop bit(s)
    reg       par_en, par_odd, stop2;       // line_cfg latched at the start edge
    reg       s7, s8;                       // samples at ticks 7 and 8; the sample at tick 9 is rx_s2 itself
    reg [7:0] sh;
    reg       pbit, frm, all_low;

    wire       falling  = rx_q & ~rx_s2;
    wire [3:0] tc_n     = tc + 4'd1;
    wire       vote     = (s7 & s8) | (s7 & rx_s2) | (s8 & rx_s2);
    wire [3:0] stop1_bc = par_en ? 4'd10 : 4'd9;
    wire [3:0] last_bc  = stop1_bc + {3'b000, stop2};
    wire       exp_par  = par_odd ? ~(^sh) : (^sh);
    wire       frm_n    = frm | ~vote;
    wire       brk_n    = all_low & ~vote;

    assign busy  = recv;
    assign rxd_s = rx_s2;

    // The synchronizer is deliberately NOT reset: it keeps tracking rxd during reset, so a line held low through reset
    // is already seen as low when reset ends (no falling edge) instead of looking like a fresh start edge.
    always @(posedge clk) begin
        rx_s1 <= rxd;
        rx_s2 <= rx_s1;
        rx_q  <= rx_s2;
    end

    always @(posedge clk) begin
        if (rst) begin
            recv        <= 1'b0;
            start_edge  <= 1'b0;
            valid       <= 1'b0;
            data        <= 8'd0;
            parity_err  <= 1'b0;
            framing_err <= 1'b0;
            brk         <= 1'b0;
        end else begin
            start_edge <= 1'b0;
            valid      <= 1'b0;

            if (!recv) begin
                if (falling) begin
                    recv       <= 1'b1;
                    start_edge <= 1'b1;
                    tc         <= 4'd0;
                    bc         <= 4'd0;
                    par_en     <= (line_cfg[1:0] == 2'd1) | (line_cfg[1:0] == 2'd2);
                    par_odd    <= (line_cfg[1:0] == 2'd2);
                    stop2      <= line_cfg[2];
                    frm        <= 1'b0;
                    all_low    <= 1'b1;
                end
            end else begin
                if (tick16) begin
                    tc <= tc_n;
                    if (tc_n == 4'd7) s7 <= rx_s2;
                    if (tc_n == 4'd8) s8 <= rx_s2;
                    if (tc == 4'd15)  bc <= bc + 4'd1;
                    if (tc_n == 4'd9) begin                         // vote for bit bc
                        if (bc == 4'd0) begin
                            if (vote) recv <= 1'b0;                 // false start
                        end else if (bc <= 4'd8) begin
                            sh <= {vote, sh[7:1]};
                            if (vote) all_low <= 1'b0;
                        end else if (par_en && bc == 4'd9) begin
                            pbit <= vote;
                            if (vote) all_low <= 1'b0;
                        end else begin                              // stop bit
                            frm <= frm_n;
                            if (vote) all_low <= 1'b0;
                            if (bc == last_bc) begin
                                valid       <= 1'b1;
                                data        <= sh;
                                framing_err <= frm_n;
                                brk         <= brk_n;
                                parity_err  <= par_en & (pbit != exp_par) & ~brk_n;
                                recv        <= 1'b0;
                            end
                        end
                    end
                end
            end
        end
    end
endmodule
