"""Loopback SSH, ephemeral keys, simulated commands. No external shell is started."""

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import asyncssh
import pytest
from typer.testing import CliRunner

from device_studio.cli import app
from device_studio.core.driver import CapabilityNotSupported, DriverError
from device_studio.core.models import Device, SourceStatus
from device_studio.core.registry import ConfigError, DeviceRegistry, DriverRegistry
from device_studio.core.ssh_driver import SSHDriver
from device_studio.observation.evidence import list_reports, load_events
from device_studio.observation.manager import ObservationManager
from tests.conftest import write_config
from tests.integration.conftest import SSH_KEY_VAR, SSH_RAW


async def test_connect_execute_disconnect_and_timeout(endpoint: Device) -> None:
    endpoint.resources[0].config["command_timeout"] = 0.2
    driver = DriverRegistry.default().create(endpoint)
    assert isinstance(driver, SSHDriver)
    with pytest.raises(CapabilityNotSupported):
        await driver.exec_command("status extra")
    await driver.connect()
    try:
        assert await driver.health_check()
        result = await driver.exec_command("status")
        assert (result.stdout, result.stderr, result.exit_code) == ("ready\n", "warning\n", 7)
        with pytest.raises(DriverError, match="timed out"):
            await driver.exec_command("slow")
        assert (await driver.exec_command("status")).exit_code == 7
    finally:
        await driver.disconnect()
    assert not await driver.health_check()
    await driver.disconnect()


@pytest.mark.parametrize("bad", ["unknown", "changed", "missing", "wrong-identity"])
async def test_identity_checks_fail_closed(endpoint: Device, bad: str) -> None:
    cfg = endpoint.resources[0].config
    file = Path(cfg["known_hosts"])
    reason = "host key verification"
    if bad == "changed":
        other = asyncssh.generate_private_key("ssh-ed25519")
        file.write_bytes(f"[127.0.0.1]:{cfg['port']} ".encode() + other.export_public_key())
    elif bad == "unknown":
        file.write_bytes(b"")
    elif bad == "missing":
        file.unlink()
        reason = "known_hosts"
    else:
        cfg["username"] = "invalid"
        reason = "authentication failed"
    driver = SSHDriver(endpoint)
    with pytest.raises(DriverError, match=reason):
        await driver.connect()
    assert not await driver.health_check()


@pytest.mark.parametrize("command", ["logs", "short"])
async def test_logs_preserve_fragments_and_end_status(
    endpoint: Device, artifacts: Path, command: str
) -> None:
    endpoint.resources[0].config["log_command"] = command
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    report = await manager.observe(endpoint.id, 0.35, ["ssh"])
    assert report.status == ("completed" if command == "logs" else "partial")
    assert report.coverage[0].events == 3
    assert report.findings[0].event_type == "kernel_panic"
    assert report.findings[0].evidence_refs == ["ssh/system.log"]
    data = (artifacts / report.observation_id / "ssh/system.log").read_bytes()
    assert data == SSH_RAW
    events = load_events(artifacts, report.observation_id)
    for event, line in zip(events, SSH_RAW.splitlines(keepends=True), strict=True):
        offset = event.payload["byte_offset"]
        assert data[offset : offset + event.payload["byte_length"]] == line
    if command == "short":
        assert "status 3" in report.summary


async def test_sftp_reads_file_and_appends(
    endpoint: Device, tmp_path: Path, artifacts: Path
) -> None:
    cfg = endpoint.resources[0].config
    del cfg["log_command"]
    cfg["sftp_log_path"] = "/events.log"
    target = tmp_path / "sftp" / "events.log"
    target.write_bytes(b"first\n")
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    task = asyncio.create_task(manager.observe(endpoint.id, 0.55, ["ssh"]))
    async with asyncio.timeout(2):
        while not list(artifacts.glob("*/ssh/system.log")):
            if task.done():
                pytest.fail((await task).summary)
            await asyncio.sleep(0.01)
    with target.open("ab") as handle:
        handle.write(b"second\n")
    report = await task
    assert report.status == "completed"
    assert (
        artifacts / report.observation_id / "ssh/system.log"
    ).read_bytes() == target.read_bytes()


async def test_cancel_then_reconnect(endpoint: Device, artifacts: Path) -> None:
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    task = asyncio.create_task(manager.observe(endpoint.id, 10, ["ssh"]))
    async with asyncio.timeout(2):
        while not list(artifacts.glob("*/events.jsonl")):
            if task.done():
                pytest.fail((await task).summary)
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert list_reports(artifacts)[0].status == "cancelled"
    report = await manager.observe(endpoint.id, 0.2, ["ssh"], lock_timeout=0)
    assert report.sources["ssh"] == SourceStatus.AVAILABLE


