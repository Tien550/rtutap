// Free-running microsecond counter with rollover event.
//
// tick_us: one-clock pulse once per microsecond on average. A Bresenham phase accumulator adds INC and subtracts MOD
//   when it passes MOD, with INC/MOD = 1e6/CLK_HZ reduced by their gcd: exact on average for every integer CLK_HZ >= 1 MHz
//   (12, 48, 100 MHz reduce to a plain divide-by-12/48/100 counter; 12.288 MHz is 125 ticks per 1536 clocks), tick spacing is
//   floor or ceil of CLK_HZ / 1e6 clocks. CLK_HZ below 1 MHz is not supported (more than one tick per clock).
// ts: TS_W-bit counter (40 in the product: 2^40 us = 12.7 days), incremented on tick_us, TS_INIT after reset.
//   The origin is arbitrary (reset); only differences are meaningful.
// rollover: one-clock pulse in the clock where ts shows 0 after counting up from all ones. epoch counts the rollovers since
//   reset (the first rollover makes it 1), 12 bits, wrapping.
// TS_ROLLOVER event (docs/event_format.md: type 5, flags 0, aux = epoch, timestamp 0): created at every rollover and held
//   until ev_grant is high; ev_valid is combinational (pending & ev_grant), so the consumer sees it in the clock it grants.
//   A lower-priority producer waits for the grant instead of a stall: the core grants it when no other event is valid.
//   A second rollover while one is still pending merges into it (the event then carries the newest epoch); with
//   TS_W = 40 that needs a grant withheld for 12.7 days. TS_W < 40 exists for tests only (the upper ts bits are 0).
module timestamp #(
    parameter CLK_HZ = 100_000_000,
    parameter TS_W   = 40,
    parameter [TS_W-1:0] TS_INIT = {TS_W{1'b0}}
) (
    input  wire            clk,
    input  wire            rst,         // synchronous, active high
    input  wire            ev_grant,
    output reg             tick_us,
    output wire [TS_W-1:0] ts,
    output reg             rollover,
    output wire [11:0]     epoch,
    output wire            ev_valid,
    output wire [63:0]     ev_word
);
    localparam TICK_HZ = 1_000_000;
    localparam [3:0] TYPE_TS_ROLLOVER = 4'd5;

    function integer gcd(input integer a, input integer b);
        integer x, y, t;
        begin
            x = a;
            y = b;
            while (y != 0) begin
                t = x % y;
                x = y;
                y = t;
            end
            gcd = x;
        end
    endfunction

    function integer clog2(input integer v);
        integer i;
        begin
            clog2 = 0;
            for (i = 1; i < v; i = i * 2)
                clog2 = clog2 + 1;
        end
    endfunction

    localparam G   = gcd(CLK_HZ, TICK_HZ);
    localparam INC = TICK_HZ / G;
    localparam MOD = CLK_HZ / G;
    localparam AW  = clog2(MOD + INC);      // the sum acc + INC stays below MOD + INC
    localparam [AW-1:0] INC_V = INC[AW-1:0];
    localparam [AW-1:0] MOD_V = MOD[AW-1:0];

    reg  [AW-1:0]   acc;
    reg  [TS_W-1:0] ts_r;
    reg  [11:0]     epoch_r;
    reg             pend;

    wire [AW-1:0] sum  = acc + INC_V;
    wire          wrap = (sum >= MOD_V);
    wire          roll = tick_us & (&ts_r);

    assign ts       = ts_r;
    assign epoch    = epoch_r;
    assign ev_valid = pend & ev_grant;
    assign ev_word  = {TYPE_TS_ROLLOVER, 8'd0, epoch_r, 40'd0};

    always @(posedge clk) begin
        if (rst) begin
            acc      <= {AW{1'b0}};
            tick_us  <= 1'b0;
            ts_r     <= TS_INIT;
            rollover <= 1'b0;
            epoch_r  <= 12'd0;
            pend     <= 1'b0;
        end else begin
            acc      <= wrap ? sum - MOD_V : sum;
            tick_us  <= wrap;
            rollover <= roll;
            if (tick_us)
                ts_r <= ts_r + 1'b1;
            if (roll)
                epoch_r <= epoch_r + 12'd1;
            pend <= (pend & ~ev_grant) | roll;
        end
    end
endmodule
