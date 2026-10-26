`timescale 1ns/1ps
// Minimal stub IP of the USB1 trial (docs/usb1_feasibility.md): no registers, no pins. It exists only so that the tool chain sees a user IP (no "No IP specified for custom LOGIC"
// warning) and so that every AHB output is driven explicitly (the native flow ties undriven nets to 0; slave_ahb_hready = 0 would fail P&R, mem_ahb_hreadyout = 0 would stall the CPU).
// A read of the 0x60000000 window returns 0.
module usb_stub_ip (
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
assign mem_ahb_hreadyout = 1'b1;
assign mem_ahb_hresp     = 1'b0;
assign mem_ahb_hrdata    = 32'd0;
assign slave_ahb_hready  = 1'b1;
endmodule
