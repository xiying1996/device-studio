"""Real serial-console driver over a TCP "serial server" speaking telnet.

Laboratory consoles are commonly exposed through a serial server: you open a
TCP connection and receive a telnet stream whose IAC negotiation bytes must be
stripped before the console text is usable. This driver keeps the transport
byte-faithful (raw bytes are still recorded by the collector) while filtering
only the telnet protocol layer.
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator

from pydantic import BaseModel, ConfigDict, Field

from .driver import Driver, DriverError, ExecResult
from .models import Device

IAC = 0xFF
DONT, DO, WONT, WILL, SB, SE = 0xFE, 0xFD, 0xFC, 0xFB, 0xFA, 0xF0


class TelnetConfig(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )

    host: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    connect_timeout: float = Field(default=5.0, gt=0)
    probe_newline: bool = False


class TelnetFilter:
    """Stateful telnet IAC filter; incomplete sequences are kept for the next chunk."""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> bytes:
        self._buf += data
        out = bytearray()
        i = 0
        n = len(self._buf)
        while i < n:
            byte = self._buf[i]
            if byte != IAC:
                out.append(byte)
                i += 1
                continue
            if i + 1 >= n:
                break
            command = self._buf[i + 1]
            if command == IAC:
                out.append(IAC)
                i += 2
            elif command in (DO, DONT, WILL, WONT):
                if i + 2 >= n:
                    break
                i += 3
            elif command == SB:
                end = self._buf.find(bytes([IAC, SE]), i + 2)
                if end < 0:
                    break
                i = end + 2
            else:
                i += 2
        self._buf = self._buf[i:]
        return bytes(out)


class TelnetConsoleDriver(Driver):
    """Streams a serial console exposed by a telnet-capable serial server.

    Resource config:
      host / port  - serial server endpoint (required)
      connect_timeout - seconds, default 5
      probe_newline   - send one "\\r\\n" after connect to wake a shell prompt
                        (default false; set only for consoles known to be idle)
    """

    READ_CHUNK = 4096

    def __init__(self, device: Device) -> None:
        super().__init__(device)
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._filter = TelnetFilter()
        self._resource = device.resource("serial")
        self._closed = False

    def _config(self) -> dict[str, object]:
        resource = self._resource
        if resource is None:
            raise DriverError(f"device {self.device.id} has no serial resource")
        return resource.config

    async def _aenter(self) -> None:
        config = self._config()
        host = config.get("host")
        port = config.get("port")
        if not isinstance(host, str) or not isinstance(port, int):
            raise DriverError(
                f"serial resource for {self.device.id} must define string host and int port"
            )
        raw_timeout = config.get("connect_timeout", 5)
        if not isinstance(raw_timeout, (int, float)):
            raise DriverError("connect_timeout must be a number")
        timeout = float(raw_timeout)
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
        self._filter = TelnetFilter()
        self._closed = False

    async def connect(self) -> None:
        await self._aenter()
        config = self._config()
        if config.get("probe_newline") is True and self._writer is not None:
            # Only presses Enter on an already-running console; sends no command.
            self._writer.write(b"\r\n")
            await self._writer.drain()

    async def disconnect(self) -> None:
        self._closed = True
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is not None:
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()

    async def health_check(self) -> bool:
        return (
            self._writer is not None
            and not self._writer.is_closing()
            and self._reader is not None
            and not self._reader.at_eof()
            and not self._closed
        )

    async def exec_command(self, command: str) -> ExecResult:
        raise DriverError("telnet console driver does not support structured exec")

    async def stream_serial(self) -> AsyncGenerator[bytes, None]:
        reader = self._reader
        if reader is None:
            raise DriverError("telnet console is not connected")
        while True:
            try:
                data = await reader.read(self.READ_CHUNK)
            except asyncio.CancelledError:
                raise
            except (ConnectionError, OSError) as exc:
                raise DriverError(f"console connection lost: {exc}") from exc
            if not data:
                return  # peer closed the console
            filtered = self._filter.feed(data)
            if filtered:
                yield filtered

    def describe(self) -> dict[str, object]:
        return {
            "driver": "telnet-serial-console",
            "device_id": self.device.id,
            "resource": self._resource.id if self._resource else None,
        }
