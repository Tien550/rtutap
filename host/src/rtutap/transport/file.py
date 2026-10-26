"""File transport for offline replay."""

from pathlib import Path
from typing import IO
from rtutap.transport import Transport


class FileTransport(Transport):
    """Replays lines or binary data from a file."""

    def __init__(self, path: str | Path, mode: str = "r") -> None:
        self.path = Path(path)
        self.mode = mode
        self._file: IO | None = None

    def open(self) -> None:
        if self._file is None:
            if "b" in self.mode:
                self._file = open(self.path, "rb")
            else:
                self._file = open(self.path, "r", encoding="utf-8-sig", errors="replace")

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def read(self, size: int = 1) -> bytes:
        if self._file is None:
            raise RuntimeError("File is not open")
        data = self._file.read(size)
        if isinstance(data, str):
            return data.encode("utf-8")
        return data

    def readline(self) -> str:
        if self._file is None:
            raise RuntimeError("File is not open")
        line = self._file.readline()
        if isinstance(line, bytes):
            return line.decode("utf-8", errors="replace")
        return line

    def write(self, data: bytes) -> int:
        raise NotImplementedError("FileTransport is read-only for replay")

