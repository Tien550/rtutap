// mode_ctrl: hardware mode switches (PIN_21 / PIN_22), the button SW2 synchronizer, and the one mode the rest of the core sees (docs/mode_ctrl.md).
//
//   sw_pins = {MODE1, MODE0} = {PIN_22, PIN_21}, internal pull-ups, switch to GND (open = 1):
//     11 SNIFF (nothing connected), 01 ADAPTER, 10 LOOPBACK, 00 software control (CTRL.mode; the reserved CTRL.mode 11 = SNIFF).
//   For every other switch position CTRL.mode is ignored.
//
//   2-FF synchronizer, then a debounce: the synchronized value has to stay unchanged for DEB_TICKS ticks of a free-running LFSR prescaler (period 2^PRE_BITS - 1 clocks;
//   16383 clocks = 163.8 us at 100 MHz, 123 ticks = 20.1 ms) before it becomes sw_db: accepted at the DEB_TICKS-th tick after the change, so the stable time is between
//   DEB_TICKS - 1 and DEB_TICKS ticks (+ 3 clocks of synchronizer). An LFSR prescaler and a 7-bit stable counter keep this at ~25 LUT4 (the first version, one 21-bit
//   counter with comparator, cost ~45 and the design missed the sign-off gates, docs/phase7b_plan.md).
//   desired_db = decode(sw_db) (or CTRL.mode at 00). `mode_applied` is the only mode the core uses (DE gate, TX hold, LOOPBACK mux):
//     * applied != ADAPTER: follows desired_db at once (nothing to quiesce); entering ADAPTER also needs the synchronized switch value to agree;
//     * applied == ADAPTER: "slow in, fast out". As soon as the synchronized switch value (stable for 2 clocks, not debounced) no longer asks for ADAPTER,
//       abort_req (registered, 1 clock later) goes to tx_path: it stops exactly at a character boundary, sends the tail, DE falls, tx_idle rises, and only then applied leaves ADAPTER
//       (to desired_db, or SNIFF when the debounced switch still says ADAPTER). If tx_idle does not come (or desired_db already left ADAPTER: the debounce
//       time is over, or CTRL.mode changed in software mode) applied leaves at once, tx_path's own "mode left ADAPTER" abort being the backstop.
//   Entering ADAPTER is only possible through desired_db, i.e. through the debounced switch (or CTRL.mode at 00).
//   Reset value: applied = SNIFF, sw_db = 11, so a board without switches (pull-ups) and every power-up start in SNIFF.
//
// chk_next_ok / chk_desired_ok are formal-check outputs (scripts/prove_de.sh mode): unconnected in rtutap_core, removed by synthesis there.
module mode_ctrl #(
    parameter [31:0] CLK_HZ = 32'd100_000_000,
    parameter integer PRE_BITS = 14,                       // prescaler width: 4, 6, 8, 14 or 16 (maximal-length LFSR taps below)
    parameter integer DEB_TICKS = (CLK_HZ / 50 + (2 ** PRE_BITS - 1) / 2) / (2 ** PRE_BITS - 1)    // 20 ms in prescaler ticks (>= 2); tests override both
) (
    input  wire        clk,
    input  wire        rst,              // synchronous, active high
    input  wire [1:0]  sw_pins,          // {PIN_22, PIN_21}, asynchronous
    input  wire        btn_pin,          // SW2 (PIN_29), pull-up, low = pressed, asynchronous
    input  wire [1:0]  ctrl_mode,        // CTRL.mode
    input  wire        tx_idle,          // tx_path state IDLE
    output reg  [1:0]  mode_applied,     // 00 SNIFF, 01 ADAPTER, 10 LOOPBACK
    output wire        abort_req,        // level, to tx_path.cmd_abort (OR with TX_CTRL.abort)
    output reg  [1:0]  sw_db,            // debounced switch value
    output wire        pending,          // the applied mode differs from the wanted one, or a debounce is running
    output wire        btn_pressed,      // SW2 synchronized, 1 = pressed
    output wire        chk_next_ok,
    output wire        chk_desired_ok
);
    localparam [1:0] M_SNIFF = 2'b00, M_ADAPTER = 2'b01, M_LOOPBACK = 2'b10;

    function integer clog2(input integer v);
        integer i;
        begin
            clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) clog2 = clog2 + 1;
        end
    endfunction
    localparam SW = clog2(DEB_TICKS + 1);
    localparam [31:0]   DEB_LAST32 = DEB_TICKS - 1;
    localparam [SW-1:0] DEB_LAST   = DEB_LAST32[SW-1:0];

    // ---- prescaler: XNOR LFSR (lock-up state all ones, the reset value 0 is a normal state), maximal length 2^PRE_BITS - 1; tick when the register is 0 ----------------
    // taps (bit n-1 = tap n): 4: 4,3   6: 6,5   8: 8,6,5,4   14: 14,13,12,2   16: 16,15,13,4
    function [15:0] taps(input integer n);
        case (n)
            4:       taps = 16'b0000_0000_0000_1100;
            6:       taps = 16'b0000_0000_0011_0000;
            8:       taps = 16'b0000_0000_1011_1000;
            14:      taps = 16'b0011_1000_0000_0010;
            default: taps = 16'b1101_0000_0000_1000;      // 16
        endcase
    endfunction
    localparam [15:0] TAPS = taps(PRE_BITS);
    reg  [PRE_BITS-1:0] lfsr;
    wire                fb   = ~(^(lfsr & TAPS[PRE_BITS-1:0]));
    wire                tick = (lfsr == {PRE_BITS{1'b0}});

    // ---- synchronizers ------------------------------------------------------------------------------------------------------
    reg [1:0] s1, s2, s3;                 // s2 = synchronized, s3 = previous s2
    reg       b1, b2;
    reg [SW-1:0] cnt;                     // stable ticks

    wire [1:0] ctrl_n = (ctrl_mode == 2'b11) ? M_SNIFF : ctrl_mode;
    function [1:0] decode(input [1:0] sw, input [1:0] cm);
        case (sw)
            2'b11:   decode = M_SNIFF;
            2'b01:   decode = M_ADAPTER;
            2'b10:   decode = M_LOOPBACK;
            default: decode = cm;         // 00: software control
        endcase
    endfunction

    wire [1:0] desired_db   = decode(sw_db, ctrl_n);
    wire       fast_stable  = (s2 == s3);
    wire [1:0] desired_fast = decode(s2, ctrl_n);
    wire       want_out_fast = (mode_applied == M_ADAPTER) && fast_stable && (desired_fast != M_ADAPTER);
    wire       want_out_db   = (desired_db != M_ADAPTER);
    wire       leave_now     = want_out_fast && (tx_idle || want_out_db);

    reg  [1:0] applied_n;
    always @* begin
        applied_n = mode_applied;
        if (mode_applied == M_ADAPTER) begin
            if (leave_now) applied_n = want_out_db ? desired_db : M_SNIFF;
            else if (!want_out_fast && want_out_db) applied_n = desired_db;     // software mode: CTRL.mode left ADAPTER while the pins still ask for it (fast value stable)
        end else if (desired_db == M_ADAPTER) begin
            if (fast_stable && desired_fast == M_ADAPTER) applied_n = M_ADAPTER;   // slow in: the debounced AND the synchronized value both ask for ADAPTER
        end else begin
            applied_n = desired_db;
        end
    end

    reg abort_q;                                               // registered: keeps the switch-pin logic off the tx_path state paths (timing sign-off, docs/phase7b_plan.md)
    assign abort_req   = abort_q;
    assign pending     = (mode_applied != desired_db) | (s2 != sw_db);
    assign btn_pressed = ~b2;

    assign chk_next_ok    = (applied_n != M_ADAPTER) | (mode_applied == M_ADAPTER) | (desired_db == M_ADAPTER);
    assign chk_desired_ok = (desired_db != M_ADAPTER) | (sw_db == 2'b01) | ((sw_db == 2'b00) & (ctrl_n == M_ADAPTER));

    always @(posedge clk) begin
        if (rst) begin
            s1 <= 2'b11;  s2 <= 2'b11;  s3 <= 2'b11;  b1 <= 1'b1;  b2 <= 1'b1;
            lfsr <= {PRE_BITS{1'b0}};  cnt <= {SW{1'b0}};  sw_db <= 2'b11;  mode_applied <= M_SNIFF;  abort_q <= 1'b0;
        end else begin
            s1 <= sw_pins;  s2 <= s1;  s3 <= s2;
            b1 <= btn_pin;  b2 <= b1;
            lfsr <= {lfsr[PRE_BITS-2:0], fb};
            // cnt is 0 whenever the synchronized value equals sw_db (it is cleared on every change and on acceptance), so nothing else needs to clear it
            if (s2 != s3)             cnt <= {SW{1'b0}};          // changed in this clock: restart the stable-time count
            else if (s2 != sw_db && tick) begin
                if (cnt == DEB_LAST) begin sw_db <= s2;  cnt <= {SW{1'b0}}; end
                else                 cnt <= cnt + 1'b1;
            end
            mode_applied <= applied_n;
            abort_q <= want_out_fast;
        end
    end
endmodule
