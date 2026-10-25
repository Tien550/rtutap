`timescale 1ns/1ps
// SYNTHESIS-ONLY wrapper (Phase 4): the rtl/ modules of Phases 1-4 behind the probe's ahb2apb bridge, with just enough registers to keep every
// module output observable (otherwise synthesis deletes the logic). NEVER flashed. The modules are copied into logic/ by run_synth.ps1.
//
// VARIANT bits: 1 baud_gen, 2 uart_rx, 4 timestamp, 8 frame_detector, 16 tx_path (uart_tx + auto_de + crc16_modbus + FIFO), 32 auto_de alone
// (request / busy from registers). run_synth.ps1 builds the chain 0, 1, 3, 7, 15, 31 (each adds one module: cost = difference to the previous
// variant) and 33 (baud_gen + auto_de alone, cost = 33 - 1). The register file is the same in every variant (read-backs of the configuration
// registers keep their flops), the observers add a few LUTs to a module (ev_x = XOR fold of every event word: ~21 LUT4; ts_par: ~14 LUT4).
//
//   0x00 VERSION  RO        0x04 BAUD_INC RW      0x08 LINE_CFG RW [2:0]
//   0x0C CFG      RW  [7:0] de_lead [15:8] de_tail [17:16] mode [18] echo_check [19] auto_de request [20] auto_de busy
//   0x10 TX_FIFO  WO  [7:0] byte (one write = one FIFO write)
//   0x14 TX_CTRL  WO  [0] send [1] append_crc [2] abort [3] flush (pulses)
//   0x18 STATUS   RO  see rdata below
//   0x1C RXD      RW  [0] level driven onto rxd, [1] bus_idle when there is no frame_detector
module rtl_synth_ip #(
  parameter VARIANT = 31
) (
  input         sys_clock,
  input         bus_clock,
  input         resetn,
  input         stop,
  input  [1:0]  mem_ahb_htrans,
  input         mem_ahb_hready,
  input         mem_ahb_hwrite,
  input  [31:0] mem_ahb_haddr,
  input  [2:0]  mem_ahb_hsize,
  input  [2:0]  mem_ahb_hburst,
  input  [31:0] mem_ahb_hwdata,
  output tri1   mem_ahb_hreadyout,
  output tri0   mem_ahb_hresp,
  output tri0 [31:0] mem_ahb_hrdata,
  output tri0   slave_ahb_hsel,
  output tri1   slave_ahb_hready,
  input         slave_ahb_hreadyout,
  output tri0 [1:0]  slave_ahb_htrans,
  output tri0 [2:0]  slave_ahb_hsize,
  output tri0 [2:0]  slave_ahb_hburst,
  output tri0   slave_ahb_hwrite,
  output tri0 [31:0] slave_ahb_haddr,
  output tri0 [31:0] slave_ahb_hwdata,
  input         slave_ahb_hresp,
  input  [31:0] slave_ahb_hrdata,
  output tri0 [3:0]  ext_dma_DMACBREQ,
  output tri0 [3:0]  ext_dma_DMACLBREQ,
  output tri0 [3:0]  ext_dma_DMACSREQ,
  output tri0 [3:0]  ext_dma_DMACLSREQ,
  input  [3:0]  ext_dma_DMACCLR,
  input  [3:0]  ext_dma_DMACTC,
  output tri0 [3:0]  local_int
);

localparam [31:0] VERSION = 32'h0004_0001;

wire        apb_psel, apb_penable, apb_pwrite, apb_pready, apb_pslverr;
wire [11:0] apb_paddr;
wire [31:0] apb_pwdata, apb_prdata;
wire [3:0]  apb_pstrb;
wire [2:0]  apb_pprot;

ahb2apb #(12) u_ahb2apb (
  .reset        (!resetn                ),
  .ahb_clock    (sys_clock              ),
  .ahb_hmastlock(1'b0                   ),
  .ahb_htrans   (mem_ahb_htrans         ),
  .ahb_hsel     (1'b1                   ),
  .ahb_hready   (mem_ahb_hready         ),
  .ahb_hwrite   (mem_ahb_hwrite         ),
  .ahb_haddr    (mem_ahb_haddr[11:0]    ),
  .ahb_hsize    (mem_ahb_hsize          ),
  .ahb_hburst   (mem_ahb_hburst         ),
  .ahb_hprot    (4'b0011                ),
  .ahb_hwdata   (mem_ahb_hwdata         ),
  .ahb_hrdata   (mem_ahb_hrdata         ),
  .ahb_hreadyout(mem_ahb_hreadyout      ),
  .ahb_hresp    (mem_ahb_hresp          ),
  .apb_clock    (bus_clock              ),
  .apb_psel     (apb_psel               ),
  .apb_penable  (apb_penable            ),
  .apb_pwrite   (apb_pwrite             ),
  .apb_paddr    (apb_paddr              ),
  .apb_pwdata   (apb_pwdata             ),
  .apb_pstrb    (apb_pstrb              ),
  .apb_pprot    (apb_pprot              ),
  .apb_pready   (apb_pready             ),
  .apb_pslverr  (apb_pslverr            ),
  .apb_prdata   (apb_prdata             )
);

// synchronous active-high reset for rtl/ modules (resetn is asynchronous): 2-FF synchronizer
reg [1:0] rst_sync;
always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) rst_sync <= 2'b11;
  else         rst_sync <= {rst_sync[0], 1'b0};
end
wire rst = rst_sync[1];

wire wr = apb_psel && !apb_penable &&  apb_pwrite;
wire rd = apb_psel && !apb_penable && !apb_pwrite;
wire [5:0] reg_idx = apb_paddr[7:2];

reg [31:0] baud_inc;
reg [2:0]  line_cfg;
reg [20:0] cfg;
reg [7:0]  fifo_data;
reg        fifo_we, ctl_send, ctl_append, ctl_abort, ctl_flush;
reg        rxd_reg, idle_reg;

// module outputs (tied off when the module is not part of this variant)
wire        tick16, tick_us;
wire [39:0] ts;
wire        rx_start_edge, rx_valid, rx_parity_err, rx_framing_err, rx_brk, rx_busy, rxd_s;
wire [7:0]  rx_data;
wire        fd_ev_valid, fd_bus_idle, fd_line_low;
wire [63:0] fd_ev_word;
wire        roll_valid;
wire [63:0] roll_word;
wire        tx_txd, tx_de, tx_own;
wire [2:0]  tx_state;
wire [8:0]  tx_count;
wire        tx_ovf, tx_wrrej, tx_moderej, tx_ev_valid;
wire [63:0] tx_ev_word;
wire        ad_de, ad_lead_done;

generate if (VARIANT & 1) begin : g_baud
  baud_gen #(.ACC_W(32)) u_baud (.clk(bus_clock), .rst(rst), .baud_inc(baud_inc), .tick16(tick16));
end else begin : g_nobaud
  assign tick16 = 1'b0;
end endgenerate

generate if (VARIANT & 2) begin : g_rx
  uart_rx u_rx (.clk(bus_clock), .rst(rst), .tick16(tick16), .rxd(rxd_reg), .line_cfg(line_cfg),
                .start_edge(rx_start_edge), .valid(rx_valid), .data(rx_data), .parity_err(rx_parity_err),
                .framing_err(rx_framing_err), .brk(rx_brk), .busy(rx_busy), .rxd_s(rxd_s));
end else begin : g_norx
  assign rx_start_edge = 1'b0; assign rx_valid = 1'b0; assign rx_data = 8'd0; assign rx_parity_err = 1'b0;
  assign rx_framing_err = 1'b0; assign rx_brk = 1'b0; assign rx_busy = 1'b0; assign rxd_s = 1'b1;
end endgenerate

generate if (VARIANT & 4) begin : g_ts
  timestamp #(.CLK_HZ(100_000_000), .TS_W(40)) u_ts (
    .clk(bus_clock), .rst(rst), .ev_grant(!fd_ev_valid && !tx_ev_valid),
    .tick_us(tick_us), .ts(ts), .rollover(), .epoch(),
    .ev_valid(roll_valid), .ev_word(roll_word));
end else begin : g_nots
  assign tick_us = 1'b0; assign ts = 40'd0; assign roll_valid = 1'b0; assign roll_word = 64'd0;
end endgenerate

generate if (VARIANT & 8) begin : g_fd
  frame_detector #(.CLK_HZ(100_000_000)) u_fd (
    .clk(bus_clock), .rst(rst),
    .rxd_s(rxd_s), .busy(rx_busy), .start_edge(rx_start_edge), .valid(rx_valid), .data(rx_data),
    .parity_err(rx_parity_err), .framing_err(rx_framing_err), .brk(rx_brk),
    .tick16(tick16), .tick_us(tick_us), .ts(ts),
    .line_cfg(line_cfg), .baud_inc(baud_inc), .t15_ovr(16'd0), .t35_ovr(16'd0),
    .own_tx(tx_own), .ev_dropped(1'b0),
    .ev_valid(fd_ev_valid), .ev_word(fd_ev_word), .bus_idle(fd_bus_idle), .line_low_long(fd_line_low));
end else begin : g_nofd
  assign fd_ev_valid = 1'b0; assign fd_ev_word = 64'd0; assign fd_bus_idle = idle_reg; assign fd_line_low = 1'b0;
end endgenerate

generate if (VARIANT & 16) begin : g_tx
  tx_path u_txp (
    .clk(bus_clock), .rst(rst), .tick16(tick16), .ts(ts),
    .mode(cfg[17:16]), .line_cfg(line_cfg), .de_lead(cfg[7:0]), .de_tail(cfg[15:8]), .echo_check(cfg[18]),
    .wr_en(fifo_we), .wr_data(fifo_data), .cmd_send(ctl_send), .cmd_append_crc(ctl_append),
    .cmd_abort(ctl_abort), .cmd_flush(ctl_flush),
    .bus_idle(fd_bus_idle), .rx_valid(rx_valid), .rx_data(rx_data), .rx_parity_err(rx_parity_err), .rx_framing_err(rx_framing_err),
    .txd(tx_txd), .de(tx_de), .own_tx(tx_own), .state_o(tx_state), .fifo_count(tx_count),
    .st_overflow(tx_ovf), .st_wr_rejected(tx_wrrej), .st_mode_rejected(tx_moderej),
    .ev_grant(!fd_ev_valid), .ev_valid(tx_ev_valid), .ev_word(tx_ev_word));
end else begin : g_notx
  assign tx_txd = 1'b1; assign tx_de = 1'b0; assign tx_own = 1'b0; assign tx_state = 3'd0; assign tx_count = 9'd0;
  assign tx_ovf = 1'b0; assign tx_wrrej = 1'b0; assign tx_moderej = 1'b0; assign tx_ev_valid = 1'b0; assign tx_ev_word = 64'd0;
end endgenerate

generate if (VARIANT & 32) begin : g_ad
  auto_de u_ad (.clk(bus_clock), .rst(rst), .tick16(tick16), .lead(cfg[7:0]), .tail(cfg[15:8]),
                .req(cfg[19]), .busy(cfg[20]), .de_core(ad_de), .lead_done(ad_lead_done));
end else begin : g_noad
  assign ad_de = 1'b0; assign ad_lead_done = 1'b0;
end endgenerate

// the merged event stream of the future core: frame_detector > TX_DONE > TS_ROLLOVER; an XOR fold keeps every bit of every word alive
wire        ev_valid_m = fd_ev_valid | tx_ev_valid | roll_valid;
wire [63:0] ev_word_m  = fd_ev_valid ? fd_ev_word : tx_ev_valid ? tx_ev_word : roll_word;
reg         ev_x, ts_x;

always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) begin
    baud_inc <= 32'd0; line_cfg <= 3'd0; cfg <= 21'd0; fifo_data <= 8'd0; fifo_we <= 1'b0;
    ctl_send <= 1'b0; ctl_append <= 1'b0; ctl_abort <= 1'b0; ctl_flush <= 1'b0; rxd_reg <= 1'b1; idle_reg <= 1'b0;
    ev_x <= 1'b0; ts_x <= 1'b0;
  end else begin
    if (wr && reg_idx == 6'd1) baud_inc <= apb_pwdata;
    if (wr && reg_idx == 6'd2) line_cfg <= apb_pwdata[2:0];
    if (wr && reg_idx == 6'd3) cfg <= apb_pwdata[20:0];
    fifo_we <= wr && reg_idx == 6'd4;
    if (wr && reg_idx == 6'd4) fifo_data <= apb_pwdata[7:0];
    ctl_send   <= wr && reg_idx == 6'd5 && apb_pwdata[0];
    ctl_append <= wr && reg_idx == 6'd5 && apb_pwdata[1];
    ctl_abort  <= wr && reg_idx == 6'd5 && apb_pwdata[2];
    ctl_flush  <= wr && reg_idx == 6'd5 && apb_pwdata[3];
    if (wr && reg_idx == 6'd7) begin rxd_reg <= apb_pwdata[0]; idle_reg <= apb_pwdata[1]; end
    if (ev_valid_m) ev_x <= ev_x ^ (^ev_word_m);
    ts_x <= ^ts;
  end
end

reg [31:0] rdata;
always @(posedge bus_clock) begin
  if (rd) begin
    case (reg_idx)
      6'd0:    rdata <= VERSION;
      6'd1:    rdata <= baud_inc;
      6'd2:    rdata <= {29'd0, line_cfg};
      6'd3:    rdata <= {11'd0, cfg};
      6'd6:    rdata <= {7'd0, ad_lead_done, ad_de, ts_x, ev_x, tx_moderej, tx_wrrej, tx_ovf, tx_count, tx_state,
                         fd_line_low, fd_bus_idle, rx_busy, tx_own, tx_de, tx_txd};
      6'd7:    rdata <= {30'd0, idle_reg, rxd_reg};
      default: rdata <= 32'd0;
    endcase
  end
end

// same idle-high hready as the probe (undriven nets become 0 in the native flow and P&R rejects that)
assign slave_ahb_hready = 1'b1;

assign apb_prdata  = rdata;
assign apb_pready  = 1'b1;
assign apb_pslverr = 1'b0;

endmodule
