"""Modbus RTU PDU and ADU encoder/decoder.

Supports:
  - FC 01 (0x01): Read Coils
  - FC 02 (0x02): Read Discrete Inputs
  - FC 03 (0x03): Read Holding Registers
  - FC 04 (0x04): Read Input Registers
  - FC 05 (0x05): Write Single Coil
  - FC 06 (0x06): Write Single Register
  - FC 15 (0x0F): Write Multiple Coils
  - FC 16 (0x10): Write Multiple Registers
  - Modbus Exception Responses (FC | 0x80) with codes 0x01..0x0B
"""

from dataclasses import dataclass, field
from enum import IntEnum
import struct
from typing import Any, Sequence
from rtutap.crc import append_crc, check_crc, split_crc


class FunctionCode(IntEnum):
    READ_COILS = 0x01
    READ_DISCRETE_INPUTS = 0x02
    READ_HOLDING_REGISTERS = 0x03
    READ_INPUT_REGISTERS = 0x04
    WRITE_SINGLE_COIL = 0x05
    WRITE_SINGLE_REGISTER = 0x06
    WRITE_MULTIPLE_COILS = 0x0F
    WRITE_MULTIPLE_REGISTERS = 0x10


EXCEPTION_NAMES: dict[int, str] = {
    0x01: "Illegal Function",
    0x02: "Illegal Data Address",
    0x03: "Illegal Data Value",
    0x04: "Slave Device Failure",
    0x05: "Acknowledge",
    0x06: "Slave Device Busy",
    0x08: "Memory Parity Error",
    0x0A: "Gateway Path Unavailable",
    0x0B: "Gateway Target Device Failed to Respond",
}


@dataclass
class ModbusPDU:
    """Base class for decoded Modbus PDU."""

    fc: int
    is_exception: bool = False
    is_response: bool = False

    def summary(self) -> str:
        return f"FC {self.fc:02X}"


@dataclass
class ModbusException(ModbusPDU):
    """Modbus Exception Response PDU (FC | 0x80)."""

    exception_code: int = 0

    def __post_init__(self) -> None:
        self.is_exception = True
        self.is_response = True

    @property
    def original_fc(self) -> int:
        return self.fc & 0x7F

    @property
    def exception_name(self) -> str:
        return EXCEPTION_NAMES.get(self.exception_code, f"Unknown Exception ({self.exception_code})")

    def summary(self) -> str:
        return f"Exception {self.original_fc:02X} -> {self.exception_code:02X} ({self.exception_name})"


@dataclass
class ReadRegistersRequest(ModbusPDU):
    """FC 03 / FC 04 request."""

    addr: int = 0
    count: int = 0

    def summary(self) -> str:
        name = "ReadHoldingRegs" if self.fc == 3 else "ReadInputRegs"
        return f"{name}(addr={self.addr}, count={self.count})"


@dataclass
class ReadRegistersResponse(ModbusPDU):
    """FC 03 / FC 04 response."""

    byte_count: int = 0
    registers: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.is_response = True

    def summary(self) -> str:
        name = "ReadHoldingRegs" if self.fc == 3 else "ReadInputRegs"
        reg_hex = ", ".join(f"0x{r:04X}" for r in self.registers)
        return f"{name}Resp(count={len(self.registers)}, values=[{reg_hex}])"


@dataclass
class ReadBitsRequest(ModbusPDU):
    """FC 01 / FC 02 request."""

    addr: int = 0
    count: int = 0

    def summary(self) -> str:
        name = "ReadCoils" if self.fc == 1 else "ReadDiscreteInputs"
        return f"{name}(addr={self.addr}, count={self.count})"


@dataclass
class ReadBitsResponse(ModbusPDU):
    """FC 01 / FC 02 response."""

    byte_count: int = 0
    bits_data: bytes = b""

    def __post_init__(self) -> None:
        self.is_response = True

    def summary(self) -> str:
        name = "ReadCoils" if self.fc == 1 else "ReadDiscreteInputs"
        return f"{name}Resp({self.byte_count} bytes: {self.bits_data.hex().upper()})"


@dataclass
class WriteSingleCoilRequest(ModbusPDU):
    """FC 05 request."""

    addr: int = 0
    value: int = 0  # 0x0000 = OFF, 0xFF00 = ON

    def summary(self) -> str:
        state = "ON" if self.value == 0xFF00 else ("OFF" if self.value == 0x0000 else f"{self.value:#06x}")
        return f"WriteCoil(addr={self.addr}, {state})"


@dataclass
class WriteSingleCoilResponse(ModbusPDU):
    """FC 05 response (echo)."""

    addr: int = 0
    value: int = 0

    def __post_init__(self) -> None:
        self.is_response = True

    def summary(self) -> str:
        state = "ON" if self.value == 0xFF00 else ("OFF" if self.value == 0x0000 else f"{self.value:#06x}")
        return f"WriteCoilResp(addr={self.addr}, {state})"


