#ifndef MODBUS_CORE_H
#define MODBUS_CORE_H

#include <stddef.h>
#include <stdint.h>
#include "fault_injection.h"
#include "modbus_data.h"

// Modbus Function Codes
#define FC_READ_COILS               0x01
#define FC_READ_DISCRETE_INPUTS     0x02
#define FC_READ_HOLDING_REGISTERS   0x03
#define FC_READ_INPUT_REGISTERS     0x04
#define FC_WRITE_SINGLE_COIL        0x05
#define FC_WRITE_SINGLE_REGISTER    0x06
#define FC_WRITE_MULTIPLE_COILS     0x0F
#define FC_WRITE_MULTIPLE_REGISTERS 0x10

// Modbus Exception Codes
#define EXC_ILLEGAL_FUNCTION        0x01
#define EXC_ILLEGAL_DATA_ADDRESS    0x02
#define EXC_ILLEGAL_DATA_VALUE      0x03
#define EXC_SLAVE_DEVICE_FAILURE    0x04

/**
 * Process a complete received Modbus RTU frame.
 *
 * @param req           Pointer to request bytes (includes CRC).
 * @param req_len       Length of request.
 * @param rsp           Output buffer for response frame (must be at least 256 bytes).
 * @param max_rsp_len   Capacity of response buffer.
 * @param slave_addr    Current slave address of this node.
 * @param data          Data model holding registers/coils/inputs.
 * @param faults        Fault injection configuration.
 * @param report        Output report detailing which faults were applied to this transaction.
 * @return              Length of response frame in bytes (0 if no response should be sent).
 */
int modbus_process_frame(const uint8_t *req,
                         size_t req_len,
                         uint8_t *rsp,
                         size_t max_rsp_len,
                         uint8_t slave_addr,
                         ModbusDataModel &data,
                         FaultConfig &faults,
                         FaultAppliedReport &report);

/**
 * Build an unsolicited "chatter" frame (e.g. simulated status broadcast).
 *
 * @param buf           Output buffer.
 * @param max_len       Buffer capacity.
 * @param slave_addr    Slave address.
 * @param seq           Sequence counter.
 * @return              Length of chatter frame.
 */
size_t modbus_build_chatter_frame(uint8_t *buf, size_t max_len, uint8_t slave_addr, uint16_t seq);

/**
 * Traffic-generator frames for bench-testing RTUtap:
 * modbus_build_gen_request  -> 01 03 00 00 00 01 + CRC (84 0A) [8 bytes]
 * modbus_build_gen_response -> 01 03 02 12 34 + CRC (B5 33) [7 bytes]
 * modbus_build_gen_bad_crc  -> 01 03 02 12 34 DE AD (bad CRC) [7 bytes]
 */
size_t modbus_build_gen_request(uint8_t *buf, size_t max_len);
size_t modbus_build_gen_response(uint8_t *buf, size_t max_len);
size_t modbus_build_gen_bad_crc(uint8_t *buf, size_t max_len);

#endif // MODBUS_CORE_H

