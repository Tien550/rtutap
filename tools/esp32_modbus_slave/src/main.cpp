#include <Arduino.h>
#include <Preferences.h>
#include "driver/uart.h"
#include "fault_injection.h"
#include "modbus_core.h"
#include "modbus_crc.h"
#include "modbus_data.h"

// Default pins (overridable in platformio.ini per board env)
#ifndef PIN_RX
#define PIN_RX 16 // GPIO16 on classic ESP32, GPIO4 on ESP32-S3
#endif
#ifndef PIN_TX
#define PIN_TX 17 // GPIO17 on classic ESP32, GPIO5 on ESP32-S3
#endif
#ifndef PIN_EN
#define PIN_EN 4  // GPIO4 on classic ESP32, GPIO6 on ESP32-S3
#endif

// UART port selection
#define RS485_UART_NUM UART_NUM_1
#define RS485_SERIAL   Serial1

// State
static ModbusDataModel dataModel;
static FaultConfig faults;
static Preferences prefs;

static uint8_t slaveAddress = 1;
static uint32_t currentBaud = 9600;
static char currentParity = 'E';
static uint8_t currentStopBits = 1;
static uint32_t charBits = 11; // 1 start + 8 data + 1 parity + 1 stop = 11
static uint32_t t35_us = 4010;
static uint32_t t15_us = 1718;

// Buffers
static uint8_t rxBuffer[300];
static size_t rxLen = 0;
static uint32_t lastRxByteUs = 0;
static uint32_t lastBusActivityUs = 0;
static bool transmitting = false;
static uint16_t chatterSeq = 0;

// Traffic generator state
static bool gen_enabled = false;
static uint32_t gen_period_ms = 1000;
static uint32_t gen_cycle_counter = 0;
static uint8_t gen_step = 0;
static uint32_t gen_cycle_start_ms = 0;
static uint32_t gen_next_tx_ms = 0;

// Console line buffer
static char cmdBuf[128];
static size_t cmdLen = 0;

// ---- Forward declarations ---------------------------------------------------
static void printHelp();
static void printStatus();
static bool configureLine(uint32_t baud, char parity, uint8_t stopbits, bool saveToNvs);
static void sendResponse(const uint8_t *frame, size_t len, const FaultAppliedReport &report, const char *tag = NULL);
static void handleConsoleInput();
static void executeCommand(char *cmd);

// ---- Timing calculation -----------------------------------------------------
static void updateTimings() {
    charBits = 1 + 8 + (currentParity == 'N' ? 0 : 1) + currentStopBits;
    if (currentBaud > 19200) {
        t35_us = 1750;
        t15_us = 750;
    } else {
        t35_us = (uint32_t)((3500000ULL * charBits + currentBaud / 2) / currentBaud);
        t15_us = (uint32_t)((1500000ULL * charBits + currentBaud / 2) / currentBaud);
    }
}

// ---- UART configuration -----------------------------------------------------
static uint32_t getArduinoSerialConfig(char parity, uint8_t stopbits) {
    if (parity == 'N' && stopbits == 1) return SERIAL_8N1;
    if (parity == 'E' && stopbits == 1) return SERIAL_8E1;
    if (parity == 'O' && stopbits == 1) return SERIAL_8O1;
    if (parity == 'N' && stopbits == 2) return SERIAL_8N2;
    if (parity == 'E' && stopbits == 2) return SERIAL_8E2;
    if (parity == 'O' && stopbits == 2) return SERIAL_8O2;
    return 0; // Unsupported
}

