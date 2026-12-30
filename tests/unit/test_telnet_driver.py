"""Tests for the telnet serial-console driver using an in-process fake server."""

import asyncio
import contextlib

import pytest

from device_studio.core.driver import DriverError
from device_studio.core.models import Device, Resource
from device_studio.core.telnet_driver import TelnetConsoleDriver, TelnetFilter

IAC = b"\xff"


def _device(host: str = "127.0.0.1", port: int = 0, **extra: object) -> Device:
    return Device(
        id="console-1",
        name="console",
        device_type="telnet-console",
        profile="console",
        resources=[
            Resource(id="serial", type="serial", config={"host": host, "port": port, **extra})
        ],
    )


def test_filter_strips_negotiation_across_chunks() -> None:
    telnet = TelnetFilter()
    assert telnet.feed(b"\xff\xfb\x01") == b""  # incomplete: kept
    assert telnet.feed(b"\xff\xfd\x03") == b""  # DO SUPPRESS-GOAHEAD
    assert telnet.feed(b"hello") == b"hello"


def test_filter_unescapes_double_iac_and_skips_subnegotiation() -> None:
    telnet = TelnetFilter()
    assert telnet.feed(b"a\xff\xffb") == b"a" + IAC + b"b"
    payload = b"\xff\xfa\x18\x00TERMINAL-TYPE\xff\xf0"
    assert telnet.feed(payload + b"shown") == b"shown"


class _FakeTelnetServer:
    def __init__(self, send: bytes) -> None:
        self.send = send
        self.received = b""
        self.server: asyncio.Server | None = None
        self.port = 0

    async def _handler(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(self.send)
        await writer.drain()
        with contextlib.suppress(TimeoutError):
            self.received = await asyncio.wait_for(reader.read(16), timeout=0.5)
        writer.close()
        await writer.wait_closed()

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()


@pytest.mark.asyncio
async def test_driver_streams_filtered_console_output() -> None:
    server = _FakeTelnetServer(IAC + b"\xfb\x01hello console\r\n")
    port = await server.start()
    driver = TelnetConsoleDriver(_device(port=port))
    await driver.connect()
    try:
        chunks = []
        async for chunk in driver.stream_serial():
            chunks.append(chunk)
        assert b"".join(chunks) == b"hello console\r\n"
    finally:
        await driver.disconnect()
        await server.stop()


@pytest.mark.asyncio
async def test_probe_newline_sends_only_enter() -> None:
    server = _FakeTelnetServer(IAC + b"\xfb\x01# ")
    port = await server.start()
    driver = TelnetConsoleDriver(_device(port=port, probe_newline=True))
    await driver.connect()
    await asyncio.sleep(0.2)
    await driver.disconnect()
    await server.stop()
    assert server.received == b"\r\n"


@pytest.mark.asyncio
async def test_driver_requires_serial_resource() -> None:
    driver = TelnetConsoleDriver(
        Device(id="x", name="x", device_type="telnet-console", profile="p", resources=[])
    )
    with pytest.raises(DriverError, match="no serial resource"):
        await driver.connect()


@pytest.mark.asyncio
async def test_driver_rejects_structured_exec() -> None:
    driver = TelnetConsoleDriver(_device())
    with pytest.raises(DriverError, match="does not support structured exec"):
        await driver.exec_command("uname -a")


@pytest.mark.asyncio
async def test_connect_failure_is_reported() -> None:
    driver = TelnetConsoleDriver(_device(port=1, connect_timeout=0.5))
    with pytest.raises((OSError, TimeoutError)):
        await driver.connect()
