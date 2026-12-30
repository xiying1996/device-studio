"""CLI tests: everything runs against the fictional mock devices."""

import json
import zipfile
from pathlib import Path

from typer.testing import CliRunner

from device_studio.cli import app

runner = CliRunner()


def _base(config_file: Path, artifacts: Path) -> list[str]:
    return ["--config", str(config_file), "--artifacts", str(artifacts)]


def test_device_commands(config_file: Path, artifacts: Path) -> None:
    result = runner.invoke(app, [*_base(config_file, artifacts), "device", "list"])
    assert result.exit_code == 0
    assert "mock-nvr-crash" in result.stdout

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "device", "info", "mock-nvr", "--json"]
    )
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["id"] == "mock-nvr"

    result = runner.invoke(app, [*_base(config_file, artifacts), "device", "validate", "mock-nvr"])
    assert result.exit_code == 0
    assert "is valid" in result.stdout

    result = runner.invoke(app, [*_base(config_file, artifacts), "device", "health", "mock-nvr"])
    assert result.exit_code == 0
    assert "healthy" in result.stdout

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "exec", "mock-nvr", "uname -a", "--json"]
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout)["exit_code"] == 0


def test_observe_then_inspect_outputs(config_file: Path, artifacts: Path) -> None:
    result = runner.invoke(
        app,
        [
            *_base(config_file, artifacts),
            "observe",
            "mock-nvr-crash",
            "--duration",
            "0.5",
            "--sources",
            "ssh,serial",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    observation_id = report["observation_id"]
    assert report["status"] == "partial"
    assert report["findings"][0]["event_type"] == "kernel_panic"

    result = runner.invoke(app, [*_base(config_file, artifacts), "observation", "list", "--json"])
    assert result.exit_code == 0
    rows = json.loads(result.stdout)
    assert rows[0]["observation_id"] == observation_id

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "observation", "report", observation_id, "--json"]
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout)["observation_id"] == observation_id

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "observation", "report", observation_id]
    )
    assert result.exit_code == 0
    assert "Kernel panic" in result.stdout

    result = runner.invoke(
        app,
        [
            *_base(config_file, artifacts),
            "observation",
            "timeline",
            observation_id,
            "--source",
            "serial",
            "--json",
        ],
    )
    assert result.exit_code == 0
    events = json.loads(result.stdout)
    assert events and all(event["source"] == "serial" for event in events)

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "observation", "timeline", observation_id]
    )
    assert result.exit_code == 0
    assert "kernel" in result.stdout.lower()

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "observation", "export", observation_id]
    )
    assert result.exit_code == 0
    archive = Path(result.stdout.strip())
    assert archive.exists()
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
    assert f"{observation_id}/report.json" in names
    assert f"{observation_id}/serial/serial.log" in names


def test_errors_use_nonzero_exit_code(config_file: Path, artifacts: Path) -> None:
    result = runner.invoke(app, [*_base(config_file, artifacts), "device", "info", "nope"])
    assert result.exit_code == 1
    assert "unknown device" in result.output

    result = runner.invoke(
        app, [*_base(config_file, artifacts), "observation", "report", "missing-id"]
    )
    assert result.exit_code == 1


def test_serial_list(config_file: Path, artifacts: Path) -> None:
    result = runner.invoke(app, [*_base(config_file, artifacts), "serial", "list", "--json"])
    assert result.exit_code == 0
    entries = json.loads(result.stdout)
    assert {entry["device_id"] for entry in entries} == {"mock-nvr", "mock-nvr-crash"}


def test_observe_reports_busy_device(config_file: Path, artifacts: Path) -> None:
    from device_studio.core.locks import DeviceLocks
    from tests.conftest import hold_lock_in_other_process

    lock_path = DeviceLocks(artifacts / ".locks").path_for("mock-nvr")
    process = hold_lock_in_other_process(lock_path, 5.0)
    try:
        result = runner.invoke(
            app,
            [
                *_base(config_file, artifacts),
                "observe",
                "mock-nvr",
                "--duration",
                "0.2",
                "--sources",
                "ssh",
                "--lock-timeout",
                "0.2",
            ],
        )
    finally:
        process.kill()
        process.wait()
    assert result.exit_code == 1
    assert "locked by another process or observation" in result.output