static bool configureLine(uint32_t baud, char parity, uint8_t stopbits, bool saveToNvs) {
    parity = toupper(parity);
    if (parity != 'N' && parity != 'E' && parity != 'O') {
        Serial.printf("ERROR: Unsupported parity '%c'. Use N, E, or O.\r\n", parity);
        return false;
    }
    if (stopbits != 1 && stopbits != 2) {
        Serial.printf("ERROR: Unsupported stop bits '%d'. Use 1 or 2.\r\n", stopbits);
        return false;
    }

    uint32_t serConfig = getArduinoSerialConfig(parity, stopbits);
    if (serConfig == 0) {
        Serial.printf("ERROR: Unsupported combination: 8%c%d.\r\n", parity, stopbits);
        return false;
    }

    RS485_SERIAL.end();
    delay(10);

    RS485_SERIAL.begin(baud, serConfig, PIN_RX, PIN_TX);

    // Immediate delivery configuration (RX FIFO threshold = 1 byte, timeout = 1 symbol)
    // Minimizes byte timestamp uncertainty for microsecond t3.5 detection
    RS485_SERIAL.setRxFIFOFull(1);
    RS485_SERIAL.setRxTimeout(1);
    uart_set_rx_full_threshold(RS485_UART_NUM, 1);
    uart_set_rx_timeout(RS485_UART_NUM, 1);

    currentBaud = baud;
    currentParity = parity;
    currentStopBits = stopbits;
    updateTimings();

    if (saveToNvs) {
        prefs.begin("rtuslave", false);
        prefs.putUInt("baud", baud);
        prefs.putChar("parity", parity);
        prefs.putUChar("stop", stopbits);
        prefs.end();
    }

    Serial.printf("Line configured: %u baud, 8%c%d (t1.5=%u us, t3.5=%u us)\r\n",
                  (unsigned)currentBaud, currentParity, currentStopBits, (unsigned)t15_us, (unsigned)t35_us);
    return true;
}

// ---- Transmit with hardware-verified DE timing ------------------------------
static void sendResponse(const uint8_t *frame, size_t len, const FaultAppliedReport &report, const char *tag) {
    if (len == 0) return;

    transmitting = true;

    // Apply delay fault if requested
    if (report.delayed && report.delay_ms > 0) {
        delay(report.delay_ms);
    }

    // Drive RS-485 driver enable HIGH
    digitalWrite(PIN_EN, HIGH);
    // Small lead time (~5-10 us) before start bit
    delayMicroseconds(10);

    if (report.gap_inserted && report.gap_byte_idx >= 0 && (size_t)report.gap_byte_idx < len) {
        // Transmit bytes up to gap_byte_idx
        size_t part1 = report.gap_byte_idx + 1;
        RS485_SERIAL.write(frame, part1);
        RS485_SERIAL.flush();
        // Wait until shifter has cleared
        uart_wait_tx_done(RS485_UART_NUM, pdMS_TO_TICKS(100));

        // Inter-character gap violation with EN KEPT HIGH
        delay(report.gap_ms);

        // Transmit remaining bytes
        if (len > part1) {
            RS485_SERIAL.write(&frame[part1], len - part1);
            RS485_SERIAL.flush();
            uart_wait_tx_done(RS485_UART_NUM, pdMS_TO_TICKS(100));
        }
    } else {
        // Normal transmission: write all bytes back-to-back
        RS485_SERIAL.write(frame, len);
        RS485_SERIAL.flush();
        // CRITICAL: Release EN ONLY after uart_wait_tx_done() confirms the shifter is empty!
        uart_wait_tx_done(RS485_UART_NUM, pdMS_TO_TICKS(100));
    }

    // Short tail time before disabling driver
    delayMicroseconds(5);
    digitalWrite(PIN_EN, LOW);

    // Flush any echoed bytes in RX buffer
    while (RS485_SERIAL.available()) {
        RS485_SERIAL.read();
    }

    lastBusActivityUs = micros();
    transmitting = false;

    // Console logging
    Serial.printf("[%lu ms] TX ", (unsigned long)millis());
    if (tag) {
        Serial.printf("[%s] ", tag);
    }
    Serial.printf("(%u bytes): ", (unsigned)len);
    for (size_t i = 0; i < len; ++i) {
        Serial.printf("%02X ", frame[i]);
    }
    if (report.delayed) Serial.printf("[DELAY %ums] ", (unsigned)report.delay_ms);
    if (report.gap_inserted) Serial.printf("[GAP after #%d: %ums] ", report.gap_byte_idx, (unsigned)report.gap_ms);
    if (report.bad_crc) Serial.print("[BAD_CRC] ");
    if (report.forced_exception) Serial.printf("[FORCED_EXC %02X] ", (unsigned)report.exception_code);
    Serial.println();
}

