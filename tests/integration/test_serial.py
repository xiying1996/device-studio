"""Local simulated serial devices only. Never open a physical port."""

import asyncio
import os
from pathlib import Path

import pytest
import serial

from device_studio.core.driver import CapabilityNotSupported, DriverError
from device_studio.core.models import Device, Resource, SourceStatus
from device_studio.core.registry import DeviceRegistry, DriverRegistry
from device_studio.core.serial_driver import SerialDriver
from device_studio.observation.evidence import load_events
from device_studio.observation.manager import ObservationManager


def console(port: str, name: str = "test-serial") -> Device:
    return Device(
        id=name,
        name=name,
        profile="local",
        device_type="serial-console",
        capabilities=["serial.read"],
        resources=[Resource(id="local", type="serial", config={"port": port})],
    )


async def test_port_lock_and_binary_io(terminal: tuple[int, str]) -> None:
    master, path = terminal
    driver = SerialDriver(console(path))
    other = SerialDriver(console(path, "alias"))
    await driver.connect()
    try:
        assert await driver.health_check()
        with pytest.raises(DriverError, match="cannot open"):
            await other.connect()
        with pytest.raises(CapabilityNotSupported):
            await driver.write_serial(b"disabled")
        driver.device.capabilities.append("serial.write")
        await driver.write_serial(b"\x00\xff")
        os.set_blocking(master, False)
        assert os.read(master, 2) == b"\x00\xff"
    finally:
        await driver.disconnect()
    assert not await driver.health_check()
    await other.connect()
    await other.disconnect()


async def test_real_pyserial_pipeline_on_virtual_port(
    terminal: tuple[int, str], artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    master, path = terminal
    device = console(path)
    driver = DriverRegistry.default().create(device)
    assert isinstance(driver, SerialDriver)
    manager = ObservationManager(DeviceRegistry([device]), artifacts)
    monkeypatch.setattr(manager.drivers, "create", lambda _: driver)
    task = asyncio.create_task(manager.observe(device.id, 0.35, ["serial"]))
    async with asyncio.timeout(2):
        while not await driver.health_check():
            if task.done():
                await task
            await asyncio.sleep(0.005)
    data = b"\xff\x00 boot\r\nKernel panic - test only\r\n"
    os.write(master, data)
    report = await task
    assert report.status == "completed"
    assert report.findings[0].event_type == "kernel_panic"
    assert report.coverage[0].events == 2
    assert not await driver.health_check()
    raw = artifacts / report.observation_id / "serial" / "raw.bin"
    assert raw.read_bytes() == data
    events = load_events(artifacts, report.observation_id)
    assert "\ufffd" in events[0].payload["text"]
    assert events[0].payload["decoded_with_replacement"] is True
    assert events[1].payload["decoded_with_replacement"] is False


async def test_silent_port_is_insufficient(terminal: tuple[int, str], artifacts: Path) -> None:
    device = console(terminal[1])
    manager = ObservationManager(DeviceRegistry([device]), artifacts)
    report = await manager.observe(device.id, 0.12, ["serial"])
    assert report.status == "failed"
    assert report.sources["serial"] == SourceStatus.UNAVAILABLE
    assert "no events" in report.summary


async def test_cancel_pending_read_then_reopen(terminal: tuple[int, str]) -> None:
    driver = SerialDriver(console(terminal[1]))
    await driver.connect()
    task = asyncio.create_task(anext(driver.stream_serial()))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    await driver.disconnect()
    await driver.connect()
    await driver.disconnect()


async def test_serial_disconnect_is_recorded(
    monkeypatch: pytest.MonkeyPatch, artifacts: Path
) -> None:
    class BrokenPort:
        def __init__(self, **kwargs: object) -> None:
            self.is_open = False

        def open(self) -> None:
            self.is_open = True

        def read_until(self, size: int) -> bytes:
            raise serial.SerialException("simulated unplug")

        def close(self) -> None:
            self.is_open = False

    monkeypatch.setattr(serial, "Serial", BrokenPort)
    device = console("FAKE")
    manager = ObservationManager(DeviceRegistry([device]), artifacts)
    report = await manager.observe(device.id, 1.0, ["serial"])
    assert report.status == "failed"
    assert "simulated unplug" in report.summary


@pytest.mark.parametrize(
    "config",
    [{"baudrate": -1}, {"port": " "}, {"parity": "X"}, {"stopbits": 3}, {"host": "invalid"}],
)
def test_invalid_port_configs_are_rejected(config: dict[str, object]) -> None:
    device = console("FAKE")
    device.resources[0].config.update(config)
    assert DeviceRegistry().validate(device)
