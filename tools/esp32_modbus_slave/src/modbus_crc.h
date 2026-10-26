#ifndef MODBUS_CRC_H
#define MODBUS_CRC_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Calculate 16-bit Modbus RTU CRC over data.
 * Polynomial: 0xA001, initial: 0xFFFF.
 */
uint16_t modbus_crc16(const uint8_t *data, size_t len);

/**
 * Verify CRC of frame (includes 2-byte CRC at the end).
 * Returns true if calculated residual is 0.
 */
bool modbus_check_crc(const uint8_t *frame, size_t len);

/**
 * Append 2-byte CRC to data (low byte first, then high byte).
 * Buffer at data must have space for len + 2 bytes.
 */
void modbus_append_crc(uint8_t *frame, size_t len);

#ifdef __cplusplus
}
#endif

#endif // MODBUS_CRC_H

