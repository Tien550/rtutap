#include "modbus_core.h"
#include "modbus_crc.h"
#include <string.h>

static int make_exception_response(uint8_t *rsp, uint8_t slave, uint8_t fc, uint8_t exc_code) {
    rsp[0] = slave;
    rsp[1] = (uint8_t)(fc | 0x80);
    rsp[2] = exc_code;
    modbus_append_crc(rsp, 3);
    return 5;
}

int modbus_process_frame(const uint8_t *req,
                         size_t req_len,
                         uint8_t *rsp,
                         size_t max_rsp_len,
                         uint8_t slave_addr,
                         ModbusDataModel &data,
                         FaultConfig &faults,
                         FaultAppliedReport &report) {
    memset(&report, 0, sizeof(report));

    // 1. Minimum frame validation (slave, fc, crc_lo, crc_hi)
    if (req_len < 4) {
        return 0;
    }

    // 2. Validate incoming CRC
    if (!modbus_check_crc(req, req_len)) {
        data.stats.bad_crc_count++;
        return 0; // Silent drop on bad incoming CRC (Modbus standard)
    }

    uint8_t req_slave = req[0];
    uint8_t req_fc = req[1];
    const uint8_t *pdu = &req[1];
    size_t pdu_len = req_len - 3; // Excluding slave and 2 CRC bytes

    bool is_broadcast = (req_slave == 0);

    // 3. Address match check
    if (!is_broadcast && req_slave != slave_addr) {
        return 0; // Frame addressed to another slave
    }

    data.stats.rx_frames++;
    if (is_broadcast) {
        data.stats.broadcast_count++;
    }

    // 4. Fault check: silent mode
    if (faults.silent) {
        report.silent = true;
        data.stats.dropped_silent++;
        if (faults.silent_once) {
            faults.silent = false;
        }
        return 0;
    }

    // Check delay fault
    if (faults.delay_ms > 0) {
        report.delayed = true;
        report.delay_ms = faults.delay_ms;
        if (faults.delay_once) {
            faults.delay_ms = 0;
        }
    }

    // Check gap fault
    if (faults.gap_byte_idx >= 0 && faults.gap_ms > 0) {
        report.gap_inserted = true;
        report.gap_byte_idx = faults.gap_byte_idx;
        report.gap_ms = faults.gap_ms;
        if (faults.gap_once) {
            faults.gap_byte_idx = -1;
            faults.gap_ms = 0;
        }
    }

    // 5. Fault check: forced exception
    if (faults.force_exception > 0) {
        report.forced_exception = true;
        report.exception_code = faults.force_exception;
        data.stats.exception_count++;
        int len = make_exception_response(rsp, slave_addr, req_fc, faults.force_exception);
        if (faults.exc_once) {
            faults.force_exception = 0;
        }
        if (is_broadcast) return 0;

        // Apply bad CRC if configured
        if (faults.bad_crc) {
            report.bad_crc = true;
            rsp[len - 1] ^= 0xFF;
            if (faults.bad_crc_once) faults.bad_crc = false;
        }
        return len;
    }

    int rsp_len = 0;

    switch (req_fc) {
        case FC_READ_COILS:
        case FC_READ_DISCRETE_INPUTS: {
            if (pdu_len < 5) return 0;      // fc + addr(2) + count/value(2)
            uint16_t start_addr = (uint16_t)((pdu[1] << 8) | pdu[2]);
            uint16_t count = (uint16_t)((pdu[3] << 8) | pdu[4]);

            if (count < 1 || count > 2000) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_VALUE);
                break;
            }

            size_t max_items = (req_fc == FC_READ_COILS) ? MODBUS_NUM_COILS : MODBUS_NUM_DISCRETES;
            if ((size_t)start_addr + count > max_items) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_ADDRESS);
                break;
            }

            uint8_t byte_count = (uint8_t)((count + 7) / 8);
            if ((size_t)(3 + byte_count + 2) > max_rsp_len) return 0;

            rsp[0] = slave_addr;
            rsp[1] = req_fc;
            rsp[2] = byte_count;
            memset(&rsp[3], 0, byte_count);

            const bool *src = (req_fc == FC_READ_COILS) ? data.coils : data.discrete_inputs;
            for (uint16_t i = 0; i < count; ++i) {
                if (src[start_addr + i]) {
                    rsp[3 + (i / 8)] |= (uint8_t)(1 << (i % 8));
                }
            }

            rsp_len = 3 + byte_count;
            modbus_append_crc(rsp, rsp_len);
            rsp_len += 2;
            break;
        }

        case FC_READ_HOLDING_REGISTERS:
        case FC_READ_INPUT_REGISTERS: {
            if (pdu_len < 5) return 0;      // fc + addr(2) + count/value(2)
            uint16_t start_addr = (uint16_t)((pdu[1] << 8) | pdu[2]);
            uint16_t count = (uint16_t)((pdu[3] << 8) | pdu[4]);

            if (count < 1 || count > 125) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_VALUE);
                break;
            }

            size_t max_items = (req_fc == FC_READ_HOLDING_REGISTERS) ? MODBUS_NUM_HOLDING_REGS : MODBUS_NUM_INPUT_REGS;
            if ((size_t)start_addr + count > max_items) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_ADDRESS);
                break;
            }

            uint8_t byte_count = (uint8_t)(count * 2);
            if ((size_t)(3 + byte_count + 2) > max_rsp_len) return 0;

            rsp[0] = slave_addr;
            rsp[1] = req_fc;
            rsp[2] = byte_count;

            const uint16_t *src = (req_fc == FC_READ_HOLDING_REGISTERS) ? data.holding_regs : data.input_regs;
            for (uint16_t i = 0; i < count; ++i) {
                uint16_t val = src[start_addr + i];
                rsp[3 + i * 2] = (uint8_t)(val >> 8);
                rsp[3 + i * 2 + 1] = (uint8_t)(val & 0xFF);
            }

            rsp_len = 3 + byte_count;
            modbus_append_crc(rsp, rsp_len);
            rsp_len += 2;
            break;
        }

        case FC_WRITE_SINGLE_COIL: {
            if (pdu_len < 5) return 0;      // fc + addr(2) + count/value(2)
            uint16_t addr = (uint16_t)((pdu[1] << 8) | pdu[2]);
            uint16_t val = (uint16_t)((pdu[3] << 8) | pdu[4]);

            if (val != 0x0000 && val != 0xFF00) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_VALUE);
                break;
            }

            if (addr >= MODBUS_NUM_COILS) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_ADDRESS);
                break;
            }

            data.coils[addr] = (val == 0xFF00);

            if (is_broadcast) {
                return 0; // Never reply to broadcast
            }

            // Echo request
            memcpy(rsp, req, 6);
            modbus_append_crc(rsp, 6);
            rsp_len = 8;
            break;
        }

        case FC_WRITE_SINGLE_REGISTER: {
            if (pdu_len < 5) return 0;      // fc + addr(2) + count/value(2)
            uint16_t addr = (uint16_t)((pdu[1] << 8) | pdu[2]);
            uint16_t val = (uint16_t)((pdu[3] << 8) | pdu[4]);

            if (addr >= MODBUS_NUM_HOLDING_REGS) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_ADDRESS);
                break;
            }

            data.holding_regs[addr] = val;

            if (is_broadcast) {
                return 0; // Never reply to broadcast
            }

            // Echo request
            memcpy(rsp, req, 6);
            modbus_append_crc(rsp, 6);
            rsp_len = 8;
            break;
        }

        case FC_WRITE_MULTIPLE_COILS: {
            if (pdu_len < 6) return 0;      // fc + addr(2) + count(2) + byte count
            uint16_t addr = (uint16_t)((pdu[1] << 8) | pdu[2]);
            uint16_t count = (uint16_t)((pdu[3] << 8) | pdu[4]);
            uint8_t byte_count = pdu[5];

            uint8_t expected_bytes = (uint8_t)((count + 7) / 8);
            if (count < 1 || count > 1968 || byte_count != expected_bytes || pdu_len < 6 + (size_t)byte_count) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_VALUE);
                break;
            }

            if ((size_t)addr + count > MODBUS_NUM_COILS) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_ADDRESS);
                break;
            }

            const uint8_t *coil_bytes = &pdu[6];
            for (uint16_t i = 0; i < count; ++i) {
                bool state = (coil_bytes[i / 8] & (1 << (i % 8))) != 0;
                data.coils[addr + i] = state;
            }

            if (is_broadcast) {
                return 0;
            }

            // Response: slave, FC, addr_hi, addr_lo, count_hi, count_lo, CRC
            rsp[0] = slave_addr;
            rsp[1] = req_fc;
            rsp[2] = (uint8_t)(addr >> 8);
            rsp[3] = (uint8_t)(addr & 0xFF);
            rsp[4] = (uint8_t)(count >> 8);
            rsp[5] = (uint8_t)(count & 0xFF);
            modbus_append_crc(rsp, 6);
            rsp_len = 8;
            break;
        }

        case FC_WRITE_MULTIPLE_REGISTERS: {
            if (pdu_len < 6) return 0;      // fc + addr(2) + count(2) + byte count
            uint16_t addr = (uint16_t)((pdu[1] << 8) | pdu[2]);
            uint16_t count = (uint16_t)((pdu[3] << 8) | pdu[4]);
            uint8_t byte_count = pdu[5];

            if (count < 1 || count > 123 || byte_count != (count * 2) || pdu_len < 6 + (size_t)byte_count) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_VALUE);
                break;
            }

            if ((size_t)addr + count > MODBUS_NUM_HOLDING_REGS) {
                data.stats.exception_count++;
                rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_DATA_ADDRESS);
                break;
            }

            const uint8_t *val_bytes = &pdu[6];
            for (uint16_t i = 0; i < count; ++i) {
                uint16_t val = (uint16_t)((val_bytes[i * 2] << 8) | val_bytes[i * 2 + 1]);
                data.holding_regs[addr + i] = val;
            }

            if (is_broadcast) {
                return 0;
            }

            // Response: slave, FC, addr_hi, addr_lo, count_hi, count_lo, CRC
            rsp[0] = slave_addr;
            rsp[1] = req_fc;
            rsp[2] = (uint8_t)(addr >> 8);
            rsp[3] = (uint8_t)(addr & 0xFF);
            rsp[4] = (uint8_t)(count >> 8);
            rsp[5] = (uint8_t)(count & 0xFF);
            modbus_append_crc(rsp, 6);
            rsp_len = 8;
            break;
        }

        default:
            // Unsupported function code
            data.stats.exception_count++;
            rsp_len = make_exception_response(rsp, slave_addr, req_fc, EXC_ILLEGAL_FUNCTION);
            break;
    }

    if (is_broadcast) {
        return 0; // Broadcast writes never reply
    }

    if (rsp_len > 0) {
        data.stats.tx_frames++;

        // Apply bad CRC fault if configured
        if (faults.bad_crc) {
            report.bad_crc = true;
            rsp[rsp_len - 1] ^= 0xFF; // Invert last CRC byte
            if (faults.bad_crc_once) {
                faults.bad_crc = false;
            }
        }
    }

    return rsp_len;
}