@dataclass
class WriteSingleRegisterRequest(ModbusPDU):
    """FC 06 request."""

    addr: int = 0
    value: int = 0

    def summary(self) -> str:
        return f"WriteReg(addr={self.addr}, val=0x{self.value:04X})"


@dataclass
class WriteSingleRegisterResponse(ModbusPDU):
    """FC 06 response (echo)."""

    addr: int = 0
    value: int = 0

    def __post_init__(self) -> None:
        self.is_response = True

    def summary(self) -> str:
        return f"WriteRegResp(addr={self.addr}, val=0x{self.value:04X})"


@dataclass
class WriteMultipleCoilsRequest(ModbusPDU):
    """FC 15 (0x0F) request."""

    addr: int = 0
    count: int = 0
    byte_count: int = 0
    values: bytes = b""

    def summary(self) -> str:
        return f"WriteMultipleCoils(addr={self.addr}, count={self.count}, data={self.values.hex().upper()})"


@dataclass
class WriteMultipleCoilsResponse(ModbusPDU):
    """FC 15 (0x0F) response."""

    addr: int = 0
    count: int = 0

    def __post_init__(self) -> None:
        self.is_response = True

    def summary(self) -> str:
        return f"WriteMultipleCoilsResp(addr={self.addr}, count={self.count})"


@dataclass
class WriteMultipleRegistersRequest(ModbusPDU):
    """FC 16 (0x10) request."""

    addr: int = 0
    count: int = 0
    byte_count: int = 0
    registers: list[int] = field(default_factory=list)

    def summary(self) -> str:
        reg_hex = ", ".join(f"0x{r:04X}" for r in self.registers)
        return f"WriteMultipleRegs(addr={self.addr}, count={self.count}, values=[{reg_hex}])"


@dataclass
class WriteMultipleRegistersResponse(ModbusPDU):
    """FC 16 (0x10) response."""

    addr: int = 0
    count: int = 0

    def __post_init__(self) -> None:
        self.is_response = True

    def summary(self) -> str:
        return f"WriteMultipleRegsResp(addr={self.addr}, count={self.count})"


@dataclass
class RawPDU(ModbusPDU):
    """Unknown or raw Modbus PDU."""

    data: bytes = b""

    def summary(self) -> str:
        return f"Raw(FC {self.fc:02X}, len={len(self.data)}): {self.data.hex().upper()}"


# ---- PDU Decoding & Encoding ------------------------------------------------


