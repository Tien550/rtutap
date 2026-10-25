`timescale 1ns/1ps
// AG32 platform wrapper of rtutap_core (Phase 7a, docs/phase7a_plan.md): the reference AHB -> APB bridge, the vendor-neutral register bus of rtl/regs.v
// (docs/registers.md: APB setup phase = we / re, pready = ready, prdata = rdata, one wait state per read), the reset synchronizer and the pins.
//
//   CPU window MMIO_BASE = 0x60000000: the core decodes paddr[5:2] (16 registers); higher address bits alias (not relied on).
//   local_int[0] = irq[0] (events available), local_int[1] = irq[1] (fault), both level.
//   rs485_de is rtutap_core's pin output with nothing in between (CLAUDE.md); rs485_rxd has a weak pull-up in rtutap_sniff.asf.
// Every unused AHB-master / DMA output is driven explicitly: the native flow ties undriven nets to 0 and P&R rejects slave_ahb_hready = 0.
module rtutap_platform_ip (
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
  output tri0 [3:0]  local_int,
  // RS-485 pins (rtutap_sniff.ve)
  input         rs485_rxd,
  output        rs485_txd,
  output        rs485_de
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

// synchronous active-high reset for the core (resetn is asynchronous): asserted at once, released on the clock
reg [1:0] rst_sync;
always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) rst_sync <= 2'b11;
  else         rst_sync <= {rst_sync[0], 1'b0};
end
wire rst = rst_sync[1];

wire        core_ready;
wire [31:0] core_rdata;
wire [1:0]  core_irq;

rtutap_core #(.CLK_HZ(32'd100_000_000)) u_core (
  .clk(bus_clock), .rst(rst),
  .rs485_rxd(rs485_rxd), .rs485_txd(rs485_txd), .rs485_de(rs485_de),
  .addr(apb_paddr[5:2]), .wdata(apb_pwdata),
  .we(apb_psel && !apb_penable &&  apb_pwrite),
  .re(apb_psel && !apb_penable && !apb_pwrite),
  .rdata(core_rdata), .ready(core_ready), .irq(core_irq)
);

assign apb_prdata  = core_rdata;
assign apb_pready  = core_ready;
assign apb_pslverr = 1'b0;
assign local_int   = {2'b00, core_irq};

// same idle-high hready as the probe (undriven nets become 0 in the native flow and P&R rejects that)
assign slave_ahb_hready = 1'b1;

endmodule
