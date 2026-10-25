// Register block of rtutap_core, vendor-neutral bus; the map is docs/registers.md (normative).
//
// Bus: addr[3:0] = word index (offset / 4), wdata, we, re. One transaction at a time.
//   write: we with addr and wdata in one clock (the APB setup phase). The write takes effect two clocks later (decode and data are registered first).
//   read:  re with addr in one clock (cycle T). `ready` is low in T+1 and rdata is valid, and held, from T+2 on (until the next read completes).
//          For APB: pready = ready, prdata = rdata, setup phase = T, one wait state in T+1, completion in T+2. A new transaction may start at T+3.
// The read data path is decoded once into a registered one-hot select (sel_q), then rdata <= AND-OR of the sources: no address decode, comparator
// or memory in front of the rdata flops. EVENT_HI read pops the event (ev_pop, one clock, in T+1, after rdata captured the head).
// All registers reset to 0 and 0 is the safe state (core held in reset, mode SNIFF), except DE_TIMING lead = 1.
// BAUD_CFG, TIMING and DE_TIMING cannot be read back (firmware keeps a shadow copy), they read 0.
module regs #(
    parameter [31:0] CLK_HZ = 32'd100_000_000
) (
    input  wire        clk,
    input  wire        rst,             // synchronous, active high
    // bus
    input  wire [3:0]  addr,
    input  wire [31:0] wdata,
    input  wire        we,
    input  wire        re,
    output reg  [31:0] rdata,
    output wire        ready,
    // configuration
    output reg         run,
    output reg  [1:0]  mode,
    output reg         echo_off,
    output reg  [31:0] baud_inc,
    output reg  [2:0]  line_cfg,
    output reg  [15:0] t15_ovr,
    output reg  [15:0] t35_ovr,
    output reg  [7:0]  de_lead,
    output reg  [7:0]  de_tail,
    // tx commands (flop outputs / two-input gates of flops)
    output wire        tx_wr_en,
    output wire [7:0]  tx_wr_data,
    output wire        tx_send,
    output wire        tx_append,
    output wire        tx_abort,
    output wire        tx_flush,
    // events
    input  wire [63:0] ev_head,
    input  wire        ev_nonempty,
    input  wire [15:0] drop_count,
    input  wire        ev_dropped,
    output reg         ev_pop,
    output wire        drop_clr,
    // status
    input  wire [39:0] ts,
    input  wire        line_low_long,
    input  wire        bus_idle,
    input  wire [2:0]  tx_state,
    input  wire        tx_overflow,
    input  wire        tx_wr_rejected,
    input  wire        tx_mode_rejected,
    input  wire [8:0]  tx_fifo_count,
    input  wire [1:0]  sw_db,            // debounced hardware mode switch {PIN_22, PIN_21}
    input  wire [1:0]  mode_applied,     // applied mode (before the run gate)
    input  wire        mode_pending,
    input  wire        btn_pressed,      // SW2
    output wire [1:0]  irq
);
    localparam [31:0] VERSION = 32'h0001_0001;

    reg         irq_ev_en, irq_flt_en;
    reg         ev_overflow;
    reg  [7:0]  ts_hi_l;
    // lint waiver: one-hot flops of registers without a write (read-only) or read source (write-only) are unused and removed by synthesis
    // verilator lint_off UNUSEDSIGNAL
    reg  [15:0] we_q, sel_q;
    // verilator lint_on UNUSEDSIGNAL
    reg  [31:0] wd_q;
    reg         rwait;
    reg  [31:0] ev_hold;               // head word half captured in the setup cycle (BRAM output -> one 2:1 mux -> flops, not through the read mux)

    wire        nonempty = ev_nonempty;
    wire [3:0]  raddr    = (addr == 4'd9) ? 4'd8 : addr;      // EVENT_HI reads the same hold register as EVENT_LO
    wire        flt      = ev_overflow | line_low_long | tx_overflow | tx_wr_rejected | tx_mode_rejected;
    wire [31:0] status   = {5'd0, btn_pressed, mode_pending, mode_applied, sw_db, run, tx_fifo_count, 1'b0, tx_mode_rejected, tx_wr_rejected, tx_overflow, tx_state, bus_idle,
                            line_low_long, ev_overflow, nonempty};

    assign ready      = ~rwait;
    assign irq        = {irq_flt_en & flt, irq_ev_en & nonempty};
    assign tx_wr_en   = we_q[12];
    assign tx_wr_data = wd_q[7:0];
    assign tx_send    = we_q[13] & wd_q[0];
    assign tx_append  = wd_q[1];
    assign tx_abort   = we_q[13] & wd_q[2];
    assign tx_flush   = we_q[13] & wd_q[3];
    assign drop_clr   = we_q[11];

    wire [31:0] rd_n =
          ({32{sel_q[0]}}  & VERSION)
        | ({32{sel_q[1]}}  & CLK_HZ)
        | ({32{sel_q[2]}}  & {26'd0, irq_flt_en, irq_ev_en, echo_off, mode, run})
        | ({32{sel_q[4]}}  & {29'd0, line_cfg})
        | ({32{sel_q[7]}}  & status)
        | ({32{sel_q[8]}}  & ev_hold)
        | ({32{sel_q[11]}} & {16'd0, drop_count})
        | ({32{sel_q[14]}} & ts[31:0])
        | ({32{sel_q[15]}} & {24'd0, ts_hi_l});

    always @(posedge clk) begin
        wd_q <= wdata;
        if (rst) begin
            we_q <= 16'd0;  sel_q <= 16'd0;  rwait <= 1'b0;  rdata <= 32'd0;  ev_pop <= 1'b0;  ev_hold <= 32'd0;
            run <= 1'b0;  mode <= 2'd0;  echo_off <= 1'b0;  irq_ev_en <= 1'b0;  irq_flt_en <= 1'b0;
            baud_inc <= 32'd0;  line_cfg <= 3'd0;  t15_ovr <= 16'd0;  t35_ovr <= 16'd0;
            de_lead <= 8'd1;  de_tail <= 8'd0;
            ev_overflow <= 1'b0;  ts_hi_l <= 8'd0;
        end else begin
            we_q  <= we ? (16'd1 << addr) : 16'd0;
            sel_q <= re ? ((16'd1 << raddr) & {6'h3F, 1'b0, nonempty, 8'hFF}) : 16'd0;   // EVENT_LO / HI share sel_q[8] (0 when the FIFO is empty); sel_q[9] unused
            if (re) ev_hold <= addr[0] ? ev_head[63:32] : ev_head[31:0];
            rwait <= re;
            ev_pop <= re && addr == 4'd9 && nonempty;
            if (rwait) rdata <= rd_n;
            if (rwait && sel_q[14]) ts_hi_l <= ts[39:32];

            if (we_q[2]) begin
                run <= wd_q[0];  mode <= wd_q[2:1];  echo_off <= wd_q[3];  irq_ev_en <= wd_q[4];  irq_flt_en <= wd_q[5];
            end
            if (we_q[3]) baud_inc <= wd_q;
            if (we_q[4]) line_cfg <= wd_q[2:0];
            if (we_q[5]) begin t15_ovr <= wd_q[15:0];  t35_ovr <= wd_q[31:16]; end
            if (we_q[6]) begin de_lead <= wd_q[7:0];  de_tail <= wd_q[15:8]; end

            if (ev_dropped)                   ev_overflow <= 1'b1;
            else if (we_q[7] && wd_q[1])      ev_overflow <= 1'b0;
        end
    end
endmodule
