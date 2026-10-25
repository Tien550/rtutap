// Transmit path: TX FIFO -> optional CRC append -> wait for a silent bus -> uart_tx + auto_de, with echo check and the TX_DONE event.
// docs/tx_path.md, docs/auto_de.md, docs/event_format.md (TX_DONE).
//
// Bus safety (docs/tx_path.md section 1):
//   * the `de` output is `de_core & (mode == ADAPTER)`: one combinational AND of the CPU mode register and the internal DE state, the only
//     driver of the pin. In SNIFF (00), LOOPBACK (10) and the reserved mode (11) it is 0 for every internal state (make prove-de).
//   * the FSM also leaves IDLE only in ADAPTER / LOOPBACK, and uart_tx + auto_de are held in reset while the mode does not allow
//     transmitting, so in SNIFF txd stays high as well.
//   * every register is 0 at power-up: state IDLE, DE off, txd idle high, mode SNIFF.
//
// One frame at a time (store and forward): the CPU writes the bytes into the FIFO (wr_en / wr_data), then pulses cmd_send. Writes while a
// frame is pending are rejected (st_wr_rejected), a 257th byte is dropped (st_overflow) and makes cmd_send refuse the frame; an empty FIFO
// refuses it too. Every cmd_send accepted in ADAPTER / LOOPBACK mode ends with exactly one TX_DONE event (refused ones included, flag
// `aborted`). cmd_send in any other mode is ignored (st_mode_rejected). After the TX_DONE the FIFO and the sticky flags are cleared.
//   WAIT: bus_idle (frame_detector: no frame open, nothing being received, line high, and t3.5 of silence seen since reset) and DE off.
//   LEAD: DE on (auto_de, `lead`); a remote start edge (bus_idle low) before the first character withdraws DE and returns to WAIT
//         (flag backed_off). The first character is presented in the clock where lead_done and bus_idle are both high.
//   CHAR: one character at a time, the next one is presented when the previous one has ended (char_done): one tick16 of idle between
//         characters, and an abort or a collision stops the frame exactly at a character boundary. Data bytes from the FIFO, then,
//         with append_crc, crc[7:0] and crc[15:8] (CRC-16/MODBUS over the data bytes, low byte first).
//   TAIL: wait for DE to fall (auto_de `tail`). DONE: TX_DONE event (pending until ev_grant), then IDLE.
// Echo check (echo_check = 1): the transceiver echo of every character (uart_rx valid / data / errors) is compared with the byte sent.
//   mismatch, an echo with parity / framing error, or an extra character while sending = collision; the echo missing at the end of the
//   character = echo_missing. Either one stops the frame after the current character (aborted, unless it was the last one).
// own_tx: high from the clock the first character is accepted until one tick16 after the last character has ended.
// abort: pulse, effective in every state (WAIT, LEAD: no character is sent; CHAR: the current character is finished; TAIL / DONE /
//   IDLE: nothing to do). A mode change away from ADAPTER / LOOPBACK aborts at once (DE low in the same clock).
// TX_DONE event word (docs/event_format.md): type 6, flags {backed_off, aborted, echo_missing, collision} = bits 3..0, aux = characters
//   sent (CRC included), timestamp = ts at the end of the last stop bit (or at the abort / refusal).
module tx_path (
    input  wire        clk,
    input  wire        rst,             // synchronous, active high
    input  wire        tick16,
    input  wire [39:0] ts,
    // configuration (static while a frame is being sent; latched per frame where it matters)
    input  wire [1:0]  mode,            // 00 SNIFF, 01 ADAPTER, 10 LOOPBACK, 11 reserved (= SNIFF)
    input  wire [2:0]  line_cfg,
    input  wire [7:0]  de_lead,
    input  wire [7:0]  de_tail,
    input  wire        echo_check,
    // CPU side
    input  wire        wr_en,
    input  wire [7:0]  wr_data,
    input  wire        cmd_send,
    input  wire        cmd_append_crc,
    input  wire        cmd_abort,
    input  wire        cmd_flush,
    // frame_detector / uart_rx
    input  wire        bus_idle,
    input  wire        rx_valid,
    input  wire [7:0]  rx_data,
    input  wire        rx_parity_err,
    input  wire        rx_framing_err,
    // outputs
    output wire        txd,
    output wire        de,              // the DE pin: the only gate between the internal state and the bus
    output wire        own_tx,
    output wire [2:0]  state_o,
    output wire [8:0]  fifo_count,
    output reg         st_overflow,
    output reg         st_wr_rejected,
    output reg         st_mode_rejected,
    // TX_DONE event
    input  wire        ev_grant,
    output wire        ev_valid,
    output wire [63:0] ev_word
);
    localparam [2:0] S_IDLE = 3'd0, S_WAIT = 3'd1, S_LEAD = 3'd2, S_CHAR = 3'd3, S_TAIL = 3'd4, S_DONE = 3'd5, S_HOLD = 3'd6;
    localparam [3:0] TYPE_TX_DONE = 4'd6;
    localparam [1:0] MODE_ADAPTER = 2'b01, MODE_LOOPBACK = 2'b10;
    localparam [8:0] FIFO_DEPTH = 9'd256;

    wire mode_adapter = (mode == MODE_ADAPTER);
    wire tx_ok        = mode_adapter | (mode == MODE_LOOPBACK);

    // ---- FIFO (one block RAM, registered read) ----------------------------------------------------------------------------------
    reg [7:0] mem [0:255];
    reg [7:0] wp;                        // write pointer
    reg [8:0] cnt;                       // bytes in the FIFO
    reg [8:0] ri;                        // data bytes of the frame handed to uart_tx so far (read address)
    reg [7:0] rd_data;

    // ---- frame state --------------------------------------------------------------------------------------------------------------
    reg [2:0] state;
    reg [8:0] len;
    reg       append;
    reg [1:0] ph;                        // 0 data, 1 crc low, 2 crc high
    reg       last;                      // the character on the line is the last one
    reg       abort_p;                   // stop after the current character
    reg       trunc;                     // not all bytes were sent
    reg       f_coll, f_echo, f_back;
    reg [8:0] sent;
    reg [7:0] exp_byte;
    reg       exp_pend;                  // the echo of the character on the line has not arrived yet
    reg       own_r, own_tail;
    reg       req;

    // ---- TX_DONE event ------------------------------------------------------------------------------------------------------------
    reg        done_pend;
    reg [39:0] done_ts;
    reg  [3:0] done_flags;
    reg  [8:0] done_aux;

    wire        tx_busy, tx_in_ready, char_done, lead_done, de_core;
    wire [15:0] crc_value;
    wire        uart_rst = rst | ~tx_ok;
    reg         nonempty;            // cnt != 0, kept as a flag (Phase 5 timing: no 9-bit compare in front of the frame-start enables)
    wire        full     = (cnt == FIFO_DEPTH);   // cnt never exceeds FIFO_DEPTH: only cnt[8] is a real input after synthesis

    wire        data_ph   = (ph == 2'd0);
    wire [8:0]  ri_n      = ri + 9'd1;
    wire        more_data = (ri_n != len);
    wire        last_now  = data_ph ? (!more_data && !append) : (ph == 2'd2);
    wire [7:0]  tx_byte   = data_ph ? rd_data : (ph == 2'd1) ? crc_value[7:0] : crc_value[15:8];

    // echo check
    wire        echo_bad   = echo_check && rx_valid && (!exp_pend || rx_data != exp_byte || rx_parity_err || rx_framing_err);
    wire        echo_miss  = echo_check && char_done && exp_pend && !rx_valid;
    // no further character after the one now ending. echo_bad is not in here: the echo of a character arrives >= 5 tick16 before its end, so
    // abort_p (registered from echo_bad) is set long before char_done; leaving the 8-bit compare out keeps it off the feed -> accept path.
    wire        halt       = abort_p || cmd_abort || echo_miss;

    wire        first_go   = (state == S_LEAD) && lead_done && bus_idle && !cmd_abort;
    wire        next_go    = (state == S_CHAR) && char_done && !last && !halt;
    wire        feed       = (first_go | next_go) & tx_ok;
    wire        accept     = feed & tx_in_ready;
    wire        stop_char  = (state == S_CHAR) && char_done && (last || halt);

    uart_tx u_tx (
        .clk(clk), .rst(uart_rst), .tick16(tick16), .line_cfg(line_cfg),
        .in_valid(feed), .in_data(tx_byte), .in_ready(tx_in_ready),
        .txd(txd), .busy(tx_busy), .char_done(char_done)
    );

    auto_de u_de (
        .clk(clk), .rst(uart_rst), .tick16(tick16), .lead(de_lead), .tail(de_tail),
        .req(req), .busy(tx_busy), .de_core(de_core), .lead_done(lead_done)
    );

    // lint waiver: only the CRC value is used, not the residual check
    // verilator lint_off PINCONNECTEMPTY
    // The CRC folds a data byte one clock after it was accepted (registered strobe and data: keeps the CRC XOR network off the accept path);
    // the CRC bytes are presented a whole character later, so the value is ready long before.
    reg       fold_v, fold_clr;
    reg [7:0] fold_d;
    crc16_modbus u_crc (
        .clk(clk), .rst(rst), .clear(fold_clr), .valid(fold_v), .data(fold_d),
        .crc(crc_value), .ok()
    );
    // verilator lint_on PINCONNECTEMPTY

    assign de         = de_core & mode_adapter;
    assign own_tx     = own_r;
    assign state_o    = state;
    assign fifo_count = cnt;
    assign ev_valid   = done_pend & ev_grant;
    assign ev_word    = {TYPE_TX_DONE, 4'd0, done_flags, 3'd0, done_aux, done_ts};

    always @(posedge clk) begin
        if (wr_en && state == S_IDLE && !full) mem[wp] <= wr_data;
        rd_data <= mem[ri[7:0]];
    end

    always @(posedge clk) begin
        if (rst) begin
            wp <= 8'd0;  cnt <= 9'd0;  ri <= 9'd0;  len <= 9'd0;  nonempty <= 1'b0;
            state <= S_IDLE;
            append <= 1'b0;  ph <= 2'd0;  last <= 1'b0;  abort_p <= 1'b0;  trunc <= 1'b0;
            f_coll <= 1'b0;  f_echo <= 1'b0;  f_back <= 1'b0;
            sent <= 9'd0;  exp_byte <= 8'd0;  exp_pend <= 1'b0;
            own_r <= 1'b0;  own_tail <= 1'b0;  req <= 1'b0;
            st_overflow <= 1'b0;  st_wr_rejected <= 1'b0;  st_mode_rejected <= 1'b0;
            done_pend <= 1'b0;  done_ts <= 40'd0;  done_flags <= 4'd0;  done_aux <= 9'd0;
            fold_v <= 1'b0;  fold_clr <= 1'b0;  fold_d <= 8'd0;
        end else begin
            fold_v   <= accept & data_ph;
            fold_clr <= accept & (ri == 9'd0) & data_ph;
            fold_d   <= tx_byte;
            // ---- FIFO write side -----------------------------------------------------------------------------------------------
            if (wr_en) begin
                if (state != S_IDLE)  st_wr_rejected <= 1'b1;
                else if (full)        st_overflow <= 1'b1;
                else begin
                    wp  <= wp + 8'd1;
                    cnt <= cnt + 9'd1;
                    nonempty <= 1'b1;
                end
            end
            if (cmd_flush && state == S_IDLE) begin
                wp <= 8'd0;  cnt <= 9'd0;  nonempty <= 1'b0;
                st_overflow <= 1'b0;  st_wr_rejected <= 1'b0;  st_mode_rejected <= 1'b0;
            end

            if (done_pend && ev_grant) done_pend <= 1'b0;

            // ---- own_tx hold after the last character -------------------------------------------------------------------------
            if (own_tail && tick16) begin
                own_r    <= 1'b0;
                own_tail <= 1'b0;
            end

            // ---- echo check ---------------------------------------------------------------------------------------------------
            if (state == S_CHAR) begin
                if (echo_bad)  f_coll <= 1'b1;
                if (echo_miss) f_echo <= 1'b1;
                if (rx_valid || echo_miss) exp_pend <= 1'b0;
                if (echo_bad || echo_miss) abort_p <= 1'b1;
            end

            // ---- FSM ----------------------------------------------------------------------------------------------------------
            case (state)
                S_IDLE: begin
                    if (cmd_send) begin
                        if (!tx_ok) begin
                            st_mode_rejected <= 1'b1;
                        end else if (!nonempty || st_overflow) begin   // refused: a truncated frame on the bus is worse than none
                            trunc   <= 1'b1;
                            done_ts <= ts;
                            state   <= S_DONE;
                        end else begin
                            len    <= cnt;
                            append <= cmd_append_crc;
                            ri     <= 9'd0;
                            ph     <= 2'd0;
                            sent   <= 9'd0;
                            state  <= S_WAIT;
                        end
                    end
                end
                S_WAIT: begin
                    if (cmd_abort) begin
                        trunc   <= 1'b1;
                        done_ts <= ts;
                        state   <= S_DONE;
                    end else if (bus_idle && !de_core) begin
                        req   <= 1'b1;
                        state <= S_LEAD;
                    end
                end
                S_LEAD: begin
                    if (cmd_abort) begin
                        req     <= 1'b0;
                        trunc   <= 1'b1;
                        done_ts <= ts;
                        state   <= S_TAIL;
                    end else if (!bus_idle) begin                  // a remote start edge: nothing has been sent, back off
                        req    <= 1'b0;
                        f_back <= 1'b1;
                        state  <= S_WAIT;
                    end else if (accept) begin
                        state <= S_CHAR;
                    end
                end
                S_CHAR: begin
                    if (cmd_abort) abort_p <= 1'b1;
                    if (stop_char) begin
                        req      <= 1'b0;
                        trunc    <= !last;
                        done_ts  <= ts;
                        own_tail <= 1'b1;
                        state    <= S_TAIL;
                    end
                end
                S_TAIL: begin
                    if (!de_core) state <= S_DONE;
                end
                S_DONE: begin                                       // raise the event
                    done_pend  <= 1'b1;
                    done_flags <= {f_back, trunc, f_echo, f_coll};
                    done_aux   <= sent;
                    state      <= S_HOLD;
                end
                S_HOLD: begin                                       // the event is out: the frame is consumed
                    if (!done_pend) begin
                        wp <= 8'd0;  cnt <= 9'd0;  nonempty <= 1'b0;
                        st_overflow <= 1'b0;  st_wr_rejected <= 1'b0;  st_mode_rejected <= 1'b0;
                        abort_p <= 1'b0;  trunc <= 1'b0;  last <= 1'b0;
                        f_coll <= 1'b0;  f_echo <= 1'b0;  f_back <= 1'b0;
                        state <= S_IDLE;
                    end
                end
                default: state <= S_IDLE;
            endcase

            // ---- character accepted by uart_tx ----------------------------------------------------------------------------------
            if (accept) begin
                exp_byte <= tx_byte;
                exp_pend <= echo_check;
                sent     <= sent + 9'd1;
                own_r    <= 1'b1;
                if (data_ph) begin
                    ri <= ri_n;
                    if (!more_data) begin
                        if (append) ph <= 2'd1;
                        else        last <= 1'b1;
                    end
                end else if (ph == 2'd1) begin
                    ph <= 2'd2;
                end else begin
                    last <= 1'b1;
                end
                if (last_now) req <= 1'b0;
            end

            // ---- the mode does not allow transmitting: stop now ---------------------------------------------------------------
            if (!tx_ok && state != S_IDLE && state != S_DONE && state != S_HOLD) begin
                req      <= 1'b0;
                own_r    <= 1'b0;
                own_tail <= 1'b0;
                exp_pend <= 1'b0;
                if (state != S_TAIL) begin                         // in the tail every character has been sent already
                    trunc   <= 1'b1;
                    done_ts <= ts;
                end
                state    <= S_DONE;
            end
        end
    end
endmodule
