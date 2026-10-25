// Testbench top for tx_path: the whole transmit/receive chain of the Phase 1-4 modules on a modelled half-duplex RS-485 pair, with its own
// clock (see uart_rx_top). Not part of rtutap_core.
//
//   bus line  = remote_rxd & (de ? txd : 1)           wired-AND: the remote node and our driver (when DE is on); space (0) wins
//   rx input  = LOOPBACK ? txd : (line delayed by echo_delay clocks) ^ echo_flip, forced high by echo_mute
//   echo_flip / echo_mute: fault injection on the receive side (corrupted echo, receiver off)
//   events    = frame_detector > tx_path (TX_DONE) ; grant_hold withholds the TX_DONE grant
// lint waiver: unused outputs of timestamp / frame_detector are left open
// verilator lint_off PINCONNECTEMPTY
module tx_top #(
    parameter CLK_PERIOD_PS = 10000,        // even, in ps
    parameter CLK_HZ        = 100_000_000
) (
    output reg         clk,
    input  wire        rst,
    input  wire [31:0] baud_inc,
    input  wire [2:0]  line_cfg,
    input  wire [15:0] t15_ovr,
    input  wire [15:0] t35_ovr,
    input  wire [1:0]  mode,
    input  wire [7:0]  de_lead,
    input  wire [7:0]  de_tail,
    input  wire        echo_check,
    input  wire        wr_en,
    input  wire [7:0]  wr_data,
    input  wire        cmd_send,
    input  wire        cmd_append_crc,
    input  wire        cmd_abort,
    input  wire        cmd_flush,
    input  wire        remote_rxd,          // the other node on the bus, idle high
    input  wire [5:0]  echo_delay,
    input  wire        echo_flip,
    input  wire        echo_mute,
    input  wire        grant_hold,
    // pins and status
    output wire        de,
    output wire        txd,
    output wire        own_tx,
    output wire        bus_idle,
    output wire [2:0]  tx_state,
    output wire [8:0]  fifo_count,
    output wire        st_overflow,
    output wire        st_wr_rejected,
    output wire        st_mode_rejected,
    // merged event stream
    output wire        ev_valid,
    output wire [63:0] ev_word,
    // internals for the monitors
    output wire        de_core,
    output wire        tx_req,
    output wire        tx_busy,
    output wire        tx_char_done,
    output wire        rx_valid,
    output wire [7:0]  rx_data,
    output wire        rx_busy,
    output wire        tick16,
    output wire        tick_us,
    output wire [39:0] ts,
    output wire        line,
    output wire        rx_in
);
    wire        rxd_s, start_edge, parity_err, framing_err, brk;
    // lint waiver: the TS_ROLLOVER event is not used in this bench (12.7 days)
    // verilator lint_off UNUSEDSIGNAL
    wire        det_valid, done_valid, roll_valid;
    wire [63:0] det_word, done_word, roll_word;
    // verilator lint_on UNUSEDSIGNAL
    wire        line_d;
    reg  [63:0] dsr;

    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;  // time unit 1 ns / 1 ps comes from the build (simrun TIMESCALE)

    initial dsr = {64{1'b1}};

    assign line   = remote_rxd & (de ? txd : 1'b1);
    always @(posedge clk) dsr <= {dsr[62:0], line};
    assign line_d = (echo_delay == 6'd0) ? line : dsr[echo_delay - 6'd1];
    assign rx_in  = (mode == 2'b10) ? txd : (echo_mute ? 1'b1 : (line_d ^ echo_flip));

    assign de_core      = u_txp.de_core;
    assign tx_req       = u_txp.req;
    assign tx_busy      = u_txp.tx_busy;
    assign tx_char_done = u_txp.char_done;

    baud_gen #(.ACC_W(32)) u_baud (
        .clk(clk), .rst(rst), .baud_inc(baud_inc), .tick16(tick16)
    );

    uart_rx u_rx (
        .clk(clk), .rst(rst), .tick16(tick16), .rxd(rx_in), .line_cfg(line_cfg),
        .start_edge(start_edge), .valid(rx_valid), .data(rx_data),
        .parity_err(parity_err), .framing_err(framing_err), .brk(brk), .busy(rx_busy), .rxd_s(rxd_s)
    );

    timestamp #(.CLK_HZ(CLK_HZ), .TS_W(40), .TS_INIT(40'd0)) u_ts (
        .clk(clk), .rst(rst), .ev_grant(1'b1),
        .tick_us(tick_us), .ts(ts), .rollover(), .epoch(),
        .ev_valid(roll_valid), .ev_word(roll_word)
    );

    frame_detector #(.CLK_HZ(CLK_HZ)) u_fd (
        .clk(clk), .rst(rst),
        .rxd_s(rxd_s), .busy(rx_busy), .start_edge(start_edge), .valid(rx_valid), .data(rx_data),
        .parity_err(parity_err), .framing_err(framing_err), .brk(brk),
        .tick16(tick16), .tick_us(tick_us), .ts(ts),
        .line_cfg(line_cfg), .baud_inc(baud_inc), .t15_ovr(t15_ovr), .t35_ovr(t35_ovr),
        .own_tx(own_tx), .ev_dropped(1'b0),
        .ev_valid(det_valid), .ev_word(det_word), .bus_idle(bus_idle), .line_low_long()
    );

    tx_path u_txp (
        .clk(clk), .rst(rst), .tick16(tick16), .ts(ts),
        .mode(mode), .line_cfg(line_cfg), .de_lead(de_lead), .de_tail(de_tail), .echo_check(echo_check),
        .wr_en(wr_en), .wr_data(wr_data), .cmd_send(cmd_send), .cmd_append_crc(cmd_append_crc),
        .cmd_abort(cmd_abort), .cmd_flush(cmd_flush),
        .bus_idle(bus_idle), .rx_valid(rx_valid), .rx_data(rx_data), .rx_parity_err(parity_err), .rx_framing_err(framing_err),
        .txd(txd), .de(de), .own_tx(own_tx), .state_o(tx_state), .fifo_count(fifo_count),
        .st_overflow(st_overflow), .st_wr_rejected(st_wr_rejected), .st_mode_rejected(st_mode_rejected),
        .ev_grant(~det_valid & ~grant_hold), .ev_valid(done_valid), .ev_word(done_word)
    );

    assign ev_valid = det_valid | done_valid;
    assign ev_word  = det_valid ? det_word : done_word;
endmodule
