"""Real driver combination against loopback servers and local pseudo-terminals."""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from typer.testing import CliRunner

from device_studio.cli import app
from device_studio.core.locks import DeviceLocks
from device_studio.core.models import Device, Resource, SourceStatus
from device_studio.core.registry import ConfigError, DeviceRegistry, DriverRegistry
from device_studio.observation.evidence import list_reports, load_events
from device_studio.observation.manager import ObservationManager
from tests.conftest import write_config
from tests.integration.conftest import SSH_RAW

SERIAL_DATA = "启动\r\nKernel panic - serial\r\n".encode()


@dataclass
class Console:
    port: int = 0
    connections: int = 0
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    received: bytes = b""

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            for chunk in (SERIAL_DATA[:2], SERIAL_DATA[2:13], SERIAL_DATA[13:]):
                writer.write(chunk)
                await writer.drain()
                await asyncio.sleep(0.01)
            self.received += await reader.read()
        except ConnectionError:
            pass
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()
            self.ended.set()


@pytest.fixture
async def console_server() -> AsyncIterator[Console]:
    server = Console()
    async with await asyncio.start_server(server.serve, "127.0.0.1", 0) as listener:
        server.port = listener.sockets[0].getsockname()[1]
        yield server


@pytest.fixture
def combined(endpoint: Device, console_server: Console) -> Device:
    endpoint.device_type = "composite"
    endpoint.resources[0].driver = "ssh"
    endpoint.capabilities.append("serial.read")
    endpoint.resources.append(
        Resource(
            id="console",
            type="serial",
            driver="telnet-console",
            config={"host": "127.0.0.1", "port": console_server.port},
        )
    )
    return endpoint


async def test_parallel_observation_merges_evidence(
    combined: Device, console_server: Console, tmp_path: Path, artifacts: Path
) -> None:
    file = write_config(tmp_path / "combined.yaml", [combined.model_dump(mode="json")])
    manager = ObservationManager(DeviceRegistry.from_file(file), artifacts)
    report = await manager.observe(combined.id, 0.3)
    await asyncio.wait_for(console_server.ended.wait(), 1)
    assert console_server.received == b""
    assert report.status == "completed"
    assert report.overlap_seconds is not None and report.overlap_seconds > 0
    assert [it.resource_id for it in report.coverage] == ["main", "console"]
    assert [it.events for it in report.coverage] == [3, 2]
    assert all(it.duration_seconds and it.duration_seconds >= 0.28 for it in report.coverage)
    run = artifacts / report.observation_id
    assert (run / "serial/raw.bin").read_bytes() == SERIAL_DATA
    assert (run / "ssh/system.log").read_bytes() == SSH_RAW
    assert (run / "serial/serial.log").read_text() == "启动\nKernel panic - serial\n"
    events = load_events(artifacts, report.observation_id)
    assert [e.sequence for e in events] == list(range(5))
    assert [e.monotonic_seconds for e in events] == sorted(e.monotonic_seconds for e in events)
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert set(finding.evidence_refs) == {"serial/raw.bin", "serial/serial.log", "ssh/system.log"}
    matches = [event for event in events if event.event_id in finding.event_ids]
    assert {event.source for event in matches} == {"ssh", "serial"}
    for event in matches:
        offset = event.payload["byte_offset"]
        raw = (run / event.payload["raw_path"]).read_bytes()
        assert raw[offset : offset + event.payload["byte_length"]].startswith(b"Kernel panic")
    assert json.loads((run / "manifest.json").read_text())["errors"] == []


@pytest.mark.parametrize("failure", ["authentication", "disconnect", "console"])
async def test_one_channel_failing_preserves_other(
    combined: Device, artifacts: Path, failure: str
) -> None:
    if failure == "authentication":
        combined.resources[0].config["username"] = "denied"
    elif failure == "disconnect":
        combined.resources[0].config["log_command"] = "drop"
    else:
        async with await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0) as listener:
            combined.resources[1].config["port"] = listener.sockets[0].getsockname()[1]
    manager = ObservationManager(DeviceRegistry([combined]), artifacts)
    report = await manager.observe(combined.id, 0.25)
    assert report.status == "partial"
    failed, good = ("serial", "ssh") if failure == "console" else ("ssh", "serial")
    assert report.sources[good] == SourceStatus.AVAILABLE
    assert report.sources[failed] == (
        SourceStatus.PARTIAL if failure == "disconnect" else SourceStatus.UNAVAILABLE
    )
    assert "must not be treated as a pass" in report.summary
    assert report.findings[0].event_type == "kernel_panic"
    assert {e.source for e in load_events(artifacts, report.observation_id)} >= {good}


