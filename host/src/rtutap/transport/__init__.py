"""Transport layer abstraction for RTUtap.

Transports decouple physical communication (serial, USB CDC, file replay)
from protocol parsing and frame assembly.
"""

from abc import ABC, abstractmethod
from typing import Iterator


class Transport(ABC):
    """Abstract base transport interface."""

    @abstractmethod
    def open(self) -> None:
        """Open the transport connection."""

    @abstractmethod
    def close(self) -> None:
        """Close the transport connection."""

    @abstractmethod
    def read(self, size: int = 1) -> bytes:
        """Read up to size bytes."""

    @abstractmethod
    def readline(self) -> str:
        """Read a line of text."""

    @abstractmethod
    def write(self, data: bytes) -> int:
        """Write bytes to transport."""

    def __enter__(self) -> "Transport":
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

