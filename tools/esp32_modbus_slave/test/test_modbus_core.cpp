#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../src/modbus_core.h"
#include "../src/modbus_crc.h"
#include "../src/modbus_data.h"
#include "../src/fault_injection.h"

static void test_crc() {
    printf("[TEST] CRC-16 Modbus vector...\n");
    // Standard test vector: 01 03 00 00 00 01 -> 84 0A
    uint8_t req[8] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00 };
    uint16_t crc = modbus_crc16(req, 6);
    assert(crc == 0x0A84);

    modbus_append_crc(req, 6);
    assert(req[6] == 0x84);
    assert(req[7] == 0x0A);
    assert(modbus_check_crc(req, 8) == true);

    // Corrupt one byte
    req[0] ^= 0x01;
    assert(modbus_check_crc(req, 8) == false);
}

static void test_fc03_read_holding_registers() {
    printf("[TEST] FC 03 Read Holding Registers...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    // Preset holding register 0 = 0x1234, reg 1 = 0x5678
    data.holding_regs[0] = 0x1234;
    data.holding_regs[1] = 0x5678;

    uint8_t req[8] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00 };
    modbus_append_crc(req, 6);

    uint8_t rsp[256];
    int len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);

    assert(len == 9); // slave(1) + fc(1) + byte_count(1) + 4 bytes data + 2 CRC
    assert(modbus_check_crc(rsp, len) == true);
    assert(rsp[0] == 0x01);
    assert(rsp[1] == 0x03);
    assert(rsp[2] == 0x04);
    assert(rsp[3] == 0x12 && rsp[4] == 0x34);
    assert(rsp[5] == 0x56 && rsp[6] == 0x78);
}

static void test_fc04_read_input_registers() {
    printf("[TEST] FC 04 Read Input Registers & live update...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    data.update_live_inputs(12500, 1, 9600, 0); // 12.5 seconds uptime
    assert(data.input_regs[0] == 12);

    uint8_t req[8] = { 0x01, 0x04, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00 };
    modbus_append_crc(req, 6);

    uint8_t rsp[256];
    int len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);

    assert(len == 7);
    assert(modbus_check_crc(rsp, len) == true);
    assert(rsp[0] == 0x01);
    assert(rsp[1] == 0x04);
    assert(rsp[2] == 0x02);
    assert(rsp[3] == 0x00 && rsp[4] == 12);
}