size_t modbus_build_chatter_frame(uint8_t *buf, size_t max_len, uint8_t slave_addr, uint16_t seq) {
    if (max_len < 7) return 0;
    // Build an unsolicited telemetry frame: slave, FC 04, byte_count 2, seq_hi, seq_lo, CRC
    buf[0] = slave_addr;
    buf[1] = FC_READ_INPUT_REGISTERS;
    buf[2] = 2;
    buf[3] = (uint8_t)(seq >> 8);
    buf[4] = (uint8_t)(seq & 0xFF);
    modbus_append_crc(buf, 5);
    return 7;
}

size_t modbus_build_gen_request(uint8_t *buf, size_t max_len) {
    if (max_len < 8) return 0;
    // Standard test request: 01 03 00 00 00 01 + CRC (84 0A)
    buf[0] = 0x01;
    buf[1] = 0x03;
    buf[2] = 0x00;
    buf[3] = 0x00;
    buf[4] = 0x00;
    buf[5] = 0x01;
    modbus_append_crc(buf, 6);
    return 8;
}

size_t modbus_build_gen_response(uint8_t *buf, size_t max_len) {
    if (max_len < 7) return 0;
    // Standard test response: 01 03 02 12 34 + CRC (B5 33)
    buf[0] = 0x01;
    buf[1] = 0x03;
    buf[2] = 0x02;
    buf[3] = 0x12;
    buf[4] = 0x34;
    modbus_append_crc(buf, 5);
    return 7;
}

size_t modbus_build_gen_bad_crc(uint8_t *buf, size_t max_len) {
    if (max_len < 7) return 0;
    // Standard test response with intentionally corrupted CRC (DE AD instead of B5 33)
    buf[0] = 0x01;
    buf[1] = 0x03;
    buf[2] = 0x02;
    buf[3] = 0x12;
    buf[4] = 0x34;
    buf[5] = 0xDE;
    buf[6] = 0xAD;
    return 7;
}
