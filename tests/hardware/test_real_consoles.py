"""Opt-in integration tests against real lab consoles.

These tests open the serial consoles listed in ``configs/devices.local.yaml``
(gitignored, contains real addresses) and run a short read-only observation.
They are skipped unless ``DEVICE_STUDIO_HARDWARE_TESTS=1`` is set and the local
config exists. No command is sent other than the configured probe newline.
"""

import os
from pathlib import Path

import pytest

from device_studio.core.models import SourceStatus
from device_studio.core.registry import DeviceRegistry
from device_studio.observation.manager import ObservationManager

pytestmark = [
    pytest.mark.hardware,
    pytest.mark.skipif(
        os.environ.get("DEVICE_STUDIO_HARDWARE_TESTS") != "1",
        reason="set DEVICE_STUDIO_HARDWARE_TESTS=1 to run real-device tests",
    ),
]

LOCAL_CONFIG = Path(__file__).resolve().parents[2] / "configs" / "devices.local.yaml"


@pytest.mark.asyncio
async def test_console_observation_is_read_only_and_complete(tmp_path: Path) -> None:
    if not LOCAL_CONFIG.exists():
        pytest.skip("configs/devices.local.yaml not present")
    registry = DeviceRegistry.from_file(LOCAL_CONFIG)
    manager = ObservationManager(registry, tmp_path / "artifacts")
    consoles = [
        device
        for device in registry.all()
        if device.device_type in {"serial-console", "telnet-console"}
    ]
    if not consoles:
        pytest.skip("no serial consoles configured")
    for device in consoles:
        report = await manager.observe(device.id, 2.0, ["serial"], lock_timeout=5.0)
        assert report.status in {"completed", "partial"}, report.summary
        coverage = {item.source: item for item in report.coverage}
        serial = coverage["serial"]
        assert serial.status in {SourceStatus.AVAILABLE, SourceStatus.PARTIAL}
        assert serial.events > 0, f"{device.id}: no console output captured"
        manifest_errors = (
            tmp_path / "artifacts" / report.observation_id / "manifest.json"
        ).read_text(encoding="utf-8")
        assert '"errors": []' in manifest_errors
