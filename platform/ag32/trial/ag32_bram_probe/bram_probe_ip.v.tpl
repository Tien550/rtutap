`timescale 1ns/1ps
// SYNTHESIS-ONLY (Phase 1 follow-up): one or two simple-dual-port memories, DxW each, written/read through the probe's
// AHB/APB bridge, to see which shapes the native flow maps to block RAM and how many blocks Supra reports.
// Generated from bram_probe_ip.v.tpl by gen_ip.ps1 (D1/W1/D2/W2 substituted). NEVER flashed.
//   0x00 VERSION RO   0x04 WADDR RW   0x08 WDATA RW (replicated over the word)   0x0C write = store (all memories)
//   0x10 RADDR RW     0x14 RDATA1 RO (xor-folded to 32 bit)   0x18 RDATA2 RO
module bram_probe_ip #(
  parameter D1 = @D1@, W1 = @W1@, D2 = @D2@, W2 = @W2@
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

localparam [31:0] VERSION = 32'h0001_0002;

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

wire wr = apb_psel && !apb_penable &&  apb_pwrite;
wire rd = apb_psel && !apb_penable && !apb_pwrite;
wire [5:0] reg_idx = apb_paddr[7:2];

reg [31:0] waddr, wdata, raddr;
reg        we;
always @(posedge bus_clock or negedge resetn) begin
  if (!resetn) begin waddr <= 32'd0; wdata <= 32'd0; raddr <= 32'd0; we <= 1'b0; end
  else begin
    we <= wr && reg_idx == 6'd3;
    if (wr && reg_idx == 6'd1) waddr <= apb_pwdata;
    if (wr && reg_idx == 6'd2) wdata <= apb_pwdata;
    if (wr && reg_idx == 6'd4) raddr <= apb_pwdata;
  end
end

localparam A1 = $clog2(D1);
wire [((W1+31)/32)*32-1:0] rep1 = {((W1+31)/32){wdata}};
reg  [W1-1:0] mem1 [0:D1-1];
reg  [W1-1:0] rd1;
always @(posedge bus_clock) begin
  if (we) mem1[waddr[A1-1:0]] <= rep1[W1-1:0];
  rd1 <= mem1[raddr[A1-1:0]];
end
wire [63:0] rdx1 = {{(64-W1){1'b0}}, rd1};
wire [31:0] fold1 = rdx1[31:0] ^ rdx1[63:32];

wire [31:0] fold2;
generate if (D2 != 0) begin : g_mem2
  localparam A2 = $clog2(D2);
  wire [((W2+31)/32)*32-1:0] rep2 = {((W2+31)/32){wdata}};
  reg  [W2-1:0] mem2 [0:D2-1];
  reg  [W2-1:0] rd2;
  always @(posedge bus_clock) begin
    if (we) mem2[waddr[A2-1:0]] <= rep2[W2-1:0];
    rd2 <= mem2[raddr[A2-1:0]];
  end
  wire [63:0] rdx2 = {{(64-W2){1'b0}}, rd2};
  assign fold2 = rdx2[31:0] ^ rdx2[63:32];
end else begin : g_nomem2
  assign fold2 = 32'd0;
end endgenerate

reg [31:0] rdata;
always @(posedge bus_clock) begin
  if (rd) begin
    case (reg_idx)
      6'd0:    rdata <= VERSION;
      6'd1:    rdata <= waddr;
      6'd2:    rdata <= wdata;
      6'd4:    rdata <= raddr;
      6'd5:    rdata <= fold1;
      6'd6:    rdata <= fold2;
      default: rdata <= 32'd0;
    endcase
  end
end

assign slave_ahb_hready = 1'b1;
assign apb_prdata  = rdata;
assign apb_pready  = 1'b1;
assign apb_pslverr = 1'b0;

endmodule