static void test_fc01_fc05_coils() {
    printf("[TEST] FC 01 & FC 05 Coils...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    // Write coil 5 ON
    uint8_t req_w[8] = { 0x01, 0x05, 0x00, 0x05, 0xFF, 0x00, 0x00, 0x00 };
    modbus_append_crc(req_w, 6);

    uint8_t rsp[256];
    int len_w = modbus_process_frame(req_w, sizeof(req_w), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_w == 8);
    assert(data.coils[5] == true);
    assert(memcmp(req_w, rsp, 8) == 0); // Echo response

    // Read coils 0..8
    uint8_t req_r[8] = { 0x01, 0x01, 0x00, 0x00, 0x00, 0x08, 0x00, 0x00 };
    modbus_append_crc(req_r, 6);

    int len_r = modbus_process_frame(req_r, sizeof(req_r), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_r == 6);
    assert(rsp[2] == 1); // 1 byte count
    assert(rsp[3] == (1 << 5)); // Bit 5 is set
}

static void test_fc02_discrete_inputs() {
    printf("[TEST] FC 02 Read Discrete Inputs...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    // Set specific discrete inputs: DI 1 = true, DI 3 = true (binary pattern 0x0A)
    data.discrete_inputs[0] = false;
    data.discrete_inputs[1] = true;
    data.discrete_inputs[2] = false;
    data.discrete_inputs[3] = true;
    for (int i = 4; i < MODBUS_NUM_DISCRETES; ++i) {
        data.discrete_inputs[i] = false;
    }

    // Read 8 discrete inputs starting at address 0
    uint8_t req[8] = { 0x01, 0x02, 0x00, 0x00, 0x00, 0x08, 0x00, 0x00 };
    modbus_append_crc(req, 6);

    uint8_t rsp[256];
    int len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);

    assert(len == 6); // slave(1) + fc(1) + byte_count(1) + data(1) + crc(2)
    assert(modbus_check_crc(rsp, len) == true);
    assert(rsp[0] == 0x01);
    assert(rsp[1] == 0x02);
    assert(rsp[2] == 1);    // 1 byte returned
    assert(rsp[3] == 0x0A); // bits 1 and 3 set

    // Out of range: start addr 15, count 5 (total 20 > 16) -> Exception 02
    uint8_t req_bad[8] = { 0x01, 0x02, 0x00, 0x0F, 0x00, 0x05, 0x00, 0x00 };
    modbus_append_crc(req_bad, 6);

    int len_bad = modbus_process_frame(req_bad, sizeof(req_bad), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_bad == 5);
    assert(rsp[1] == 0x82); // FC 02 | 0x80
    assert(rsp[2] == EXC_ILLEGAL_DATA_ADDRESS);
}

static void test_fc0f_write_multiple_coils() {
    printf("[TEST] FC 0F Write Multiple Coils...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    // Write 6 coils starting at address 2: pattern 101011 (binary) = 0x2B
    // Bits: coil 2=1, coil 3=1, coil 4=0, coil 5=1, coil 6=0, coil 7=1
    uint8_t req[10] = {
        0x01, 0x0F, 0x00, 0x02, 0x00, 0x06, 0x01, 0x2B, 0x00, 0x00
    };
    modbus_append_crc(req, 8);

    uint8_t rsp[256];
    int len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);

    assert(len == 8); // slave(1) + fc(1) + addr(2) + count(2) + crc(2)
    assert(modbus_check_crc(rsp, len) == true);
    assert(rsp[0] == 0x01);
    assert(rsp[1] == 0x0F);
    assert(rsp[2] == 0x00 && rsp[3] == 0x02); // start addr
    assert(rsp[4] == 0x00 && rsp[5] == 0x06); // count

    // Check coils were updated in data model
    assert(data.coils[2] == true);
    assert(data.coils[3] == true);
    assert(data.coils[4] == false);
    assert(data.coils[5] == true);
    assert(data.coils[6] == false);
    assert(data.coils[7] == true);

    // Out of range: start addr 14, count 4 (total 18 > 16) -> Exception 02
    uint8_t req_oob[10] = {
        0x01, 0x0F, 0x00, 0x0E, 0x00, 0x04, 0x01, 0x0F, 0x00, 0x00
    };
    modbus_append_crc(req_oob, 8);
    int len_oob = modbus_process_frame(req_oob, sizeof(req_oob), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_oob == 5);
    assert(rsp[1] == 0x8F);
    assert(rsp[2] == EXC_ILLEGAL_DATA_ADDRESS);

    // Byte count mismatch: count=6 (needs 1 byte), but byte_count=2 -> Exception 03
    uint8_t req_bad_bc[11] = {
        0x01, 0x0F, 0x00, 0x00, 0x00, 0x06, 0x02, 0x00, 0x00, 0x00, 0x00
    };
    modbus_append_crc(req_bad_bc, 9);
    int len_bad_bc = modbus_process_frame(req_bad_bc, sizeof(req_bad_bc), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_bad_bc == 5);
    assert(rsp[1] == 0x8F);
    assert(rsp[2] == EXC_ILLEGAL_DATA_VALUE);
}

static void test_fc06_fc16_holding_registers() {
    printf("[TEST] FC 06 & FC 16 Write Registers...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    // FC 06: Write reg 2 = 0xCAFE
    uint8_t req6[8] = { 0x01, 0x06, 0x00, 0x02, 0xCA, 0xFE, 0x00, 0x00 };
    modbus_append_crc(req6, 6);

    uint8_t rsp[256];
    int len6 = modbus_process_frame(req6, sizeof(req6), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len6 == 8);
    assert(data.holding_regs[2] == 0xCAFE);

    // FC 16: Write reg 3, 4 = 0x1111, 0x2222
    uint8_t req16[13] = {
        0x01, 0x10, 0x00, 0x03, 0x00, 0x02, 0x04,
        0x11, 0x11, 0x22, 0x22, 0x00, 0x00
    };
    modbus_append_crc(req16, 11);

    int len16 = modbus_process_frame(req16, sizeof(req16), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len16 == 8);
    assert(data.holding_regs[3] == 0x1111);
    assert(data.holding_regs[4] == 0x2222);
}

static void test_malformed_requests() {
    printf("[TEST] Malformed Requests (Bad CRC, Too Short, Wrong Slave)...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;
    uint8_t rsp[256];

    // Preserve initial values
    uint16_t initial_reg5 = data.holding_regs[5];
    uint32_t initial_rx = data.stats.rx_frames;
    uint32_t initial_bad_crc = data.stats.bad_crc_count;

    // Case 1: Bad CRC on a write request (FC 06 writing reg 5 = 0xBEEF)
    uint8_t req_badcrc[8] = { 0x01, 0x06, 0x00, 0x05, 0xBE, 0xEF, 0x00, 0x00 };
    modbus_append_crc(req_badcrc, 6);
    req_badcrc[7] ^= 0xFF; // Corrupt CRC

    int len_badcrc = modbus_process_frame(req_badcrc, sizeof(req_badcrc), rsp, sizeof(rsp), 1, data, faults, report);
    // Must return 0: no reply sent!
    assert(len_badcrc == 0);
    // Data must NOT be modified!
    assert(data.holding_regs[5] == initial_reg5);
    // Bad CRC count must increment
    assert(data.stats.bad_crc_count == initial_bad_crc + 1);

    // Case 2: Truncated frame (too short, e.g. 1, 2, or 3 bytes)
    uint8_t req_short1[1] = { 0x01 };
    int len_s1 = modbus_process_frame(req_short1, 1, rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_s1 == 0);

    uint8_t req_short3[3] = { 0x01, 0x03, 0x00 };
    int len_s3 = modbus_process_frame(req_short3, 3, rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_s3 == 0);

    // Case 3: Wrong slave address (addressed to slave 2, while this node is slave 1)
    uint8_t req_wrong_slave[8] = { 0x02, 0x06, 0x00, 0x05, 0xBE, 0xEF, 0x00, 0x00 };
    modbus_append_crc(req_wrong_slave, 6);

    int len_ws = modbus_process_frame(req_wrong_slave, sizeof(req_wrong_slave), rsp, sizeof(rsp), 1, data, faults, report);
    // Must return 0: ignore silently
    assert(len_ws == 0);
    // Data must NOT be modified!
    assert(data.holding_regs[5] == initial_reg5);
    // Our node's rx_frames must NOT increment
    assert(data.stats.rx_frames == initial_rx);

    // Case 4: valid CRC but the PDU is one byte short (the CRC low byte must never be read as data)
    uint8_t req_fc06_short[7] = { 0x01, 0x06, 0x00, 0x05, 0xBE, 0x00, 0x00 };
    modbus_append_crc(req_fc06_short, 5);
    assert(modbus_process_frame(req_fc06_short, sizeof(req_fc06_short), rsp, sizeof(rsp), 1, data, faults, report) == 0);
    assert(data.holding_regs[5] == initial_reg5);

    uint8_t req_fc03_short[7] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00 };
    modbus_append_crc(req_fc03_short, 5);
    assert(modbus_process_frame(req_fc03_short, sizeof(req_fc03_short), rsp, sizeof(rsp), 1, data, faults, report) == 0);

    // FC 16 declaring 1 register (2 data bytes) but carrying only 1: no write, no reply
    uint8_t req_fc16_short[11] = { 0x01, 0x10, 0x00, 0x05, 0x00, 0x01, 0x02, 0xBE, 0x00, 0x00, 0x00 };
    modbus_append_crc(req_fc16_short, 8);
    assert(modbus_process_frame(req_fc16_short, 10, rsp, sizeof(rsp), 1, data, faults, report) == 5);   // the declared length is wrong: exception 3, not a write
    assert(rsp[1] == 0x90 && rsp[2] == 0x03);
    assert(data.holding_regs[5] == initial_reg5);
}

static void test_exceptions() {
    printf("[TEST] Exceptions (Illegal Function, Address, Value)...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    uint8_t rsp[256];

    // Illegal function: FC 0x07
    uint8_t req_fc7[8] = { 0x01, 0x07, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00 };
    modbus_append_crc(req_fc7, 6);
    int len7 = modbus_process_frame(req_fc7, sizeof(req_fc7), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len7 == 5);
    assert(rsp[1] == 0x87); // FC | 0x80
    assert(rsp[2] == EXC_ILLEGAL_FUNCTION);

    // Illegal address: read holding reg starting at 35 (max is 32)
    uint8_t req_addr[8] = { 0x01, 0x03, 0x00, 0x23, 0x00, 0x01, 0x00, 0x00 };
    modbus_append_crc(req_addr, 6);
    int len_addr = modbus_process_frame(req_addr, sizeof(req_addr), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_addr == 5);
    assert(rsp[1] == 0x83);
    assert(rsp[2] == EXC_ILLEGAL_DATA_ADDRESS);

    // Illegal value: read 0 registers
    uint8_t req_val[8] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 };
    modbus_append_crc(req_val, 6);
    int len_val = modbus_process_frame(req_val, sizeof(req_val), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len_val == 5);
    assert(rsp[1] == 0x83);
    assert(rsp[2] == EXC_ILLEGAL_DATA_VALUE);
}

static void test_broadcast() {
    printf("[TEST] Broadcast (Slave Address 0)...\n");
    ModbusDataModel data;
    FaultConfig faults;
    faults.reset();
    FaultAppliedReport report;

    // Broadcast write register 0 = 0x9999
    uint8_t req[8] = { 0x00, 0x06, 0x00, 0x00, 0x99, 0x99, 0x00, 0x00 };
    modbus_append_crc(req, 6);

    uint8_t rsp[256];
    int len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);

    // Broadcast write MUST execute
    assert(data.holding_regs[0] == 0x9999);
    assert(data.stats.broadcast_count == 1);
    // Broadcast MUST NOT send any reply
    assert(len == 0);
}

static void test_fault_injection() {
    printf("[TEST] Fault Injection Engine...\n");
    ModbusDataModel data;
    FaultConfig faults;
    FaultAppliedReport report;
    uint8_t rsp[256];

    uint8_t req[8] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00 };
    modbus_append_crc(req, 6);

    // 1. Silent mode
    faults.reset();
    faults.silent = true;
    int len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len == 0);
    assert(report.silent == true);

    // 2. Bad CRC injection
    faults.reset();
    faults.bad_crc = true;
    len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len == 7);
    assert(report.bad_crc == true);
    // Response CRC must be invalid!
    assert(modbus_check_crc(rsp, len) == false);

    // 3. Forced exception
    faults.reset();
    faults.force_exception = EXC_ILLEGAL_DATA_ADDRESS;
    len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len == 5);
    assert(rsp[1] == 0x83);
    assert(rsp[2] == EXC_ILLEGAL_DATA_ADDRESS);
    assert(report.forced_exception == true);

    // 4. Delay & gap reporting
    faults.reset();
    faults.delay_ms = 75;
    faults.gap_byte_idx = 2;
    faults.gap_ms = 15;
    len = modbus_process_frame(req, sizeof(req), rsp, sizeof(rsp), 1, data, faults, report);
    assert(len == 7);
    assert(report.delayed == true && report.delay_ms == 75);
    assert(report.gap_inserted == true && report.gap_byte_idx == 2 && report.gap_ms == 15);

    // 5. Chatter frame test
    uint8_t chatter[16];
    size_t c_len = modbus_build_chatter_frame(chatter, sizeof(chatter), 1, 0x0123);
    assert(c_len == 7);
    assert(modbus_check_crc(chatter, c_len) == true);
    assert(chatter[0] == 1);
    assert(chatter[1] == FC_READ_INPUT_REGISTERS);
    assert(chatter[2] == 2);
    assert(chatter[3] == 0x01 && chatter[4] == 0x23);
}

