// Modbus-RTU frame detector: characters from uart_rx -> SOF / BYTE / EOF events (docs/event_format.md), docs/frame_detector.md.
//
// Frames are delimited by silence only. A character with a parity error, a framing error or a break is a BYTE with flags and
// the frame goes on. The first character after an EOF (or after reset) is a new frame: SOF then BYTE, one event per clock.
//
// Gap = idle time from the end of the previous character (char_end) to the next start edge, counted in two units:
//   tick16 (1/16 bit of the local baud rate) for the character-time thresholds  t1.5 = 24 * cb, t3.5 = 56 * cb ticks,
//     cb = 10 + parity + second stop bit;
//   tick_us for the fixed thresholds above 19200 baud (750 / 1750 us) and for the register overrides (16 bit, us, 0 = auto,
//     independent per threshold).
//   char_end is the 7th tick16 after uart_rx's valid (valid is at tick 9 of the last stop bit, the bit ends at tick 16);
//   the µs counter is latched there as the EOF timestamp. Both are quantized to the tick16 grid (up to 1/16 bit).
//   gap >  t1.5 and gap < t3.5  -> BYTE.gap_violation_before (the frame continues)
//   gap >= t3.5                 -> EOF (emitted as soon as the counter gets there, before the next SOF)
//   The counters only run while the synchronized line is high and uart_rx is not receiving, so silence means idle-high
//   time: a break (line held low) pauses them and a noise glitch delays EOF by about its own width. A break therefore
//   closes the frame t3.5 after the line returns high; the EOF timestamp stays at the end of the last character.
// Config (cb, fixed/char mode, overrides) follows the live inputs while no frame is open and no character is being
//   received, and is frozen from every start_edge on: a change takes effect at the next character (uart_rx latches
//   line_cfg per character the same way).
// bus_idle: the one safe "bus is free" signal (tx_path waits for it): no frame open, no character being received, line high, AND the bus
//   has been seen silent for at least t3.5 since reset: `quiet` is 0 after reset (and at FPGA power-up, all registers 0) and is set by the
//   first EOF or by t3.5 of continuous line-high silence with no character at all (cold start). In the cold phase the gap counters run
//   from reset and restart whenever the synchronized line is low (a character or glitch always makes it low first). After the first EOF
//   the old rule applies (bus_idle follows the EOF).
//   The cold t3.5 uses the configuration live during the silence: write BAUD_CFG / LINE_CFG while the core is held in reset (Phase 5).
// line_low_long: the synchronized line has been low for >= t3.5 (same threshold logic, live-tracked config when idle):
//   a stuck-low bus (short, swapped A/B, missing bias) must not be silent. Clears the clock after the line is high again.
//   A normal character is low for at most 9 bit times, far below t3.5; with a tiny override it can trigger.
// Event interface: ev_valid / ev_word, valid only (no ready; the FIFO takes one push per clock and counts drops). At most one
//   event per clock. ev_dropped (from the FIFO, 1 clock) sets overflow_in_frame when a frame is open.
// own_tx (level from tx_path) is latched at start_edge: the character is flagged own_tx when our transmitter was on then.
// All state encodings are such that all-zero registers (FPGA power-up without reset) mean idle, no frame.
module frame_detector #(
    parameter CLK_HZ = 100_000_000
) (
    input  wire        clk,
    input  wire        rst,             // synchronous, active high
    // uart_rx
    input  wire        rxd_s,           // synchronized line
    input  wire        busy,
    input  wire        start_edge,
    input  wire        valid,
    input  wire [7:0]  data,
    input  wire        parity_err,
    input  wire        framing_err,
    input  wire        brk,
    // time base
    input  wire        tick16,
    input  wire        tick_us,
    input  wire [39:0] ts,
    // configuration (live)
    input  wire [2:0]  line_cfg,
    input  wire [31:0] baud_inc,
    input  wire [15:0] t15_ovr,
    input  wire [15:0] t35_ovr,
    // other
    input  wire        own_tx,
    input  wire        ev_dropped,
    output wire        ev_valid,
    output wire [63:0] ev_word,
    output wire        bus_idle,
    output reg         line_low_long
);
    localparam [3:0]  TYPE_SOF = 4'd1, TYPE_BYTE = 4'd2, TYPE_EOF = 4'd3;
    localparam [15:0] T15_FIXED_US = 16'd750, T35_FIXED_US = 16'd1750;      // Modbus serial line spec, above 19200 baud
    localparam [11:0] MIN_BYTES = 12'd4, MAX_BYTES = 12'd256, COUNT_MAX = 12'hFFF;
    localparam [2:0]  CHAR_END_TICKS = 3'd7;                                // valid -> end of the last stop bit

    // baud_inc above this selects the fixed timings: 19200 baud + 1/128 (0.8 %, more than the 0.5 % baud error)
    // lint waiver (documented, SPEC 3): a CLK_HZ override reaches the module as a 32-bit constant, the arithmetic is 64-bit
    // verilator lint_off WIDTHEXPAND
    localparam [63:0] CLK64 = CLK_HZ;
    // verilator lint_on WIDTHEXPAND
    function [31:0] inc_for(input [31:0] baud);
        reg [63:0] n;
        begin
            n = 64'd16 * {32'd0, baud};
            n = (n << 32) + (CLK64 >> 1);
            n = n / CLK64;
            inc_for = n[31:0];
        end
    endfunction
    localparam [31:0] INC_19200 = inc_for(32'd19200);
    localparam [31:0] INC_FIXED = INC_19200 + (INC_19200 >> 7);

    reg         in_frame;               // a frame is open: set by a valid, cleared when its EOF is emitted

    // ---- configuration: live while idle, frozen from start_edge ---------------------------------------------------------
    reg  [1:0]  l_x;                    // parity enabled + second stop bit: cb = 10 + l_x
    reg         l_fixed;
    reg  [15:0] l_o15, l_o35;
    wire        par_en = (line_cfg[1:0] == 2'd1) | (line_cfg[1:0] == 2'd2);
    wire        track  = start_edge | (~in_frame & ~busy & ~valid);

    wire [10:0] t15_c = (l_x == 2'd0) ? 11'd240 : (l_x == 2'd1) ? 11'd264 : 11'd288;   // 24 * cb
    wire [10:0] t35_c = (l_x == 2'd0) ? 11'd560 : (l_x == 2'd1) ? 11'd616 : 11'd672;   // 56 * cb

    // ---- gap counters --------------------------------------------------------------------------------------------------
    reg         armed;                 // char_end seen since the last valid: the gap counters mean something
    reg         ce_pend;
    reg  [2:0]  ce_n;
    reg  [10:0] g16;
    reg  [15:0] gus;
    reg         quiet;                 // t3.5 of silence seen since reset (cold start), or an EOF
    wire        cold   = ~quiet & ~in_frame;       // cold start: no character yet (in_frame stays set from the first valid to the first EOF)
    wire        cnt_en = (armed | cold) & rxd_s & ~busy;
    // The counters see cnt_en and the cold-start clear one clock late (timing, Phase 4.1): they pause / resume one clock after the line changes. A tick16 that
    // falls in that clock is counted (or not) where it was not (or was) before: the gap count is still within +-1 counting unit of the true gap (ticks are >= 6 clocks apart).
    reg         cnt_en_q, cold_clr_q;
    // ts_end (40 flops) is captured one clock after char_end (Phase 5 timing: the enable has a large fan-out); the stamp is up to one tick_us later,
    // far inside the EOF timestamp tolerance (the char_end tick16 grid is up to 1/16 bit). The gap counters are cleared at char_end itself.
    reg         ts_end_en;
    wire        ce_done = ce_pend & tick16 & (ce_n == 3'd1);

    wire ge35 = (l_o35 != 16'd0) ? (gus >= l_o35) : l_fixed ? (gus >= T35_FIXED_US) : (g16 >= t35_c);
    wire gt15 = (l_o15 != 16'd0) ? (gus >  l_o15) : l_fixed ? (gus >  T15_FIXED_US) : (g16 >  t15_c);

    // ---- line-low timer (line_low_long) --------------------------------------------------------------------------------
    reg  [10:0] lo16;
    reg  [15:0] lous;
    wire lge35 = (l_o35 != 16'd0) ? (lous >= l_o35) : l_fixed ? (lous >= T35_FIXED_US) : (lo16 >= t35_c);

    // ---- frame / event state -------------------------------------------------------------------------------------------
    reg  [39:0] ts_start, ts_end;
    reg         own_l, viol_l, bviol;
    reg         p_sof, p_byte, p_byte2, eof_r;
    reg  [11:0] count;
    reg         any_par, any_frm, any_gv, ovf;
    wire        crc_ok;
    // lint waiver: only the residual check (crc_ok) is used, not the CRC value
    // verilator lint_off UNUSEDSIGNAL
    wire [15:0] crc_value;
    // verilator lint_on UNUSEDSIGNAL

    // The counters only advance while idle, so ge35 becomes true only while idle (before the next start edge is seen). While a
    // character is being received a changed ge35 can only come from the new character's config having been latched at its
    // start_edge: the gap before it is judged with the previous character's thresholds, so no EOF decision is taken then.
    wire eof_cond = in_frame & armed & ge35 & ~valid & ~busy;
    wire [11:0] count_n = (count == COUNT_MAX) ? count : count + 12'd1;

    crc16_modbus u_crc (
        .clk(clk), .rst(rst), .clear(~in_frame), .valid(valid), .data(data), .crc(crc_value), .ok(crc_ok)
    );

    assign bus_idle = quiet & ~in_frame & ~busy & ~valid & rxd_s;
    assign ev_valid = p_sof | p_byte | eof_r;
    assign ev_word  = eof_r ? {TYPE_EOF, 1'b0, ovf, (count > MAX_BYTES), (count < MIN_BYTES), any_gv, any_frm, any_par, crc_ok,
                               count, ts_end}
                    : p_sof ? {TYPE_SOF, 8'd0, 12'd0, ts_start}
                    :         {TYPE_BYTE, 3'd0, own_l, bviol, brk, framing_err, parity_err, 4'd0, data, ts_start};

    always @(posedge clk) begin
        if (rst) begin
            l_x      <= 2'd0;
            l_fixed  <= 1'b0;
            l_o15    <= 16'd0;
            l_o35    <= 16'd0;
            in_frame <= 1'b0;
            quiet    <= 1'b0;
            cnt_en_q <= 1'b0;
            ts_end_en <= 1'b0;
            cold_clr_q <= 1'b0;
            armed    <= 1'b0;
            ce_pend  <= 1'b0;
            ce_n     <= 3'd0;
            g16      <= 11'd0;
            gus      <= 16'd0;
            lo16     <= 11'd0;
            lous     <= 16'd0;
            line_low_long <= 1'b0;
            ts_start <= 40'd0;
            ts_end   <= 40'd0;
            own_l    <= 1'b0;
            viol_l   <= 1'b0;
            bviol    <= 1'b0;
            p_sof    <= 1'b0;
            p_byte   <= 1'b0;
            p_byte2  <= 1'b0;
            eof_r    <= 1'b0;
            count    <= 12'd0;
            any_par  <= 1'b0;
            any_frm  <= 1'b0;
            any_gv   <= 1'b0;
            ovf      <= 1'b0;
        end else begin
            cnt_en_q   <= cnt_en;
            ts_end_en  <= ce_done;
            if (ts_end_en) ts_end <= ts;
            cold_clr_q <= cold & ~rxd_s;

            // configuration
            if (track) begin
                l_x     <= {1'b0, par_en} + {1'b0, line_cfg[2]};
                l_fixed <= (baud_inc > INC_FIXED);
                l_o15   <= t15_ovr;
                l_o35   <= t35_ovr;
            end

            // start edge: timestamp, own_tx and gap classification of this (candidate) character. Not while the events of the
            // previous character are being emitted (a real start edge cannot come that early; a glitch is simply not stamped).
            if (start_edge & ~(valid | p_sof | p_byte | p_byte2)) begin
                ts_start <= ts;
                own_l    <= own_tx;
                viol_l   <= in_frame & armed & gt15;       // a gap >= t3.5 has closed the frame already (in_frame is 0 by now)
            end

            // gap counters: restart at char_end, then count idle-high time
            if (valid) begin
                armed   <= 1'b0;
                ce_pend <= 1'b1;
                ce_n    <= tick16 ? CHAR_END_TICKS - 3'd1 : CHAR_END_TICKS;   // this clock's tick is already #1
            end else if (ce_pend & tick16) begin
                if (ce_n == 3'd1) begin
                    ce_pend <= 1'b0;
                    armed   <= 1'b1;
                end else begin
                    ce_n <= ce_n - 3'd1;
                end
            end
            if (ce_done) begin
                g16    <= 11'd0;
                gus    <= 16'd0;
            end else if (cold_clr_q) begin                   // cold start: the silence restarts whenever the line is low (busy implies it)
                g16    <= 11'd0;
                gus    <= 16'd0;
            end else if (cnt_en_q) begin
                if (tick16 && g16 != 11'h7FF)   g16 <= g16 + 11'd1;
                if (tick_us && gus != 16'hFFFF) gus <= gus + 16'd1;
            end

            // line-low timer
            if (rxd_s) begin
                lo16 <= 11'd0;
                lous <= 16'd0;
            end else begin
                if (tick16 && lo16 != 11'h7FF)   lo16 <= lo16 + 11'd1;
                if (tick_us && lous != 16'hFFFF) lous <= lous + 16'd1;
            end
            line_low_long <= ~rxd_s & lge35;

            // events: SOF (first character of a frame) then BYTE, or BYTE alone; EOF at the end of the silence
            p_sof   <= 1'b0;
            p_byte  <= p_byte2;
            p_byte2 <= 1'b0;
            eof_r   <= eof_cond;
            if (eof_cond)
                in_frame <= 1'b0;
            if (eof_cond | (cold & cnt_en_q & ge35))               // first EOF, or t3.5 of silence from reset
                quiet <= 1'b1;

            if (valid) begin
                in_frame <= 1'b1;
                if (!in_frame) begin
                    count   <= 12'd1;
                    any_par <= parity_err;
                    any_frm <= framing_err;
                    any_gv  <= 1'b0;
                    bviol   <= 1'b0;
                    ovf     <= 1'b0;
                    p_sof   <= 1'b1;
                    p_byte2 <= 1'b1;
                end else begin
                    count   <= count_n;
                    any_par <= any_par | parity_err;
                    any_frm <= any_frm | framing_err;
                    any_gv  <= any_gv | viol_l;
                    bviol   <= viol_l;
                    p_byte  <= 1'b1;
                end
            end
            if (ev_dropped & in_frame)
                ovf <= 1'b1;
        end
    end
endmodule