// ---- Setup & Loop -----------------------------------------------------------
void setup() {
    // 1. USB Serial console
    Serial.begin(115200);

    // 2. RS-485 Driver Enable Pin: Output, start LOW (safe receive mode)
    pinMode(PIN_EN, OUTPUT);
    digitalWrite(PIN_EN, LOW);

    // 3. Load configuration from NVS
    prefs.begin("rtuslave", true);
    slaveAddress = prefs.getUChar("addr", 1);
    currentBaud = prefs.getUInt("baud", 9600);
    currentParity = prefs.getChar("parity", 'E');
    currentStopBits = prefs.getUChar("stop", 1);
    prefs.end();

    // 4. Configure RS-485 UART
    configureLine(currentBaud, currentParity, currentStopBits, false);

    // 5. Initialize data model and fault config
    dataModel.reset();
    faults.reset();

    delay(200);
    Serial.println("\r\n========================================================");
    Serial.println("  RTUtap Bench-Test: ESP32 Modbus RTU Slave Simulator   ");
    Serial.println("========================================================");
    Serial.printf("Slave Address: %u\r\n", slaveAddress);
    Serial.printf("RS-485 Pins:   RX=GPIO%d, TX=GPIO%d, EN=GPIO%d\r\n", PIN_RX, PIN_TX, PIN_EN);
    Serial.println("Type 'help' for console commands.\r\n");
}