static void test_generator_frames() {
    printf("[TEST] Traffic generator frame construction...\n");
    uint8_t buf[16];

    // Buffer capacity boundary checks
    assert(modbus_build_gen_request(buf, 7) == 0);
    assert(modbus_build_gen_response(buf, 6) == 0);
    assert(modbus_build_gen_bad_crc(buf, 6) == 0);

    // Request: 01 03 00 00 00 01 84 0A
    size_t rlen = modbus_build_gen_request(buf, sizeof(buf));
    assert(rlen == 8);
    const uint8_t expected_req[8] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A };
    assert(memcmp(buf, expected_req, 8) == 0);
    assert(modbus_check_crc(buf, 8) == true);

    // Response: 01 03 02 12 34 B5 33
    size_t plen = modbus_build_gen_response(buf, sizeof(buf));
    assert(plen == 7);
    const uint8_t expected_rsp[7] = { 0x01, 0x03, 0x02, 0x12, 0x34, 0xB5, 0x33 };
    assert(memcmp(buf, expected_rsp, 7) == 0);
    assert(modbus_check_crc(buf, 7) == true);

    // Bad CRC frame: 01 03 02 12 34 DE AD
    size_t blen = modbus_build_gen_bad_crc(buf, sizeof(buf));
    assert(blen == 7);
    const uint8_t expected_bad[7] = { 0x01, 0x03, 0x02, 0x12, 0x34, 0xDE, 0xAD };
    assert(memcmp(buf, expected_bad, 7) == 0);
    assert(modbus_check_crc(buf, 7) == false);
}

int main() {
    printf("=== ESP32 Modbus Slave Core Unit Tests ===\n");
    test_crc();
    test_fc03_read_holding_registers();
    test_fc04_read_input_registers();
    test_fc01_fc05_coils();
    test_fc02_discrete_inputs();
    test_fc0f_write_multiple_coils();
    test_fc06_fc16_holding_registers();
    test_malformed_requests();
    test_exceptions();
    test_broadcast();
    test_fault_injection();
    test_generator_frames();
    printf("=== ALL UNIT TESTS PASSED ===\n");
    return 0;
}
