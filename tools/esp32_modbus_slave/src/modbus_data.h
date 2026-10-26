#ifndef MODBUS_DATA_H
#define MODBUS_DATA_H

#include <stddef.h>
#include <stdint.h>

#define MODBUS_NUM_COILS        16
#define MODBUS_NUM_DISCRETES    16
#define MODBUS_NUM_HOLDING_REGS 32
#define MODBUS_NUM_INPUT_REGS   16

struct ModbusStats {
    uint32_t rx_frames;
    uint32_t tx_frames;
    uint32_t bad_crc_count;
    uint32_t broadcast_count;
    uint32_t exception_count;
    uint32_t dropped_silent;
};

class ModbusDataModel {
public:
    ModbusDataModel();

    void reset();

    // Data buffers
    bool coils[MODBUS_NUM_COILS];
    bool discrete_inputs[MODBUS_NUM_DISCRETES];
    uint16_t holding_regs[MODBUS_NUM_HOLDING_REGS];
    uint16_t input_regs[MODBUS_NUM_INPUT_REGS];

    // Statistics
    ModbusStats stats;

    // Update dynamic inputs (uptime, sine temperature, request count, etc.)
    void update_live_inputs(uint32_t now_ms, uint8_t slave_addr, uint32_t baud, uint16_t fault_mask);
};

#endif // MODBUS_DATA_H