void loop() {
    uint32_t nowUs = micros();
    uint32_t nowMs = millis();

    // 1. Process USB console commands
    handleConsoleInput();

    // 2. Read incoming RS-485 bytes
    while (RS485_SERIAL.available()) {
        int b = RS485_SERIAL.read();
        if (b >= 0 && !transmitting) {
            if (rxLen < sizeof(rxBuffer)) {
                rxBuffer[rxLen++] = (uint8_t)b;
            }
            lastRxByteUs = nowUs;
            lastBusActivityUs = nowUs;
        }
    }

    // 3. Check for request frame completion by line silence >= t3.5
    if (rxLen > 0 && !transmitting) {
        if ((nowUs - lastRxByteUs) >= t35_us) {
            // Log incoming request
            Serial.printf("[%lu ms] RX (%u bytes): ", (unsigned long)nowMs, (unsigned)rxLen);
            for (size_t i = 0; i < rxLen; ++i) {
                Serial.printf("%02X ", rxBuffer[i]);
            }

            // Update live dynamic registers right before processing
            dataModel.update_live_inputs(nowMs, slaveAddress, currentBaud, faults.get_active_mask());

            uint8_t rspBuf[256];
            FaultAppliedReport report;
            int rspLen = modbus_process_frame(rxBuffer, rxLen, rspBuf, sizeof(rspBuf),
                                              slaveAddress, dataModel, faults, report);

            if (report.silent) {
                Serial.println("-> [SILENT: Response suppressed]");
            } else if (rspLen > 0) {
                Serial.println();
                sendResponse(rspBuf, (size_t)rspLen, report);
            } else {
                Serial.println("-> [No reply (broadcast write, bad CRC, or other slave)]");
            }

            // Reset receive buffer for next frame
            rxLen = 0;
        }
    }

    // 4. Handle Chatter fault injection (unsolicited frames)
    if (faults.chatter_mode != CHATTER_OFF && faults.chatter_period_ms > 0) {
        if (nowMs - faults.last_chatter_ms >= faults.chatter_period_ms) {
            bool canSend = false;
            if (faults.chatter_mode == CHATTER_RUDE) {
                canSend = true; // Send regardless of bus state
            } else if (faults.chatter_mode == CHATTER_POLITE) {
                // Must wait for >= t3.5 silence
                if ((micros() - lastBusActivityUs) >= t35_us && rxLen == 0) {
                    canSend = true;
                }
            }

            if (canSend) {
                uint8_t chatterBuf[16];
                size_t cLen = modbus_build_chatter_frame(chatterBuf, sizeof(chatterBuf), slaveAddress, ++chatterSeq);
                FaultAppliedReport cReport;
                memset(&cReport, 0, sizeof(cReport));
                Serial.printf("[%lu ms] CHATTER (%s): ", (unsigned long)nowMs,
                              faults.chatter_mode == CHATTER_POLITE ? "POLITE" : "RUDE");
                sendResponse(chatterBuf, cLen, cReport);
                faults.last_chatter_ms = nowMs;
            }
        }
    }

    // 5. Handle Traffic Generator
    if (gen_enabled) {
        if ((int32_t)(nowMs - gen_next_tx_ms) >= 0) {
            if (gen_step == 0) {
                // Emit request (01 03 00 00 00 01 84 0A)
                uint8_t buf[16];
                size_t len = modbus_build_gen_request(buf, sizeof(buf));
                FaultAppliedReport rep;
                memset(&rep, 0, sizeof(rep));
                sendResponse(buf, len, rep, "GEN REQ");
                gen_step = 1;
                gen_next_tx_ms = nowMs + 20; // Response follows 20 ms later
            } else if (gen_step == 1) {
                // Emit response (01 03 02 12 34 B5 33)
                uint8_t buf[16];
                size_t len = modbus_build_gen_response(buf, sizeof(buf));
                FaultAppliedReport rep;
                memset(&rep, 0, sizeof(rep));
                sendResponse(buf, len, rep, "GEN RSP");
                if (gen_cycle_counter % 5 == 0) {
                    // Every 5th cycle, emit an extra frame with bad CRC 20 ms later
                    gen_step = 2;
                    gen_next_tx_ms = nowMs + 20;
                } else {
                    gen_step = 0;
                    gen_cycle_counter++;
                    gen_cycle_start_ms += gen_period_ms;
                    if ((int32_t)(nowMs - gen_cycle_start_ms) >= 0) {
                        gen_cycle_start_ms = nowMs + gen_period_ms;
                    }
                    gen_next_tx_ms = gen_cycle_start_ms;
                }
            } else if (gen_step == 2) {
                // Emit bad CRC frame (01 03 02 12 34 DE AD)
                uint8_t buf[16];
                size_t len = modbus_build_gen_bad_crc(buf, sizeof(buf));
                FaultAppliedReport rep;
                memset(&rep, 0, sizeof(rep));
                rep.bad_crc = true;
                sendResponse(buf, len, rep, "GEN BAD_CRC");
                gen_step = 0;
                gen_cycle_counter++;
                gen_cycle_start_ms += gen_period_ms;
                if ((int32_t)(nowMs - gen_cycle_start_ms) >= 0) {
                    gen_cycle_start_ms = nowMs + gen_period_ms;
                }
                gen_next_tx_ms = gen_cycle_start_ms;
            }
        }
    }
}

// ---- Console Command Processor ----------------------------------------------
static void handleConsoleInput() {
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\r' || c == '\n') {
            if (cmdLen > 0) {
                cmdBuf[cmdLen] = '\0';
                executeCommand(cmdBuf);
                cmdLen = 0;
            }
        } else if (c == '\b' || c == 127) {
            if (cmdLen > 0) cmdLen--;
        } else if (cmdLen < sizeof(cmdBuf) - 1) {
            cmdBuf[cmdLen++] = c;
        }
    }
}

