`timescale 1ns/1ps
// SYNTHESIS-ONLY wrapper (Phase 1): baud_gen / uart_rx / uart_tx behind the probe's ahb2apb bridge, with just enough
// registers to keep every module output observable (otherwise synthesis deletes the logic). NEVER flashed.
//
// VARIANT bit 0 = baud_gen, bit 1 = uart_rx, bit 2 = uart_tx (rx / tx need baud_gen). run_synth.ps1 builds
// 0 (bridge + registers only), 1, 3, 5, 7; a module's cost is the difference to its baseline (rx: 3-1, tx: 5-1, baud_gen: 1-0).
// Every variant keeps the same register file (BAUD_INC / LINE_CFG / TX_DATA / RXD are always readable back), so the
// baseline is identical; the read-back mux of a module's outputs counts toward that module (about 8..14 LUT4).
//
//   0x00 VERSION  RO        0x04 BAUD_INC RW      0x08 LINE_CFG RW [2:0]
//   0x0C TX_DATA  WO push (if not pending) / RO {pending, data}
//   0x10 STATUS   RO  [0] tx_busy [1] tx_ready [2] rx_busy [3] txd [4] tick_seen [5] start_seen [6] done_seen [7] rx_valid_seen
//   0x14 RX_DATA  RO  {brk, framing_err, parity_err, data[7:0]}; a read clears the sticky flags
//   0x18 RXD      RW  [0] level driven onto rxd
module uart_synth_ip #(
  parameter VARIANT = 7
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

localparam [31:0] VERSION = 32'h0001_0001;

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
reg [7:0]  tx_data;
reg        tx_pend;
reg        rxd_reg;

// module outputs (tied off when the module is not part of this variant)
wire       tick16;
wire       rx_start_edge, rx_valid, rx_parity_err, rx_framing_err, rx_brk, rx_busy;
wire [7:0] rx_data;
wire       tx_ready, tx_txd, tx_busy, tx_done;

generate if (VARIANT & 1) begin : g_baud
  baud_gen #(.ACC_W(32)) u_baud (.clk(bus_clock), .rst(rst), .baud_inc(baud_inc), .tick16(tick16));
end else begin : g_nobaud
  assign tick16 = 1'b0;
end endgenerate

generate if (VARIANT & 2) begin : g_rx
  uart_rx u_rx (.clk(bus_clock), .rst(rst), .tick16(tick16), .rxd(rxd_reg), .line_cfg(line_cfg),
                .start_edge(rx_start_edge), .valid(rx_valid), .data(rx_data), .parity_err(rx_parity_err),
                .framing_err(rx_framing_err), .brk(rx_brk), .busy(rx_busy));
end else begin : g_norx
  assign rx_start_edge = 1'b0; assign rx_valid = 1'b0; assign rx_data = 8'd0; assign rx_parity_err = 1'b0;
  assign rx_framing_err = 1'b0; assign rx_brk = 1'b0; assign rx_busy = 1'b0;
end endgenerate

generate if (VARIANT & 4) begin : g_tx
  uart_tx u_tx (.clk(bus_clock), .rst(rst), .tick16(tick16), .line_cfg(line_cfg),
                .in_valid(tx_pend), .in_data(tx_data), .in_ready(tx_ready),
                .txd(tx_txd), .busy(tx_busy), .char_done(tx_done));
end else begin : g_notx
  assign tx_ready = 1'b0; assign tx_txd = 1'b1; assign tx_busy = 1'b0; assign tx_done = 1'b0;
end endgenerate

reg tick_seen, start_seen, done_seen, rx_valid_seen;
reg [31:0] rdata;
reg [11:0] rx_word;

always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) begin
    baud_inc <= 32'd0; line_cfg <= 3'd0; tx_data <= 8'd0; tx_pend <= 1'b0; rxd_reg <= 1'b1;
    tick_seen <= 1'b0; start_seen <= 1'b0; done_seen <= 1'b0; rx_valid_seen <= 1'b0; rx_word <= 12'd0;
  end else begin
    if (wr && reg_idx == 6'd1) baud_inc <= apb_pwdata;
    if (wr && reg_idx == 6'd2) line_cfg <= apb_pwdata[2:0];
    if (wr && reg_idx == 6'd3 && !tx_pend) begin tx_data <= apb_pwdata[7:0]; tx_pend <= 1'b1; end
    else if (tx_pend && tx_ready) tx_pend <= 1'b0;
    if (wr && reg_idx == 6'd6) rxd_reg <= apb_pwdata[0];

    tick_seen  <= tick_seen | tick16;
    start_seen <= start_seen | rx_start_edge;
    done_seen  <= done_seen | tx_done;
    if (rx_valid) begin rx_valid_seen <= 1'b1; rx_word <= {rx_brk, rx_framing_err, rx_parity_err, rx_data}; end
    else if (rd && reg_idx == 6'd5) rx_valid_seen <= 1'b0;
  end
end

always @(posedge bus_clock) begin
  if (rd) begin
    case (reg_idx)
      6'd0:    rdata <= VERSION;
      6'd1:    rdata <= baud_inc;
      6'd2:    rdata <= {29'd0, line_cfg};
      6'd3:    rdata <= {23'd0, tx_pend, tx_data};
      6'd4:    rdata <= {24'd0, rx_valid_seen, done_seen, start_seen, tick_seen, tx_txd, rx_busy, tx_ready, tx_busy};
      6'd5:    rdata <= {20'd0, rx_word};
      6'd6:    rdata <= {31'd0, rxd_reg};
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
