// Testbench top for frame_detector: baud_gen + uart_rx + timestamp + frame_detector with its own clock (see uart_rx_top), and
// the event merge the Phase 5 core will do: the detector has priority, the TS_ROLLOVER event waits for ev_grant (= no detector
// event this clock, and grant_hold low). Not part of rtutap_core.
module fd_top #(
    parameter CLK_PERIOD_PS = 10000,        // even, in ps
    parameter CLK_HZ        = 100_000_000,
    parameter TS_W          = 40,
    parameter [31:0] TS_INIT_HI = 32'd0,    // TS_INIT in two halves (see timestamp_top)
    parameter [31:0] TS_INIT_LO = 32'd0
) (
    output reg         clk,
    input  wire        rst,
    input  wire [31:0] baud_inc,
    input  wire        rxd,
    input  wire [2:0]  line_cfg,
    input  wire [15:0] t15_ovr,
    input  wire [15:0] t35_ovr,
    input  wire        own_tx,
    input  wire        ev_dropped,
    input  wire        grant_hold,          // 1 = withhold the grant from the TS_ROLLOVER event
    // merged event stream
    output wire        ev_valid,
    output wire [63:0] ev_word,
    output wire        det_valid,           // detector event only
    output wire        roll_valid,          // TS_ROLLOVER event only
    // detector status
    output wire        bus_idle,
    output wire        line_low_long,
    // uart_rx / time base, for the monitors
    output wire        start_edge,
    output wire        valid,
    output wire [7:0]  data,
    output wire        busy,
    output wire        rxd_s,
    output wire        tick16,
    output wire        tick_us,
    output wire [TS_W-1:0] ts,
    output wire        rollover,
    output wire [11:0] epoch
);
    // -G overrides arrive as unsized 32-bit constants: no concatenation, and the width lint is waived for this one line
    // verilator lint_off WIDTHEXPAND
    localparam [63:0] TS_INIT = 64'd4294967296 * TS_INIT_HI + TS_INIT_LO;
    // verilator lint_on WIDTHEXPAND

    wire        parity_err, framing_err, brk;
    wire [63:0] det_word, roll_word;
    wire [39:0] ts40 = {{(40 - TS_W){1'b0}}, ts};

    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    baud_gen #(.ACC_W(32)) u_baud (
        .clk(clk), .rst(rst), .baud_inc(baud_inc), .tick16(tick16)
    );

    uart_rx u_rx (
        .clk(clk), .rst(rst), .tick16(tick16), .rxd(rxd), .line_cfg(line_cfg),
        .start_edge(start_edge), .valid(valid), .data(data),
        .parity_err(parity_err), .framing_err(framing_err), .brk(brk), .busy(busy), .rxd_s(rxd_s)
    );

    timestamp #(.CLK_HZ(CLK_HZ), .TS_W(TS_W), .TS_INIT(TS_INIT[TS_W-1:0])) u_ts (
        .clk(clk), .rst(rst), .ev_grant(~det_valid & ~grant_hold),
        .tick_us(tick_us), .ts(ts), .rollover(rollover), .epoch(epoch),
        .ev_valid(roll_valid), .ev_word(roll_word)
    );

    frame_detector #(.CLK_HZ(CLK_HZ)) u_fd (
        .clk(clk), .rst(rst),
        .rxd_s(rxd_s), .busy(busy), .start_edge(start_edge), .valid(valid), .data(data),
        .parity_err(parity_err), .framing_err(framing_err), .brk(brk),
        .tick16(tick16), .tick_us(tick_us), .ts(ts40),
        .line_cfg(line_cfg), .baud_inc(baud_inc), .t15_ovr(t15_ovr), .t35_ovr(t35_ovr),
        .own_tx(own_tx), .ev_dropped(ev_dropped),
        .ev_valid(det_valid), .ev_word(det_word), .bus_idle(bus_idle), .line_low_long(line_low_long)
    );

    assign ev_valid = det_valid | roll_valid;
    assign ev_word  = det_valid ? det_word : roll_word;
endmodule
