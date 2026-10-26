#include "modbus_data.h"
#include <math.h>
#include <string.h>

ModbusDataModel::ModbusDataModel() {
    reset();
}

void ModbusDataModel::reset() {
    memset(coils, 0, sizeof(coils));
    memset(discrete_inputs, 0, sizeof(discrete_inputs));
    memset(holding_regs, 0, sizeof(holding_regs));
    memset(input_regs, 0, sizeof(input_regs));
    memset(&stats, 0, sizeof(stats));

    // Preset holding registers with recognizable patterns
    for (int i = 0; i < MODBUS_NUM_HOLDING_REGS; ++i) {
        holding_regs[i] = (uint16_t)(0x1000 + i);
    }
}

void ModbusDataModel::update_live_inputs(uint32_t now_ms, uint8_t slave_addr, uint32_t baud, uint16_t fault_mask) {
    // DI 0..7 mirror Coils 0..7
    for (int i = 0; i < 8; ++i) {
        discrete_inputs[i] = coils[i];
    }
    // DI 8..15: status indicators
    discrete_inputs[8] = (fault_mask != 0); // Fault active
    discrete_inputs[9] = (stats.rx_frames > 0);
    discrete_inputs[10] = (stats.bad_crc_count > 0);
    discrete_inputs[11] = (stats.exception_count > 0);
    for (int i = 12; i < 16; ++i) {
        discrete_inputs[i] = false;
    }

    // IR 0: Uptime in seconds
    input_regs[0] = (uint16_t)(now_ms / 1000);

    // IR 1: Temperature x10: 25.0 C +/- 5.0 C (200 .. 300) over a 60-second cycle
    float cycle = (float)(now_ms % 60000) / 60000.0f;
    float temp_c = 25.0f + 5.0f * sinf(cycle * 2.0f * 3.14159265f);
    input_regs[1] = (uint16_t)(temp_c * 10.0f);

    // IR 2: Request counter
    input_regs[2] = (uint16_t)(stats.rx_frames & 0xFFFF);

    // IR 3: Error / fault counter
    input_regs[3] = (uint16_t)((stats.bad_crc_count + stats.exception_count) & 0xFFFF);

    // IR 4: Active fault bitmask
    input_regs[4] = fault_mask;

    // IR 5: Current slave address
    input_regs[5] = (uint16_t)slave_addr;

    // IR 6: Baud rate / 100
    input_regs[6] = (uint16_t)(baud / 100);

    // IR 7: Magic ID
    input_regs[7] = 0x4553; // "ES"

    // IR 8..15: Fixed telemetry / diagnostic markers
    for (int i = 8; i < 16; ++i) {
        input_regs[i] = (uint16_t)(0xB000 + i);
    }
}

