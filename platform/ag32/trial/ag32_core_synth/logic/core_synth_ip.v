`timescale 1ns/1ps
// SYNTHESIS-ONLY wrapper (Phase 5): rtutap_core behind the probe's ahb2apb bridge. NEVER flashed.
// The register block of the core is at APB offsets 0x00 .. 0x3F (paddr[5:2]); the wrapper adds one register at 0x40 (paddr[6] = 1) so that the
// core's RS-485 pins are not optimised away: write bit 0 = level driven onto rs485_rxd; read {irq[1:0], rs485_de, rs485_txd} in bits 3:0.
// apb_pready = the core's `ready` (one wait state per read), prdata = the core's rdata (registered).
module core_synth_ip (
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

// synchronous active-high reset for the core (resetn is asynchronous): 2-FF synchronizer
reg [1:0] rst_sync;
always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) rst_sync <= 2'b11;
  else         rst_sync <= {rst_sync[0], 1'b0};
end
wire rst = rst_sync[1];

wire setup   = apb_psel && !apb_penable;
wire is_wrap = apb_paddr[6];
wire core_we = setup &&  apb_pwrite && !is_wrap;
wire core_re = setup && !apb_pwrite && !is_wrap;

reg  rxd_reg, wrap_rd;
wire core_ready, rs485_txd, rs485_de;
wire [31:0] core_rdata;
wire [1:0]  irq;

always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) begin rxd_reg <= 1'b1; wrap_rd <= 1'b0; end
  else begin
    if (setup && apb_pwrite && is_wrap) rxd_reg <= apb_pwdata[0];
    wrap_rd <= setup && !apb_pwrite && is_wrap;
  end
end

rtutap_core #(.CLK_HZ(32'd100_000_000)) u_core (
  .clk(bus_clock), .rst(rst),
  .rs485_rxd(rxd_reg), .rs485_txd(rs485_txd), .rs485_de(rs485_de),
  .addr(apb_paddr[5:2]), .wdata(apb_pwdata), .we(core_we), .re(core_re), .rdata(core_rdata), .ready(core_ready),
  .irq(irq)
);

// same idle-high hready as the probe (undriven nets become 0 in the native flow and P&R rejects that)
assign slave_ahb_hready = 1'b1;

assign apb_prdata  = wrap_rd ? {28'd0, irq, rs485_de, rs485_txd} : core_rdata;
assign apb_pready  = core_ready;
assign apb_pslverr = 1'b0;

endmodule