async def test_slow_handshake_does_not_delay_console(combined: Device, artifacts: Path) -> None:
    async def stall(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(stall, "127.0.0.1", 0) as listener:
        combined.resources[0].config.update(
            port=listener.sockets[0].getsockname()[1], connect_timeout=0.45
        )
        manager = ObservationManager(DeviceRegistry([combined]), artifacts)
        task = asyncio.create_task(manager.observe(combined.id, 0.2))
        async with asyncio.timeout(2):
            while not list(artifacts.glob("*/events.jsonl")):
                if task.done():
                    pytest.fail((await task).summary)
                await asyncio.sleep(0.01)
        assert not task.done()
        report = await task
    assert report.sources == {"ssh": SourceStatus.UNAVAILABLE, "serial": SourceStatus.AVAILABLE}
    assert report.overlap_seconds == 0
    assert report.coverage[0].start_offset_seconds is None
    assert "timed out" in report.summary
    assert load_events(artifacts, report.observation_id)[0].monotonic_seconds < 0.4


async def test_composite_local_pty(
    combined: Device, terminal: tuple[int, str], artifacts: Path
) -> None:
    master, port = terminal
    combined.resources[1] = Resource(
        id="local", type="serial", driver="serial-console", config={"port": port}
    )
    assert not DeviceRegistry().validate(combined)
    manager = ObservationManager(DeviceRegistry([combined]), artifacts)
    task = asyncio.create_task(manager.observe(combined.id, 0.4))
    async with asyncio.timeout(2):
        while not list(artifacts.glob("*/serial/raw.bin")):
            if task.done():
                pytest.fail((await task).summary)
            os.write(master, b"boot\n")
            await asyncio.sleep(0.02)
    report = await task
    assert report.status == "completed"
    assert report.coverage[1].driver == "SerialDriver"
    assert report.coverage[1].events > 0


async def test_cancel_releases_both_endpoints(
    combined: Device, console_server: Console, artifacts: Path
) -> None:
    manager = ObservationManager(DeviceRegistry([combined]), artifacts)
    task = asyncio.create_task(manager.observe(combined.id, 20.0))
    async with asyncio.timeout(2):
        while not all(
            list(artifacts.glob(f"*/{name}")) for name in ["serial/raw.bin", "ssh/system.log"]
        ):
            if task.done():
                pytest.fail((await task).summary)
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await console_server.ended.wait()
    report = list_reports(artifacts)[0]
    assert report.status == "cancelled"
    assert sum(c.events for c in report.coverage) == len(
        load_events(artifacts, report.observation_id)
    )
    again = await manager.observe(combined.id, 0.25, lock_timeout=0)
    assert again.status == "completed"


async def test_alias_conflict_isolated_and_filtered_sources_do_not_connect(
    combined: Device, console_server: Console, artifacts: Path
) -> None:
    alias = DriverRegistry.default().for_resources(combined, {"serial"})[0].device
    alias.id = "other-device"
    manager = ObservationManager(DeviceRegistry([combined]), artifacts)
    async with DeviceLocks(artifacts / ".locks").hold_channel(alias, 0):
        report = await manager.observe(combined.id, 0.2, lock_timeout=0)
        assert report.sources == {"ssh": SourceStatus.AVAILABLE, "serial": SourceStatus.UNAVAILABLE}
        assert "locked" in report.summary
    report = await manager.observe(combined.id, 0.2, ["ssh"])
    assert report.status == "completed"
    assert console_server.connections == 0
    report = await manager.observe(combined.id, 0.2, ["serial"])
    assert report.status == "completed"
    assert console_server.connections == 1


async def test_health_exec_and_timeline_cli(
    combined: Device, console_server: Console, tmp_path: Path, artifacts: Path
) -> None:
    file = write_config(tmp_path / "combined.yaml", [combined.model_dump(mode="json")])
    base = ["-c", str(file), "-a", str(artifacts)]
    runner = CliRunner()
    result = await asyncio.to_thread(
        runner.invoke, app, [*base, "exec", combined.id, "status", "--json"]
    )
    assert result.exit_code == 7
    assert console_server.connections == 0
    result = await asyncio.to_thread(
        runner.invoke, app, [*base, "device", "health", combined.id, "--json"]
    )
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.stdout)["channels"]) == 2
    result = await asyncio.to_thread(
        runner.invoke, app, [*base, "observe", combined.id, "--duration", "0.25", "--json"]
    )
    assert result.exit_code == 0, result.output
    rid = json.loads(result.stdout)["observation_id"]
    events = load_events(artifacts, rid)
    moment = next(
        e.timestamp.isoformat() for e in events if e.source == "serial" and e.severity == "critical"
    )
    result = runner.invoke(
        app,
        [
            *base,
            "observation",
            "timeline",
            rid,
            "--severity",
            "critical",
            "--start",
            moment,
            "--end",
            moment,
            "--source",
            "serial",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.stdout)) == 1
    result = runner.invoke(app, [*base, "observation", "timeline", rid, "--start", "2020-01-01"])
    assert result.exit_code == 2


@pytest.mark.parametrize(
    "fault", ["duplicate", "missing", "mismatch", "capability", "telnet", "ssh"]
)
async def test_reject_invalid_bindings(combined: Device, tmp_path: Path, fault: str) -> None:
    ssh, console = combined.resources
    if fault == "duplicate":
        console.id = ssh.id
    elif fault == "missing":
        console.driver = None
    elif fault == "mismatch":
        ssh.driver = "serial-console"
    elif fault == "capability":
        combined.capabilities.append("serial.write")
    elif fault == "telnet":
        console.config["port"] = -1
    else:
        ssh.config["known_hosts"] = None
    with pytest.raises(ConfigError):
        DeviceRegistry.from_file(
            write_config(tmp_path / "bad.yaml", [combined.model_dump(mode="json")])
        )


async def test_disjoint_windows_are_not_complete(
    combined: Device, artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from device_studio.core.ssh_driver import SSHDriver

    connect = SSHDriver.connect

    async def delayed(self: SSHDriver) -> None:
        await asyncio.sleep(0.35)
        await connect(self)

    monkeypatch.setattr(SSHDriver, "connect", delayed)
    manager = ObservationManager(DeviceRegistry([combined]), artifacts)
    report = await manager.observe(combined.id, 0.2)
    assert all(c.status == SourceStatus.AVAILABLE for c in report.coverage)
    assert report.status == "partial"
    assert report.overlap_seconds == 0
    assert "must not be treated as a pass" in report.summary