static void printHelp() {
    Serial.println("\r\n=== ESP32 Modbus Slave Commands ===");
    Serial.println("  help                       Show this help message");
    Serial.println("  status                     Show current configuration, stats and faults");
    Serial.println("  addr <1-247>               Change slave address");
    Serial.println("  line <baud> <N|E|O> <1|2>  Change UART line configuration (e.g. line 9600 E 1)");
    Serial.println("\r\n=== Fault Injection Commands ===");
    Serial.println("  delay <ms> [once]          Artificial response delay (slow slave)");
    Serial.println("  gap <idx> <ms> [once]      Pause after byte <idx> with EN high (t1.5 violation)");
    Serial.println("  badcrc [on|off|once]       Corrupt outgoing response CRC");
    Serial.println("  silent [on|off|once]       Do not respond to requests");
    Serial.println("  exc <code> [once]          Force exception response (e.g. exc 2)");
    Serial.println("  chatter polite <ms>        Send unsolicited frame every <ms> (waits for bus idle)");
    Serial.println("  chatter rude <ms>          Send unsolicited frame every <ms> (provokes collisions)");
    Serial.println("  chatter off                Disable chatter");
    Serial.println("\r\n=== Traffic Generator Commands ===");
    Serial.println("  gen on <period_ms>         Start traffic generator (REQ, +20ms RSP, every 5th +20ms BAD_CRC)");
    Serial.println("  gen off                    Stop traffic generator");
    Serial.println("  reset                      Clear all active faults, stop generator, reset statistics\r\n");
}

static void printStatus() {
    Serial.println("\r\n--- Status ---");
    Serial.printf("Slave Address:   %u\r\n", (unsigned)slaveAddress);
    Serial.printf("Line Settings:   %u baud, 8%c%d (t1.5=%u us, t3.5=%u us)\r\n",
                  (unsigned)currentBaud, currentParity, currentStopBits, (unsigned)t15_us, (unsigned)t35_us);
    Serial.printf("Hardware Pins:   RX=GPIO%d, TX=GPIO%d, EN=GPIO%d\r\n", PIN_RX, PIN_TX, PIN_EN);
    Serial.printf("Frames Received: %u\r\n", (unsigned)dataModel.stats.rx_frames);
    Serial.printf("Frames Sent:     %u\r\n", (unsigned)dataModel.stats.tx_frames);
    Serial.printf("Bad CRC Dropped: %u\r\n", (unsigned)dataModel.stats.bad_crc_count);
    Serial.printf("Broadcasts Seen: %u\r\n", (unsigned)dataModel.stats.broadcast_count);
    Serial.printf("Exceptions Sent: %u\r\n", (unsigned)dataModel.stats.exception_count);

    Serial.println("\r\n--- Active Faults ---");
    if (faults.delay_ms > 0)
        Serial.printf("  DELAY:   %u ms (%s)\r\n", (unsigned)faults.delay_ms, faults.delay_once ? "once" : "persistent");
    if (faults.gap_byte_idx >= 0)
        Serial.printf("  GAP:     after byte %d, pause %u ms (%s)\r\n",
                      faults.gap_byte_idx, (unsigned)faults.gap_ms, faults.gap_once ? "once" : "persistent");
    if (faults.bad_crc)
        Serial.printf("  BAD_CRC: active (%s)\r\n", faults.bad_crc_once ? "once" : "persistent");
    if (faults.silent)
        Serial.printf("  SILENT:  active (%s)\r\n", faults.silent_once ? "once" : "persistent");
    if (faults.force_exception > 0)
        Serial.printf("  FORCED_EXC: code %u (%s)\r\n",
                      (unsigned)faults.force_exception, faults.exc_once ? "once" : "persistent");
    if (faults.chatter_mode != CHATTER_OFF)
        Serial.printf("  CHATTER: %s every %u ms\r\n",
                      faults.chatter_mode == CHATTER_POLITE ? "POLITE" : "RUDE", (unsigned)faults.chatter_period_ms);
    if (gen_enabled)
        Serial.printf("  GENERATOR: active (period %u ms, cycle %u)\r\n", (unsigned)gen_period_ms, (unsigned)gen_cycle_counter);
    if (faults.get_active_mask() == 0 && !gen_enabled)
        Serial.println("  None (normal slave operation)");
    Serial.println();
}

