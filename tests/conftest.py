"""Shared test fixtures: synthetic configs and managers, never real devices."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from device_studio.core.registry import DeviceRegistry
from device_studio.observation.manager import ObservationManager

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))


def write_config(path: Path, devices: list[dict[str, object]]) -> Path:
    path.write_text(
        yaml.safe_dump({"schema_version": "1.0", "devices": devices}, sort_keys=False),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    devices: list[dict[str, object]] = [
        {
            "id": "mock-nvr",
            "name": "Mock NVR",
            "device_type": "nvr",
            "profile": "mock-nvr",
            "capabilities": ["shell.execute", "logs.collect", "serial.read", "metrics.collect"],
            "metadata": {"scenario": "normal"},
            "resources": [
                {"id": "ssh", "type": "ssh", "config": {"host": "127.0.0.1", "port": 2222}},
                {
                    "id": "serial",
                    "type": "serial",
                    "config": {"port": "MOCK-0", "baudrate": 115200},
                },
                {"id": "metrics", "type": "metrics", "config": {}},
            ],
        },
        {
            "id": "mock-nvr-crash",
            "name": "Mock NVR crash",
            "device_type": "nvr",
            "profile": "mock-nvr",
            "metadata": {"scenario": "kernel-panic"},
            "resources": [
                {"id": "ssh", "type": "ssh", "config": {"host": "127.0.0.1", "port": 2223}},
                {
                    "id": "serial",
                    "type": "serial",
                    "config": {"port": "MOCK-1", "baudrate": 115200},
                },
                {"id": "metrics", "type": "metrics", "config": {}},
            ],
        },
    ]
    return write_config(tmp_path / "devices.yaml", devices)


@pytest.fixture
def registry(config_file: Path) -> DeviceRegistry:
    return DeviceRegistry.from_file(config_file)


@pytest.fixture
def artifacts(tmp_path: Path) -> Path:
    return tmp_path / "artifacts"


@pytest.fixture
def manager(registry: DeviceRegistry, artifacts: Path) -> ObservationManager:
    return ObservationManager(registry, artifacts)


_HOLD_LOCK_SCRIPT = """
import sys, time
from filelock import FileLock

lock = FileLock(sys.argv[1])
lock.acquire()
print("locked", flush=True)
time.sleep(float(sys.argv[2]))
lock.release()
"""


def hold_lock_in_other_process(lock_path: Path, seconds: float) -> "subprocess.Popen[str]":
    """Start a separate Python process that holds ``lock_path`` for ``seconds``."""
    process = subprocess.Popen(
        [sys.executable, "-c", _HOLD_LOCK_SCRIPT, str(lock_path), str(seconds)],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    with process.stdout:
        assert process.stdout.readline().strip() == "locked"
    return process
