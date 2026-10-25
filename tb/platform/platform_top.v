`timescale 1ns/1ps
// Testbench top for the AG32 platform wrapper (platform/ag32/rtutap_sniff/logic/rtutap_platform_ip.v): a clock, one AHB master port (driven by cocotb) and the pins.
// sys_clock and bus_clock are the same net, as in the .ve (BUSCLK = SYSCLK = 100 MHz). Not part of the product.
module platform_top #(
    parameter CLK_PERIOD_PS = 10000          // even, in ps
) (
    output reg         clk,
    input  wire        resetn,
    input  wire [1:0]  htrans,
    input  wire        hwrite,
    input  wire [31:0] haddr,
    input  wire [2:0]  hsize,
    input  wire [2:0]  hburst,
    input  wire [31:0] hwdata,
    output wire        hreadyout,
    output wire        hresp,
    output wire [31:0] hrdata,
    output wire [3:0]  local_int,
    output wire        slave_hready,
    input  wire        rs485_rxd,
    output wire        rs485_txd,
    output wire        rs485_de
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;

    rtutap_platform_ip u_ip (
        .sys_clock(clk), .bus_clock(clk), .resetn(resetn), .stop(1'b0),
        .mem_ahb_htrans(htrans), .mem_ahb_hready(hreadyout), .mem_ahb_hwrite(hwrite), .mem_ahb_haddr(haddr), .mem_ahb_hsize(hsize),
        .mem_ahb_hburst(hburst), .mem_ahb_hwdata(hwdata), .mem_ahb_hreadyout(hreadyout), .mem_ahb_hresp(hresp), .mem_ahb_hrdata(hrdata),
        .slave_ahb_hsel(), .slave_ahb_hready(slave_hready), .slave_ahb_hreadyout(1'b1), .slave_ahb_htrans(), .slave_ahb_hsize(), .slave_ahb_hburst(),
        .slave_ahb_hwrite(), .slave_ahb_haddr(), .slave_ahb_hwdata(), .slave_ahb_hresp(1'b0), .slave_ahb_hrdata(32'd0),
        .ext_dma_DMACBREQ(), .ext_dma_DMACLBREQ(), .ext_dma_DMACSREQ(), .ext_dma_DMACLSREQ(), .ext_dma_DMACCLR(4'd0), .ext_dma_DMACTC(4'd0),
        .local_int(local_int),
        .rs485_rxd(rs485_rxd), .rs485_txd(rs485_txd), .rs485_de(rs485_de)
    );
endmodule