static void executeCommand(char *cmd) {
    char *token = strtok(cmd, " ");
    if (!token) return;

    if (!strcasecmp(token, "help")) {
        printHelp();
    } else if (!strcasecmp(token, "status")) {
        printStatus();
    } else if (!strcasecmp(token, "reset")) {
        faults.reset();
        dataModel.reset();
        gen_enabled = false;
        Serial.println("OK: All faults cleared, generator stopped and statistics reset.");
    } else if (!strcasecmp(token, "addr")) {
        char *arg = strtok(NULL, " ");
        if (arg) {
            int a = atoi(arg);
            if (a >= 1 && a <= 247) {
                slaveAddress = (uint8_t)a;
                prefs.begin("rtuslave", false);
                prefs.putUChar("addr", slaveAddress);
                prefs.end();
                Serial.printf("OK: Slave address set to %u (saved to NVS).\r\n", (unsigned)slaveAddress);
            } else {
                Serial.println("ERROR: Address must be 1..247.");
            }
        } else {
            Serial.println("Usage: addr <1-247>");
        }
    } else if (!strcasecmp(token, "line")) {
        char *baudStr = strtok(NULL, " ");
        char *parStr = strtok(NULL, " ");
        char *stopStr = strtok(NULL, " ");
        if (baudStr && parStr && stopStr) {
            uint32_t b = (uint32_t)strtoul(baudStr, NULL, 10);
            char p = parStr[0];
            uint8_t s = (uint8_t)atoi(stopStr);
            configureLine(b, p, s, true);
        } else {
            Serial.println("Usage: line <baud> <N|E|O> <1|2>");
        }
    } else if (!strcasecmp(token, "delay")) {
        char *msStr = strtok(NULL, " ");
        char *onceStr = strtok(NULL, " ");
        if (msStr) {
            faults.delay_ms = (uint32_t)strtoul(msStr, NULL, 10);
            faults.delay_once = (onceStr && !strcasecmp(onceStr, "once"));
            Serial.printf("OK: Response delay set to %u ms (%s).\r\n",
                          (unsigned)faults.delay_ms, faults.delay_once ? "once" : "persistent");
        } else {
            faults.delay_ms = 0;
            Serial.println("OK: Response delay disabled.");
        }
    } else if (!strcasecmp(token, "gap")) {
        char *idxStr = strtok(NULL, " ");
        char *msStr = strtok(NULL, " ");
        char *onceStr = strtok(NULL, " ");
        if (idxStr && msStr) {
            faults.gap_byte_idx = atoi(idxStr);
            faults.gap_ms = (uint32_t)strtoul(msStr, NULL, 10);
            faults.gap_once = (onceStr && !strcasecmp(onceStr, "once"));
            Serial.printf("OK: Gap violation set after byte %d for %u ms (%s).\r\n",
                          faults.gap_byte_idx, (unsigned)faults.gap_ms, faults.gap_once ? "once" : "persistent");
        } else {
            faults.gap_byte_idx = -1;
            faults.gap_ms = 0;
            Serial.println("OK: Gap violation disabled.");
        }
    } else if (!strcasecmp(token, "badcrc")) {
        char *arg = strtok(NULL, " ");
        if (arg && !strcasecmp(arg, "off")) {
            faults.bad_crc = false;
            Serial.println("OK: Bad CRC disabled.");
        } else if (arg && !strcasecmp(arg, "once")) {
            faults.bad_crc = true;
            faults.bad_crc_once = true;
            Serial.println("OK: Bad CRC enabled for NEXT response only.");
        } else {
            faults.bad_crc = true;
            faults.bad_crc_once = false;
            Serial.println("OK: Bad CRC enabled (persistent).");
        }
    } else if (!strcasecmp(token, "silent")) {
        char *arg = strtok(NULL, " ");
        if (arg && !strcasecmp(arg, "off")) {
            faults.silent = false;
            Serial.println("OK: Silent mode disabled.");
        } else if (arg && !strcasecmp(arg, "once")) {
            faults.silent = true;
            faults.silent_once = true;
            Serial.println("OK: Silent mode enabled for NEXT request only.");
        } else {
            faults.silent = true;
            faults.silent_once = false;
            Serial.println("OK: Silent mode enabled (persistent).");
        }
    } else if (!strcasecmp(token, "exc")) {
        char *codeStr = strtok(NULL, " ");
        char *onceStr = strtok(NULL, " ");
        if (codeStr) {
            faults.force_exception = (uint8_t)atoi(codeStr);
            faults.exc_once = (onceStr && !strcasecmp(onceStr, "once"));
            Serial.printf("OK: Forced exception code %u (%s).\r\n",
                          (unsigned)faults.force_exception, faults.exc_once ? "once" : "persistent");
        } else {
            faults.force_exception = 0;
            Serial.println("OK: Forced exception disabled.");
        }
    } else if (!strcasecmp(token, "chatter")) {
        char *modeStr = strtok(NULL, " ");
        char *msStr = strtok(NULL, " ");
        if (modeStr && !strcasecmp(modeStr, "off")) {
            faults.chatter_mode = CHATTER_OFF;
            Serial.println("OK: Chatter disabled.");
        } else if (modeStr && msStr) {
            uint32_t p = (uint32_t)strtoul(msStr, NULL, 10);
            if (!strcasecmp(modeStr, "polite")) {
                faults.chatter_mode = CHATTER_POLITE;
                faults.chatter_period_ms = p;
                faults.last_chatter_ms = millis();
                Serial.printf("OK: Polite chatter enabled every %u ms.\r\n", (unsigned)p);
            } else if (!strcasecmp(modeStr, "rude")) {
                faults.chatter_mode = CHATTER_RUDE;
                faults.chatter_period_ms = p;
                faults.last_chatter_ms = millis();
                Serial.printf("OK: Rude chatter enabled every %u ms (provokes collisions).\r\n", (unsigned)p);
            } else {
                Serial.println("Usage: chatter polite <ms> | chatter rude <ms> | chatter off");
            }
        } else {
            Serial.println("Usage: chatter polite <ms> | chatter rude <ms> | chatter off");
        }
    } else if (!strcasecmp(token, "gen")) {
        char *subCmd = strtok(NULL, " ");
        if (subCmd && !strcasecmp(subCmd, "on")) {
            char *pStr = strtok(NULL, " ");
            uint32_t p = 1000;
            if (pStr) {
                p = (uint32_t)strtoul(pStr, NULL, 10);
                if (p < 50) p = 50;
            }
            gen_enabled = true;
            gen_period_ms = p;
            gen_cycle_counter = 1;
            gen_step = 0;
            gen_cycle_start_ms = millis();
            gen_next_tx_ms = gen_cycle_start_ms;
            Serial.printf("OK: Traffic generator enabled (period=%u ms, cycle 1 starts now).\r\n", (unsigned)p);
        } else if (subCmd && !strcasecmp(subCmd, "off")) {
            gen_enabled = false;
            Serial.println("OK: Traffic generator disabled.");
        } else {
            Serial.println("Usage: gen on <period_ms> | gen off");
        }
    } else {
        Serial.printf("Unknown command: '%s'. Type 'help' for command list.\r\n", token);
    }
}