def decode_pdu(pdu: bytes, is_response: bool = False) -> ModbusPDU:
    """Decode raw PDU bytes (function code + payload).

    Args:
        pdu: PDU bytes (starting with FC).
        is_response: True if this frame is known or inferred to be a response.
    """
    if not pdu:
        return RawPDU(fc=0, data=b"")

    fc = pdu[0]

    # Modbus Exception Response: FC has bit 7 set
    if fc & 0x80:
        if len(pdu) >= 2:
            return ModbusException(fc=fc, exception_code=pdu[1])
        return ModbusException(fc=fc, exception_code=0)

    payload = pdu[1:]

    # Response decoding
    if is_response:
        if fc in (FunctionCode.READ_COILS, FunctionCode.READ_DISCRETE_INPUTS):
            if len(payload) >= 1:
                bc = payload[0]
                bits = payload[1 : 1 + bc]
                return ReadBitsResponse(fc=fc, byte_count=bc, bits_data=bits)
        elif fc in (FunctionCode.READ_HOLDING_REGISTERS, FunctionCode.READ_INPUT_REGISTERS):
            if len(payload) >= 1:
                bc = payload[0]
                regs = [
                    struct.unpack(">H", payload[1 + i * 2 : 3 + i * 2])[0]
                    for i in range(bc // 2)
                    if 3 + i * 2 <= len(payload)
                ]
                return ReadRegistersResponse(fc=fc, byte_count=bc, registers=regs)
        elif fc == FunctionCode.WRITE_SINGLE_COIL:
            if len(payload) >= 4:
                addr, val = struct.unpack(">HH", payload[:4])
                return WriteSingleCoilResponse(fc=fc, addr=addr, value=val)
        elif fc == FunctionCode.WRITE_SINGLE_REGISTER:
            if len(payload) >= 4:
                addr, val = struct.unpack(">HH", payload[:4])
                return WriteSingleRegisterResponse(fc=fc, addr=addr, value=val)
        elif fc in (FunctionCode.WRITE_MULTIPLE_COILS, FunctionCode.WRITE_MULTIPLE_REGISTERS):
            if len(payload) >= 4:
                addr, count = struct.unpack(">HH", payload[:4])
                if fc == FunctionCode.WRITE_MULTIPLE_COILS:
                    return WriteMultipleCoilsResponse(fc=fc, addr=addr, count=count)
                return WriteMultipleRegistersResponse(fc=fc, addr=addr, count=count)

    # Request decoding
    else:
        if fc in (
            FunctionCode.READ_COILS,
            FunctionCode.READ_DISCRETE_INPUTS,
            FunctionCode.READ_HOLDING_REGISTERS,
            FunctionCode.READ_INPUT_REGISTERS,
        ):
            if len(payload) >= 4:
                addr, count = struct.unpack(">HH", payload[:4])
                if fc in (FunctionCode.READ_COILS, FunctionCode.READ_DISCRETE_INPUTS):
                    return ReadBitsRequest(fc=fc, addr=addr, count=count)
                return ReadRegistersRequest(fc=fc, addr=addr, count=count)
        elif fc == FunctionCode.WRITE_SINGLE_COIL:
            if len(payload) >= 4:
                addr, val = struct.unpack(">HH", payload[:4])
                return WriteSingleCoilRequest(fc=fc, addr=addr, value=val)
        elif fc == FunctionCode.WRITE_SINGLE_REGISTER:
            if len(payload) >= 4:
                addr, val = struct.unpack(">HH", payload[:4])
                return WriteSingleRegisterRequest(fc=fc, addr=addr, value=val)
        elif fc == FunctionCode.WRITE_MULTIPLE_COILS:
            if len(payload) >= 5:
                addr, count, bc = struct.unpack(">HHB", payload[:5])
                values = payload[5 : 5 + bc]
                return WriteMultipleCoilsRequest(fc=fc, addr=addr, count=count, byte_count=bc, values=values)
        elif fc == FunctionCode.WRITE_MULTIPLE_REGISTERS:
            if len(payload) >= 5:
                addr, count, bc = struct.unpack(">HHB", payload[:5])
                regs = [
                    struct.unpack(">H", payload[5 + i * 2 : 7 + i * 2])[0]
                    for i in range(bc // 2)
                    if 7 + i * 2 <= len(payload)
                ]
                return WriteMultipleRegistersRequest(fc=fc, addr=addr, count=count, byte_count=bc, registers=regs)

    return RawPDU(fc=fc, data=pdu)


def build_request(
    slave: int,
    fc: int,
    addr: int = 0,
    count: int = 1,
    value: int | None = None,
    registers: Sequence[int] | None = None,
    coils: Sequence[bool] | None = None,
) -> bytes:
    """Build a complete Modbus RTU request frame with CRC.

    Args:
        slave: Slave address (1..247).
        fc: Function code (1, 2, 3, 4, 5, 6, 15, 16).
        addr: Starting address (0-based).
        count: Quantity of coils/registers.
        value: Single value for FC 05 / 06.
        registers: Register values for FC 16.
        coils: Coil boolean values for FC 15.

    Returns:
        Full frame bytes including 2-byte CRC.
    """
    adu = bytearray([slave & 0xFF, fc & 0xFF])

    if fc in (
        FunctionCode.READ_COILS,
        FunctionCode.READ_DISCRETE_INPUTS,
        FunctionCode.READ_HOLDING_REGISTERS,
        FunctionCode.READ_INPUT_REGISTERS,
    ):
        adu.extend(struct.pack(">HH", addr, count))
    elif fc == FunctionCode.WRITE_SINGLE_COIL:
        val = 0xFF00 if value else 0x0000
        adu.extend(struct.pack(">HH", addr, val))
    elif fc == FunctionCode.WRITE_SINGLE_REGISTER:
        val = (value or 0) & 0xFFFF
        adu.extend(struct.pack(">HH", addr, val))
    elif fc == FunctionCode.WRITE_MULTIPLE_COILS:
        coil_list = list(coils or [])
        byte_count = (len(coil_list) + 7) // 8
        coil_bytes = bytearray(byte_count)
        for i, b in enumerate(coil_list):
            if b:
                coil_bytes[i // 8] |= 1 << (i % 8)
        adu.extend(struct.pack(">HHB", addr, len(coil_list), byte_count))
        adu.extend(coil_bytes)
    elif fc == FunctionCode.WRITE_MULTIPLE_REGISTERS:
        reg_list = list(registers or [])
        byte_count = len(reg_list) * 2
        adu.extend(struct.pack(">HHB", addr, len(reg_list), byte_count))
        for r in reg_list:
            adu.extend(struct.pack(">H", r & 0xFFFF))
    else:
        raise ValueError(f"Unsupported Function Code: {fc}")

    return append_crc(adu)

