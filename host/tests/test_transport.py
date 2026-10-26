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


class MockSerialChunked:
    """Mock serial port that delivers a line across multiple chunked reads with timeouts."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = list(chunks)
        self.is_open = True

    def readline(self) -> bytes:
        if self.chunks:
            return self.chunks.pop(0)
        return b""

    def close(self) -> None:
        self.is_open = False


def test_serial_transport_readline_chunked():
    # Verify that SerialTransport.readline() never returns a partial line across timeouts
    transport = SerialTransport(port="mock://", baudrate=115200)
    mock_ser = MockSerialChunked(
        [
            b"[12.345678] ",                     # Chunk 1: no newline -> timeout returns partial
            b"",                                  # Chunk 2: empty timeout
            b"len=8 CRC=OK ",                     # Chunk 3: more text, still no newline
            b"01 03 00 00 00 01 84 0A\r\n",       # Chunk 4: completed with newline
        ]
    )
    transport._ser = mock_ser

    # Calls 1, 2, 3 must return empty string (never returning partial text)
    assert transport.readline() == ""
    assert transport.readline() == ""
    assert transport.readline() == ""

    # Call 4 completes the line and returns the full accumulated string
    line = transport.readline()
    assert line == "[12.345678] len=8 CRC=OK 01 03 00 00 00 01 84 0A\r\n"

    # Call 5 has no data
    assert transport.readline() == ""


def test_serial_transport_readline_multiline():
    transport = SerialTransport(port="mock://", baudrate=115200)
    mock_ser = MockSerialChunked([b"line 1\nline 2\npartial"])
    transport._ser = mock_ser

    assert transport.readline() == "line 1\n"
    assert transport.readline() == "line 2\n"
    assert transport.readline() == ""  # "partial" buffered, no newline yet

    transport.clear_buffer()
    assert transport.readline() == ""