async def test_cli_uses_allowlist_and_external_credential(
    endpoint: Device, tmp_path: Path, artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = write_config(tmp_path / "config.yaml", [endpoint.model_dump(mode="json")])
    base = ["-c", str(file), "-a", str(artifacts)]
    runner = CliRunner()
    result = await asyncio.to_thread(
        runner.invoke, app, [*base, "exec", endpoint.id, "status", "--json"]
    )
    assert result.exit_code == 7, result.output
    assert json.loads(result.stdout)["stdout"] == "ready\n"
    monkeypatch.delenv(SSH_KEY_VAR)
    for command, reason in [("status extra", "allowlist"), ("status", "credential reference")]:
        result = await asyncio.to_thread(runner.invoke, app, [*base, "exec", endpoint.id, command])
        assert result.exit_code == 1
        assert reason in result.output


@pytest.mark.parametrize(
    "bad",
    [
        {"known_hosts": None},
        {"known_hosts": ""},
        {"port": 0},
        {"credential_ref": "literal"},
        {"password": "never-print-this"},
        {"command_timeout": 0},
        {"allowed_commands": []},
        {"sftp_log_path": "/data"},
        {"log_command": None, "sftp_log_path": "/../file"},
    ],
)
async def test_unsafe_config_rejected(
    endpoint: Device, tmp_path: Path, bad: dict[str, object]
) -> None:
    endpoint.resources[0].config.update(bad)
    file = write_config(tmp_path / "bad.yaml", [endpoint.model_dump(mode="json")])
    with pytest.raises(ConfigError) as error:
        DeviceRegistry.from_file(file)
    assert "never-print-this" not in str(error.value)


async def test_handshake_timeout_and_lock_release(endpoint: Device, artifacts: Path) -> None:
    closed = asyncio.Event()

    async def stall(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    cfg = endpoint.resources[0].config
    original_port = cfg["port"]
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    async with await asyncio.start_server(stall, "127.0.0.1", 0) as server:
        cfg["port"] = server.sockets[0].getsockname()[1]
        cfg["connect_timeout"] = 0.2
        failed = await manager.observe(endpoint.id, 1.0)
        assert failed.status == "failed"
        assert "SSH connection timed out" in failed.summary
        assert list_reports(artifacts)[0].status == "failed"
        await asyncio.wait_for(closed.wait(), timeout=2)
    cfg["port"] = original_port
    del cfg["connect_timeout"]
    assert (await manager.observe(endpoint.id, 0.2, lock_timeout=0)).status == "completed"


async def test_cli_ssh_observe_and_replay(
    endpoint: Device, tmp_path: Path, artifacts: Path
) -> None:
    file = write_config(tmp_path / "ssh.yaml", [endpoint.model_dump(mode="json")])
    base = ["-c", str(file), "-a", str(artifacts)]

    async def invoke(*args: str) -> Any:
        result = await asyncio.to_thread(CliRunner().invoke, app, [*base, *args, "--json"])
        assert result.exit_code == 0, result.output
        assert os.environ[SSH_KEY_VAR] not in result.output
        return json.loads(result.stdout)

    health = await invoke("device", "health", endpoint.id)
    assert health["healthy"]
    report = await invoke("observe", endpoint.id, "--duration", "0.25")
    assert report["status"] == "completed"
    assert [item["source"] for item in report["coverage"]] == ["ssh"]
    assert await invoke("observation", "report", report["observation_id"]) == report
    events = await invoke("observation", "timeline", report["observation_id"])
    assert len(events) == 3


async def test_no_connection_for_unavailable_source(
    endpoint: Device, artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SSH_KEY_VAR)
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    report = await manager.observe(endpoint.id, 0.1, ["serial"])
    assert report.status == "failed"
    assert "has no" in report.summary
    assert "credential" not in report.summary


async def test_missing_sftp_file_is_not_a_success(endpoint: Device, artifacts: Path) -> None:
    cfg = endpoint.resources[0].config
    del cfg["log_command"]
    cfg["sftp_log_path"] = "/missing.log"
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    report = await manager.observe(endpoint.id, 0.3)
    assert report.status == "failed"
    assert "SFTPNoSuchFile" in report.summary


async def test_abrupt_disconnect_preserves_evidence(endpoint: Device, artifacts: Path) -> None:
    endpoint.resources[0].config["log_command"] = "drop"
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    report = await manager.observe(endpoint.id, 1.0)
    assert report.status == "partial"
    assert report.coverage[0].events == 1
    assert report.coverage[0].detail
    assert (
        load_events(artifacts, report.observation_id)[0].payload["line"]
        == "message before disconnect"
    )


async def test_ssh_without_log_capability_never_executes_commands(
    endpoint: Device, artifacts: Path
) -> None:
    endpoint.capabilities.remove("logs.collect")
    del endpoint.resources[0].config["log_command"]
    manager = ObservationManager(DeviceRegistry([endpoint]), artifacts)
    report = await manager.observe(endpoint.id, 0.1)
    assert report.status == "failed"
    assert "disabled" in report.summary
    assert not report.artifacts


async def test_unreadable_key_path_not_disclosed(
    endpoint: Device, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "do-not-disclose"
    monkeypatch.setenv(SSH_KEY_VAR, str(missing))
    driver = SSHDriver(endpoint)
    with pytest.raises(DriverError, match="referenced SSH identity") as error:
        await driver.connect()
    assert str(missing) not in str(error.value)
