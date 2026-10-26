import struct
import pytest
from rtutap.crc import check_crc
from rtutap.modbus import (
    FunctionCode,
    ModbusException,
    ReadBitsRequest,
    ReadBitsResponse,
    ReadRegistersRequest,
    ReadRegistersResponse,
    WriteMultipleCoilsRequest,
    WriteMultipleCoilsResponse,
    WriteMultipleRegistersRequest,
    WriteMultipleRegistersResponse,
    WriteSingleCoilRequest,
    WriteSingleCoilResponse,
    WriteSingleRegisterRequest,
    WriteSingleRegisterResponse,
    build_request,
    decode_pdu,
)


def test_build_and_decode_fc03_holding_registers():
    # Build request: slave=1, fc=3, addr=0, count=2
    req_frame = build_request(slave=1, fc=3, addr=0, count=2)
    assert check_crc(req_frame) is True
    assert req_frame == bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x02, 0xC4, 0x0B])

    pdu = decode_pdu(req_frame[1:-2], is_response=False)
    assert isinstance(pdu, ReadRegistersRequest)
    assert pdu.fc == 3
    assert pdu.addr == 0
    assert pdu.count == 2
    assert "ReadHoldingRegs(addr=0, count=2)" in pdu.summary()

    # Response: slave=1, fc=3, bc=4, reg0=0x1234, reg1=0x5678
    rsp_pdu_bytes = bytes([0x03, 0x04, 0x12, 0x34, 0x56, 0x78])
    rsp_pdu = decode_pdu(rsp_pdu_bytes, is_response=True)
    assert isinstance(rsp_pdu, ReadRegistersResponse)
    assert rsp_pdu.fc == 3
    assert rsp_pdu.byte_count == 4
    assert rsp_pdu.registers == [0x1234, 0x5678]
    assert "values=[0x1234, 0x5678]" in rsp_pdu.summary()


def test_build_and_decode_fc01_coils():
    req_frame = build_request(slave=2, fc=1, addr=10, count=16)
    assert check_crc(req_frame) is True
    pdu = decode_pdu(req_frame[1:-2], is_response=False)
    assert isinstance(pdu, ReadBitsRequest)
    assert pdu.fc == 1
    assert pdu.addr == 10
    assert pdu.count == 16

    # Response: 2 bytes
    rsp_pdu_bytes = bytes([0x01, 0x02, 0xAA, 0x55])
    rsp_pdu = decode_pdu(rsp_pdu_bytes, is_response=True)
    assert isinstance(rsp_pdu, ReadBitsResponse)
    assert rsp_pdu.byte_count == 2
    assert rsp_pdu.bits_data == b"\xAA\x55"


def test_build_and_decode_fc05_single_coil():
    req_frame = build_request(slave=1, fc=5, addr=100, value=True)
    assert check_crc(req_frame) is True
    assert req_frame == bytes([0x01, 0x05, 0x00, 0x64, 0xFF, 0x00, 0xCD, 0xE5])
    pdu = decode_pdu(req_frame[1:-2], is_response=False)
    assert isinstance(pdu, WriteSingleCoilRequest)
    assert pdu.addr == 100
    assert pdu.value == 0xFF00
    assert "ON" in pdu.summary()

    # Response echo
    rsp_pdu = decode_pdu(req_frame[1:-2], is_response=True)
    assert isinstance(rsp_pdu, WriteSingleCoilResponse)
    assert rsp_pdu.addr == 100
    assert rsp_pdu.value == 0xFF00


def test_build_and_decode_fc06_single_register():
    req_frame = build_request(slave=1, fc=6, addr=5, value=0xABCD)
    assert check_crc(req_frame) is True
    pdu = decode_pdu(req_frame[1:-2], is_response=False)
    assert isinstance(pdu, WriteSingleRegisterRequest)
    assert pdu.addr == 5
    assert pdu.value == 0xABCD

    rsp_pdu = decode_pdu(req_frame[1:-2], is_response=True)
    assert isinstance(rsp_pdu, WriteSingleRegisterResponse)
    assert rsp_pdu.addr == 5
    assert rsp_pdu.value == 0xABCD


def test_build_and_decode_fc15_multiple_coils():
    req_frame = build_request(slave=1, fc=15, addr=0, coils=[True, False, True, True])
    assert check_crc(req_frame) is True
    pdu = decode_pdu(req_frame[1:-2], is_response=False)
    assert isinstance(pdu, WriteMultipleCoilsRequest)
    assert pdu.addr == 0
    assert pdu.count == 4
    assert pdu.byte_count == 1
    assert pdu.values == b"\x0D"  # 1 + 4 + 8 = 13 (0x0D)

    # Response: addr, count
    rsp_pdu_bytes = bytes([0x0F, 0x00, 0x00, 0x00, 0x04])
    rsp_pdu = decode_pdu(rsp_pdu_bytes, is_response=True)
    assert isinstance(rsp_pdu, WriteMultipleCoilsResponse)
    assert pdu.addr == 0
    assert pdu.count == 4


def test_build_and_decode_fc16_multiple_registers():
    req_frame = build_request(slave=1, fc=16, addr=10, registers=[0x1111, 0x2222])
    assert check_crc(req_frame) is True
    pdu = decode_pdu(req_frame[1:-2], is_response=False)
    assert isinstance(pdu, WriteMultipleRegistersRequest)
    assert pdu.addr == 10
    assert pdu.count == 2
    assert pdu.byte_count == 4
    assert pdu.registers == [0x1111, 0x2222]

    # Response
    rsp_pdu_bytes = bytes([0x10, 0x00, 0x0A, 0x00, 0x02])
    rsp_pdu = decode_pdu(rsp_pdu_bytes, is_response=True)
    assert isinstance(rsp_pdu, WriteMultipleRegistersResponse)
    assert rsp_pdu.addr == 10
    assert rsp_pdu.count == 2


def test_modbus_exception_responses():
    # FC 03 Exception 02 (Illegal Data Address)
    pdu_bytes = bytes([0x83, 0x02])
    pdu = decode_pdu(pdu_bytes, is_response=True)
    assert isinstance(pdu, ModbusException)
    assert pdu.is_exception is True
    assert pdu.fc == 0x83
    assert pdu.original_fc == 0x03
    assert pdu.exception_code == 0x02
    assert pdu.exception_name == "Illegal Data Address"
    assert "Exception 03 -> 02 (Illegal Data Address)" in pdu.summary()
