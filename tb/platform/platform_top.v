`timescale 1ns/1ps
// Testbench top for the AG32 platform wrapper (platform/ag32/rtutap_sniff/logic/rtutap_platform_ip.v): a clock, one AHB master port (driven by cocotb) and the pins.
// sys_clock and bus_clock are the same net, as in the .ve (BUSCLK = SYSCLK = 100 MHz). Not part of the product.
// lint waiver: the unused AHB-master / DMA outputs of the wrapper are left open on purpose
// verilator lint_off PINCONNECTEMPTY
`define IP_PORTS \
    .sys_clock(clk), .bus_clock(clk), .resetn(resetn), .stop(1'b0), \
    .mem_ahb_htrans(htrans), .mem_ahb_hready(hreadyout), .mem_ahb_hwrite(hwrite), .mem_ahb_haddr(haddr), .mem_ahb_hsize(hsize), \
    .mem_ahb_hburst(hburst), .mem_ahb_hwdata(hwdata), .mem_ahb_hreadyout(hreadyout), .mem_ahb_hresp(hresp), .mem_ahb_hrdata(hrdata), \
    .slave_ahb_hsel(), .slave_ahb_hready(slave_hready), .slave_ahb_hreadyout(1'b1), .slave_ahb_htrans(), .slave_ahb_hsize(), .slave_ahb_hburst(), \
    .slave_ahb_hwrite(), .slave_ahb_haddr(), .slave_ahb_hwdata(), .slave_ahb_hresp(1'b0), .slave_ahb_hrdata(32'd0), \
    .ext_dma_DMACBREQ(), .ext_dma_DMACLBREQ(), .ext_dma_DMACSREQ(), .ext_dma_DMACLSREQ(), .ext_dma_DMACCLR(4'd0), .ext_dma_DMACTC(4'd0), \
    .local_int(local_int), \
    .rs485_rxd(rs485_rxd), .rs485_txd(rs485_txd), .rs485_de(rs485_de), \
    .mode0(mode_sw[0]), .mode1(mode_sw[1]), .sw2(sw2), \
    .led0(led[0]), .led1(led[1]), .led2(led[2]), .led3(led[3])

module platform_top #(
    parameter CLK_PERIOD_PS = 10000,         // even, in ps
    parameter integer PREB = 4,              // MODE_PRE_BITS of the wrapper (4 = ticks of 15 clocks)
    parameter integer DEBT = 3               // MODE_DEB_TICKS of the wrapper; -1 = the wrapper's own defaults (14 bits, 123 ticks = 20 ms)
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
    output wire        rs485_de,
    input  wire [1:0]  mode_sw,              // {PIN_22, PIN_21}
    input  wire        sw2,
    output wire [3:0]  led,
    output wire [1:0]  dbg_sw_db             // the debounced switch value inside the core (testbench probe)
);
    initial clk = 1'b0;
    always #(CLK_PERIOD_PS / 2000.0) clk <= ~clk;

    generate
        if (DEBT < 0) begin : g_default
            rtutap_platform_ip u_ip (`IP_PORTS);
            assign dbg_sw_db = u_ip.u_core.sw_db;
        end else begin : g_override
            rtutap_platform_ip #(.MODE_PRE_BITS(PREB), .MODE_DEB_TICKS(DEBT)) u_ip (`IP_PORTS);
            assign dbg_sw_db = u_ip.u_core.sw_db;
        end
    endgenerate
endmodule
