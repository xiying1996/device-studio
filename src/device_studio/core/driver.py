"""Driver abstraction and the local mock driver used for the Phase 0 slice."""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from pydantic import BaseModel

from .models import Device


class DriverError(Exception):
    """Base class for driver failures."""


class CapabilityNotSupported(DriverError):
    """Raised when a device does not expose the requested capability."""


class ExecResult(BaseModel):
    command: str
    stdout: str
    stderr: str
    exit_code: int


class Driver(ABC):
    """A connected control channel to one device."""

    def __init__(self, device: Device) -> None:
        self.device = device

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def health_check(self) -> bool: ...

    @abstractmethod
    async def exec_command(self, command: str) -> ExecResult: ...

    def check_command(self, command: str) -> None:
        """Reject unsupported commands before opening a connection."""
        if "shell.execute" not in self.device.capabilities:
            raise CapabilityNotSupported("shell.execute is not enabled")

    def stream_ssh(self) -> AsyncGenerator[bytes, None]:
        raise CapabilityNotSupported(f"{self.device.id} has no ssh log stream")

    def stream_serial(self) -> AsyncGenerator[bytes, None]:
        raise CapabilityNotSupported(f"{self.device.id} has no serial stream")

    def stream_metrics(self) -> AsyncIterator[dict[str, Any]]:
        raise CapabilityNotSupported(f"{self.device.id} has no metrics stream")
