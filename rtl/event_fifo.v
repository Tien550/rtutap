// Event FIFO: 256 x 64-bit events in block RAM (2 x M9K), one push per clock, drop counting and the OVERFLOW event (docs/event_fifo.md).
//
// Push path: in_v / in_word are registered first (pv / pw): the BRAM write and the full / drop decision use the registers, so nothing
// combinational from the event sources reaches the memory. The decision is made one clock after the producer's valid.
//   * not full, no hole pending: the event is written.
//   * full, or a hole is pending (drop_run != 0): the event is DROPPED: drop_run (12 bit, saturating, flag sat) and drop_count (16 bit,
//     saturating) count it and `dropped` pulses (one clock, registered) for frame_detector.ev_dropped.
//   * a hole is pending and there is room: the OVERFLOW event is written first (type 4, flags bit0 = sat, aux = drop_run, timestamp = ts of
//     that clock) and drop_run restarts. An event that arrives in exactly that clock is dropped too and starts the next hole (count 1):
//     nothing is reordered, no marker is lost. Events after the marker are pushed normally.
// Read: `head` is the BRAM output register of address rp: valid two clocks after rp changes. pop (one clock) discards the head when not empty.
// All registers reset to 0 and 0 is the empty FIFO, so an FPGA that powers up with all registers 0 has an empty FIFO.
module event_fifo (
    input  wire        clk,
    input  wire        rst,             // synchronous, active high
    input  wire        in_v,
    input  wire [63:0] in_word,
    input  wire [39:0] ts,              // stamp of the OVERFLOW event
    input  wire        pop,
    input  wire        drop_clr,        // clears drop_count
    output wire [63:0] head,
    output reg         nonempty,        // count != 0, one clock later than `ne`: `head` is valid whenever this is 1 (the RAM read register lags the write by a clock)
    output reg         dropped,         // one clock after a dropped push
    output reg  [15:0] drop_count
);
    localparam [3:0] TYPE_OVERFLOW = 4'd4;

    reg [63:0] mem [0:255];
    reg [63:0] head_r;
    reg [7:0]  wp, rp;
    reg [8:0]  cnt;
    reg        pv;
    reg [63:0] pw;
    reg [11:0] drop_run;
    reg        sat;
    reg        ne;                  // count != 0, registered

    wire        full     = cnt[8];
    wire        ovf_pend = (drop_run != 12'd0);
    wire        mark     = ovf_pend & ~full;
    wire        wr_ev    = pv & ~ovf_pend & ~full;
    wire        drop_ev  = pv & ~wr_ev;
    wire        wr       = wr_ev | mark;
    wire        pop_ok   = pop & ne;
    wire [63:0] marker   = {TYPE_OVERFLOW, 7'd0, sat, drop_run, ts};
    wire [63:0] din      = mark ? marker : pw;

    assign head  = head_r;

    always @(posedge clk) begin
        if (wr) mem[wp] <= din;
        head_r <= mem[rp];
    end

    always @(posedge clk) begin
        if (rst) begin
            wp <= 8'd0;  rp <= 8'd0;  cnt <= 9'd0;  ne <= 1'b0;  nonempty <= 1'b0;
            pv <= 1'b0;
            drop_run <= 12'd0;  sat <= 1'b0;
            dropped <= 1'b0;  drop_count <= 16'd0;
        end else begin
            pv <= in_v;
            pw <= in_word;
            dropped <= drop_ev;

            if (wr)     wp <= wp + 8'd1;
            if (pop_ok) rp <= rp + 8'd1;
            cnt <= cnt + {8'd0, wr} - {8'd0, pop_ok};
            ne       <= wr | (cnt[8:1] != 8'd0) | (cnt[0] & ~pop_ok);       // (cnt + wr - pop_ok) != 0
            nonempty <= ne;

            if (mark) begin
                drop_run <= drop_ev ? 12'd1 : 12'd0;
                sat      <= 1'b0;
            end else if (drop_ev) begin
                if (drop_run != 12'hFFF) drop_run <= drop_run + 12'd1;
                else                     sat      <= 1'b1;
            end

            if (drop_clr)                                drop_count <= 16'd0;
            else if (drop_ev && drop_count != 16'hFFFF)  drop_count <= drop_count + 16'd1;
        end
    end
endmodule
