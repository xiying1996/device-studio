"""Unit tests for deterministic detectors."""

from datetime import UTC, datetime

import pytest

from device_studio.core.models import DeviceEvent, Severity
from device_studio.observation.detectors import (
    KernelPanicDetector,
    MemoryGrowthDetector,
    ProcessCrashDetector,
    RebootDetector,
)


def _event(source: str = "serial", **payload: object) -> DeviceEvent:
    return DeviceEvent(
        event_id="e1",
        run_id="run-1",
        device_id="mock-nvr",
        source=source,
        event_type="serial" if source == "serial" else "log",
        timestamp=datetime.now(UTC),
        monotonic_seconds=0.1,
        sequence=0,
        severity=Severity.INFO,
        payload=dict(payload),
        artifact_refs=["serial/serial.log"],
    )


@pytest.mark.asyncio
async def test_kernel_panic_detector_matches_serial_text() -> None:
    detector = KernelPanicDetector()
    await detector.handle(_event(text="Kernel panic - not syncing: VFS"))
    assert len(detector.findings) == 1
    finding = detector.findings[0]
    assert finding.event_type == "kernel_panic"
    assert finding.detector_id == "kernel-panic"
    assert finding.evidence_refs == ["serial/serial.log"]
    assert finding.event_ids == ["e1"]


@pytest.mark.asyncio
async def test_kernel_panic_detector_does_not_match_normal_line() -> None:
    detector = KernelPanicDetector()
    await detector.handle(_event(line="systemd[1]: Started mock-app.service"))
    assert detector.findings == []


@pytest.mark.asyncio
async def test_detector_emits_at_most_one_finding_per_run() -> None:
    detector = KernelPanicDetector()
    await detector.handle(_event(text="Kernel panic one"))
    await detector.handle(_event(text="Kernel panic two"))
    assert len(detector.findings) == 1


@pytest.mark.asyncio
async def test_process_crash_detector() -> None:
    detector = ProcessCrashDetector()
    await detector.handle(_event(line="kernel: mock-app[1234]: segfault at 0 ip 0"))
    assert len(detector.findings) == 1
    assert detector.findings[0].severity is Severity.ERROR


@pytest.mark.asyncio
async def test_reboot_detector() -> None:
    detector = RebootDetector()
    await detector.handle(_event(line="systemd[1]: Reached target reboot.target"))
    assert len(detector.findings) == 1


@pytest.mark.asyncio
async def test_memory_growth_detector_threshold() -> None:
    detector = MemoryGrowthDetector()
    await detector.handle(_event(source="metrics", mem_used_mb=650.0))
    assert detector.findings == []
    await detector.handle(_event(source="metrics", mem_used_mb=720.0))
    assert len(detector.findings) == 1
    assert "720.0 MB" in detector.findings[0].reason
