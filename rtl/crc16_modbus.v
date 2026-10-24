// CRC-16/MODBUS: polynomial 0xA001 (reflected 0x8005), init 0xFFFF, input and output reflected, byte-wise.
//
// One byte is folded in on every clock where valid is high; the result is in crc on the next clock.
//   clear  re-initialises the register to 0xFFFF (start of a frame). clear together with valid folds that byte into
//          the init value, so the first byte of a frame needs no dead cycle.
//   ok     crc == 0: the residual check. A frame is valid when the CRC over the whole frame, including its two CRC
//          bytes, is 0.
// Append order on the wire is low byte first: send crc[7:0], then crc[15:8] (tx_path relies on this).
// rst sets the register to 0xFFFF. At FPGA power-up (all registers 0, no reset pulse) crc = 0 and ok = 1 until the
// first clear, so a consumer must only sample ok after a cleared frame.
module crc16_modbus (
    input  wire        clk,
    input  wire        rst,         // synchronous, active high
    input  wire        clear,
    input  wire        valid,
    input  wire [7:0]  data,
    output wire [15:0] crc,
    output wire        ok
);
    localparam [15:0] POLY = 16'hA001;
    localparam [15:0] INIT = 16'hFFFF;

    // 8 shift/XOR steps, fully unrolled by synthesis into an XOR network (no table, no block RAM)
    function [15:0] step(input [15:0] c, input [7:0] d);
        integer i;
        reg [15:0] r;
        begin
            r = c ^ {8'h00, d};
            for (i = 0; i < 8; i = i + 1)
                r = r[0] ? (r >> 1) ^ POLY : r >> 1;
            step = r;
        end
    endfunction

    reg  [15:0] crc_r;
    wire [15:0] base = clear ? INIT : crc_r;

    assign crc = crc_r;
    assign ok  = (crc_r == 16'h0000);

    always @(posedge clk) begin
        if (rst)
            crc_r <= INIT;
        else if (valid)
            crc_r <= step(base, data);
        else
            crc_r <= base;
    end
endmodule
