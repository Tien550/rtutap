// rtutap_core: the whole RS-485 Modbus-RTU tap (docs/rtutap_core.md, register map docs/registers.md).
//
//   rs485_rxd -> uart_rx -> frame_detector -> event merge -> event_fifo -> regs (EVENT_LO / HI) -> CPU
//   regs -> tx_path (TX_FIFO / TX_CTRL) -> uart_tx + auto_de -> rs485_txd, rs485_de
//
// Mode: mode_ctrl (hardware switches PIN_21 / PIN_22, else CTRL.mode) gives `mode_applied`; `mode_eff = run ? mode_applied : SNIFF` is what tx_path, the LOOPBACK mux and the TX hold see.
//
// run (CTRL bit 0) = 0 holds everything except `regs` in reset (one clock delayed, registered) and forces the mode seen by tx_path to SNIFF
// at once, so the DE gate is `de_core & run & mode_applied == ADAPTER`: a combinational AND of flops (proved for every internal state by
// scripts/prove_de.sh core). rs485_de is tx_path's gated pin output with no logic in between.
// LOOPBACK (mode 10): the transmitter feeds the receiver internally, the transceiver stays disabled (DE gate).
// Event merge: frame_detector > TX_DONE > TS_ROLLOVER (the grants of docs/timestamp.md); the merged event goes into event_fifo, which
// registers it. OVERFLOW events are made inside event_fifo.
module rtutap_core #(
    parameter [31:0] CLK_HZ = 32'd100_000_000,
    parameter integer MODE_PRE_BITS = 14,               // mode switch debounce: LFSR prescaler width ...
    parameter integer MODE_DEB_TICKS = (CLK_HZ / 50 + (2 ** MODE_PRE_BITS - 1) / 2) / (2 ** MODE_PRE_BITS - 1)    // ... and stable ticks (20 ms); tests override them
) (
    input  wire        clk,
    input  wire        rst,             // synchronous, active high
    // RS-485 side
    input  wire        rs485_rxd,
    output wire        rs485_txd,
    output wire        rs485_de,
    // mode switches (PIN_21 / PIN_22) and button SW2 (PIN_29), asynchronous, pull-ups outside (docs/mode_ctrl.md)
    input  wire [1:0]  mode_sw,         // {PIN_22, PIN_21}: 11 SNIFF, 01 ADAPTER, 10 LOOPBACK, 00 software (CTRL.mode)
    input  wire        sw2_pin,         // 0 = pressed
    // register bus (regs.v)
    input  wire [3:0]  addr,
    input  wire [31:0] wdata,
    input  wire        we,
    input  wire        re,
    output wire [31:0] rdata,
    output wire        ready,
    // interrupts (level): [0] events available, [1] fault
    output wire [1:0]  irq
);
    // ---- registers -------------------------------------------------------------------------------------------------------------
    wire        run, echo_off;
    wire [1:0]  ctrl_mode;
    wire [31:0] baud_inc;
    wire [2:0]  line_cfg;
    wire [15:0] t15_ovr, t35_ovr;
    wire [7:0]  de_lead, de_tail;
    wire        tx_wr_en, tx_send, tx_append, tx_abort, tx_flush, ev_pop, drop_clr;
    wire [7:0]  tx_wr_data;

    // ---- core reset (registered) and the mode tx_path sees ---------------------------------------------------------------------
    reg         core_rst;
    wire [1:0]  mode_applied, sw_db;
    wire        mode_abort, mode_pending, btn_pressed, tx_idle;
    wire [1:0]  mode_eff = run ? mode_applied : 2'b00;
    always @(posedge clk) core_rst <= rst | ~run;

    // lint waiver: the formal-check outputs are for scripts/prove_de.sh only
    // verilator lint_off PINCONNECTEMPTY
    mode_ctrl #(.CLK_HZ(CLK_HZ), .PRE_BITS(MODE_PRE_BITS), .DEB_TICKS(MODE_DEB_TICKS)) u_mc (
        .clk(clk), .rst(rst), .sw_pins(mode_sw), .btn_pin(sw2_pin), .ctrl_mode(ctrl_mode), .tx_idle(tx_idle),
        .mode_applied(mode_applied), .abort_req(mode_abort), .sw_db(sw_db), .pending(mode_pending), .btn_pressed(btn_pressed),
        .chk_next_ok(), .chk_desired_ok()
    );
    // verilator lint_on PINCONNECTEMPTY

    // ---- time base, receiver ---------------------------------------------------------------------------------------------------
    wire        tick16, tick_us;
    wire [39:0] ts;
    wire        tx_txd;
    wire        rx_in = (mode_eff == 2'b10) ? tx_txd : rs485_rxd;
    wire        rxd_s, rx_start_edge, rx_valid, rx_parity_err, rx_framing_err, rx_brk, rx_busy;
    wire [7:0]  rx_data;

    baud_gen #(.ACC_W(32)) u_baud (.clk(clk), .rst(core_rst), .baud_inc(baud_inc), .tick16(tick16));

    uart_rx u_rx (
        .clk(clk), .rst(core_rst), .tick16(tick16), .rxd(rx_in), .line_cfg(line_cfg),
        .start_edge(rx_start_edge), .valid(rx_valid), .data(rx_data),
        .parity_err(rx_parity_err), .framing_err(rx_framing_err), .brk(rx_brk), .busy(rx_busy), .rxd_s(rxd_s)
    );

    // ---- events ----------------------------------------------------------------------------------------------------------------
    wire        det_v, tx_v, roll_v, bus_idle, line_low, tx_own, ev_dropped;
    wire [63:0] det_word, tx_word, roll_word;

    // lint waiver: rollover / epoch are not used here (the TS_ROLLOVER event carries them)
    // verilator lint_off PINCONNECTEMPTY
    timestamp #(.CLK_HZ(CLK_HZ), .TS_W(40), .TS_INIT(40'd0)) u_ts (
        .clk(clk), .rst(core_rst), .ev_grant(~det_v & ~tx_v),
        .tick_us(tick_us), .ts(ts), .rollover(), .epoch(),
        .ev_valid(roll_v), .ev_word(roll_word)
    );
    // verilator lint_on PINCONNECTEMPTY

    frame_detector #(.CLK_HZ(CLK_HZ)) u_fd (
        .clk(clk), .rst(core_rst),
        .rxd_s(rxd_s), .busy(rx_busy), .start_edge(rx_start_edge), .valid(rx_valid), .data(rx_data),
        .parity_err(rx_parity_err), .framing_err(rx_framing_err), .brk(rx_brk),
        .tick16(tick16), .tick_us(tick_us), .ts(ts),
        .line_cfg(line_cfg), .baud_inc(baud_inc), .t15_ovr(t15_ovr), .t35_ovr(t35_ovr),
        .own_tx(tx_own), .ev_dropped(ev_dropped),
        .ev_valid(det_v), .ev_word(det_word), .bus_idle(bus_idle), .line_low_long(line_low)
    );

    wire [2:0]  tx_state;
    wire [8:0]  tx_count;
    wire        tx_ovf, tx_wrrej, tx_moderej;

    tx_path u_txp (
        .clk(clk), .rst(core_rst), .tick16(tick16), .ts(ts),
        .mode(mode_eff), .line_cfg(line_cfg), .de_lead(de_lead), .de_tail(de_tail), .echo_check(~echo_off),
        .wr_en(tx_wr_en), .wr_data(tx_wr_data), .cmd_send(tx_send), .cmd_append_crc(tx_append),
        .cmd_abort(tx_abort | mode_abort), .cmd_flush(tx_flush),
        .bus_idle(bus_idle), .rx_valid(rx_valid), .rx_data(rx_data), .rx_parity_err(rx_parity_err), .rx_framing_err(rx_framing_err),
        .txd(tx_txd), .de(rs485_de), .own_tx(tx_own), .state_o(tx_state), .fifo_count(tx_count),
        .st_overflow(tx_ovf), .st_wr_rejected(tx_wrrej), .st_mode_rejected(tx_moderej),
        .ev_grant(~det_v), .ev_valid(tx_v), .ev_word(tx_word)
    );

    assign tx_idle = (tx_state == 3'd0);
    // TX hold: the pin idles high unless the effective mode is ADAPTER (LOOPBACK keeps using the raw tx_txd internally). With `rs485_de` this is the pin safety rule
    // proved by scripts/prove_de.sh core: mode_eff != ADAPTER => rs485_de = 0 and rs485_txd = 1, for every internal state.
    assign rs485_txd = tx_txd | (mode_eff != 2'b01);

    // merge: the three valids are mutually exclusive by the grants, so the words are gated and ORed
    wire        in_v    = det_v | tx_v | roll_v;
    wire [63:0] in_word = ({64{det_v}} & det_word) | ({64{tx_v}} & tx_word) | ({64{roll_v}} & roll_word);

    wire [63:0] ev_head;
    wire        ev_nonempty;
    wire [15:0] drop_count;

    event_fifo u_evf (
        .clk(clk), .rst(core_rst), .in_v(in_v), .in_word(in_word), .ts(ts), .pop(ev_pop), .drop_clr(drop_clr),
        .head(ev_head), .nonempty(ev_nonempty), .dropped(ev_dropped), .drop_count(drop_count)
    );

    // ---- register block --------------------------------------------------------------------------------------------------------
    regs #(.CLK_HZ(CLK_HZ)) u_regs (
        .clk(clk), .rst(rst),
        .addr(addr), .wdata(wdata), .we(we), .re(re), .rdata(rdata), .ready(ready),
        .run(run), .mode(ctrl_mode), .echo_off(echo_off), .baud_inc(baud_inc), .line_cfg(line_cfg),
        .t15_ovr(t15_ovr), .t35_ovr(t35_ovr), .de_lead(de_lead), .de_tail(de_tail),
        .tx_wr_en(tx_wr_en), .tx_wr_data(tx_wr_data), .tx_send(tx_send), .tx_append(tx_append), .tx_abort(tx_abort), .tx_flush(tx_flush),
        .ev_head(ev_head), .ev_nonempty(ev_nonempty), .drop_count(drop_count), .ev_dropped(ev_dropped), .ev_pop(ev_pop), .drop_clr(drop_clr),
        .ts(ts), .line_low_long(line_low), .bus_idle(bus_idle), .tx_state(tx_state), .tx_overflow(tx_ovf), .tx_wr_rejected(tx_wrrej),
        .tx_mode_rejected(tx_moderej), .tx_fifo_count(tx_count), .irq(irq),
        .sw_db(sw_db), .mode_applied(mode_applied), .mode_pending(mode_pending), .btn_pressed(btn_pressed)
    );
endmodule
