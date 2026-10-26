from pathlib import Path
import pytest
from rtutap.transport.file import FileTransport
from rtutap.transport.serial import SerialTransport


def test_serial_transport_loop_url():
    # pyserial's loop:// URL acts as a loopback mock: whatever is written can be read back
    transport = SerialTransport(port="loop://", baudrate=9600, timeout=0.2)
    with transport:
        assert transport.is_open is True
        transport.write(b"Hello RTUtap!\n")
        data = transport.read(14)
        assert data == b"Hello RTUtap!\n"

    assert transport.is_open is False


def test_file_transport_text(tmp_path: Path):
    test_file = tmp_path / "test.txt"
    test_file.write_text("line 1\nline 2\n", encoding="utf-8")

    transport = FileTransport(test_file)
    with transport:
        assert transport.readline() == "line 1\n"
        assert transport.readline() == "line 2\n"
        assert transport.readline() == ""


def test_file_transport_binary(tmp_path: Path):
    test_file = tmp_path / "test.bin"
    test_file.write_bytes(b"\x01\x02\x03\x04")

    transport = FileTransport(test_file, mode="rb")
    with transport:
        data = transport.read(4)
        assert data == b"\x01\x02\x03\x04"

