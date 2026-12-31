"""Local serial ports via pySerial. No protocol probes or implicit writes."""

import asyncio
import os
from collections.abc import AsyncGenerator, Callable
from typing import Literal, TypeVar

import serial
from pydantic import BaseModel, ConfigDict, Field, field_validator
from serial.tools import list_ports

from .driver import CapabilityNotSupported, Driver, DriverError, ExecResult
from .models import Device

_T = TypeVar("_T")


class SerialConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    port: str = Field(min_length=1)
    baudrate: int = Field(default=115200, gt=0)
    parity: Literal["N", "E", "O", "M", "S"] = "N"
    bytesize: Literal[5, 6, 7, 8] = 8
    stopbits: float = 1.0

    @field_validator("stopbits")
    @classmethod
    def check_stopbits(cls, value: float) -> float:
        if value not in (1, 1.5, 2):
            raise ValueError("stopbits must be 1, 1.5 or 2")
        return value


def local_ports() -> list[str]:
    """Enumerate without opening ports or reading from them."""
    return sorted(port.device for port in list_ports.comports())


async def _blocking(operation: Callable[[], _T]) -> _T:
    # Cancelling to_thread alone leaves a worker using the handle. Drain that
    # worker before releasing the I/O lock, including when open() is cancelled.
    task = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


class SerialDriver(Driver):
    def __init__(self, device: Device) -> None:
        super().__init__(device)
        resource = device.resource("serial")
        if resource is None:
            raise DriverError("serial resource required")
        self.config = SerialConfig.model_validate(resource.config)
        self._port: serial.Serial | None = None
        self._io = asyncio.Lock()

    async def connect(self) -> None:
        async with self._io:
            if self._port is not None:
                raise DriverError("serial port already connected")
            config = self.config
            port = serial.Serial(
                port=None,
                baudrate=config.baudrate,
                parity=config.parity,
                bytesize=config.bytesize,
                stopbits=config.stopbits,
                timeout=0.05,
                write_timeout=1.0,
                exclusive=True if os.name == "posix" else None,
            )
            port.port = config.port
            try:
                await _blocking(port.open)
            except asyncio.CancelledError:
                await _blocking(port.close)
                raise
            except (OSError, ValueError) as exc:
                await _blocking(port.close)
                raise DriverError(f"cannot open serial port {config.port}: {exc}") from exc
            self._port = port

    async def disconnect(self) -> None:
        async with self._io:
            port, self._port = self._port, None
            if port is not None:
                await _blocking(port.close)

    async def health_check(self) -> bool:
        return self._port is not None and self._port.is_open

    async def exec_command(self, command: str) -> ExecResult:
        raise CapabilityNotSupported("a serial port has no structured shell")

    async def _transfer(self, operation: Callable[[serial.Serial], _T]) -> _T:
        async with self._io:
            port = self._port
            if port is None or not port.is_open:
                raise DriverError("serial port is not connected")
            try:
                return await _blocking(lambda: operation(port))
            except OSError as exc:
                self._port = None
                await _blocking(port.close)
                raise DriverError(f"serial I/O failed: {exc}") from exc

    async def stream_serial(self) -> AsyncGenerator[bytes, None]:
        if "serial.read" not in self.device.capabilities:
            raise CapabilityNotSupported("serial.read is not enabled")
        while True:
            data = await self._transfer(lambda port: port.read_until(size=4096))
            if data:
                yield data

    async def write_serial(self, data: bytes) -> None:
        """Caller must have authorization. Observation never invokes this method."""
        if "serial.write" not in self.device.capabilities:
            raise CapabilityNotSupported("serial.write is not enabled")
        written = await self._transfer(lambda port: port.write(data))
        if written != len(data):
            raise DriverError(f"incomplete serial write ({written}/{len(data)} bytes)")
