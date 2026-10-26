#ifndef FAULT_INJECTION_H
#define FAULT_INJECTION_H

#include <stddef.h>
#include <stdint.h>

enum ChatterMode {
    CHATTER_OFF = 0,
    CHATTER_POLITE = 1, // Waits for >= t3.5 bus idle before sending
    CHATTER_RUDE = 2    // Sends regardless of bus state, provoking collisions
};

struct FaultConfig {
    uint32_t delay_ms;          // Artificial response delay
    bool delay_once;

    int gap_byte_idx;           // Insert pause after this byte index (-1 = off)
    uint32_t gap_ms;            // Gap duration (ms), EN kept high
    bool gap_once;

    bool bad_crc;               // Corrupt outgoing response CRC
    bool bad_crc_once;

    bool silent;                // Do not respond
    bool silent_once;

    uint8_t force_exception;    // 0 = normal, 1..255 = forced exception code
    bool exc_once;

    ChatterMode chatter_mode;   // Off, polite, or rude
    uint32_t chatter_period_ms; // Period between chatter frames
    uint32_t last_chatter_ms;

    void reset() {
        delay_ms = 0;
        delay_once = false;
        gap_byte_idx = -1;
        gap_ms = 0;
        gap_once = false;
        bad_crc = false;
        bad_crc_once = false;
        silent = false;
        silent_once = false;
        force_exception = 0;
        exc_once = false;
        chatter_mode = CHATTER_OFF;
        chatter_period_ms = 0;
        last_chatter_ms = 0;
    }

    uint16_t get_active_mask() const {
        uint16_t m = 0;
        if (delay_ms > 0) m |= (1 << 0);
        if (gap_byte_idx >= 0) m |= (1 << 1);
        if (bad_crc) m |= (1 << 2);
        if (silent) m |= (1 << 3);
        if (force_exception > 0) m |= (1 << 4);
        if (chatter_mode != CHATTER_OFF) m |= (1 << 5);
        return m;
    }
};

struct FaultAppliedReport {
    bool delayed;
    uint32_t delay_ms;
    bool gap_inserted;
    int gap_byte_idx;
    uint32_t gap_ms;
    bool bad_crc;
    bool silent;
    bool forced_exception;
    uint8_t exception_code;
};

#endif // FAULT_INJECTION_H

