`timescale 1ns/1ps
// Trial IP: register window at MMIO_BASE (0x60000000)
//   0x00 VERSION  (RO)  0x00010000
//   0x04 COUNTER  (RO)  free-running, +1 per bus_clock cycle
//   0x08 SCRATCH  (RW)
// Structure follows the SDK examples ahb_slave / multi_uart (ahb2apb + APB registers).
module probe_ip (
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

localparam [31:0] VERSION = 32'h0001_0000;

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

reg [31:0] counter;
reg [31:0] scratch;
reg [31:0] rdata;

wire wr = apb_psel && !apb_penable &&  apb_pwrite;   // setup-phase strobes, as in apb2ram.v
wire rd = apb_psel && !apb_penable && !apb_pwrite;

always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) begin
    counter <= 32'd0;
    scratch <= 32'd0;
  end else begin
    counter <= counter + 32'd1;
    if (wr && apb_paddr[7:2] == 6'd2) scratch <= apb_pwdata;
  end
end

always @(posedge bus_clock) begin
  if (rd) begin
    case (apb_paddr[7:2])
      6'd0:    rdata <= VERSION;
      6'd1:    rdata <= counter;
      6'd2:    rdata <= scratch;
      default: rdata <= 32'd0;
    endcase
  end
end

// The unused AHB-master port must still be idle-high on hready: in the native (Yosys) flow undriven nets become 0,
// and place-and-route rejects "rv32 pin slave_ahb_hready ... constant low". (Same line as multi_uart_ip.v:159.)
assign slave_ahb_hready = 1'b1;

assign apb_prdata  = rdata;
assign apb_pready  = 1'b1;
assign apb_pslverr = 1'b0;

endmodule
