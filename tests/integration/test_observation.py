"""End-to-end observation tests against the mock device (no hardware)."""

import asyncio
import json
from pathlib import Path

import pytest

from device_studio.core.models import SourceStatus
from device_studio.observation import manager as manager_module
from device_studio.observation.collectors import COLLECTORS, CollectionContext, Collector
from device_studio.observation.evidence import list_reports, load_events, load_report
from device_studio.observation.manager import ObservationManager


@pytest.mark.asyncio
async def test_kernel_panic_end_to_end_creates_traceable_evidence(
    manager: ObservationManager, artifacts: Path
) -> None:
    report = await manager.observe("mock-nvr-crash", 0.5, ["ssh", "serial", "metrics"])

    # After the simulated panic the mock ssh/serial streams end early, so
    # coverage is partial even though events and a finding were captured.
    assert report.status == "partial"
    assert report.sources == {
        "ssh": SourceStatus.PARTIAL,
        "serial": SourceStatus.PARTIAL,
        "metrics": SourceStatus.AVAILABLE,
    }
    details = {item.source: item.detail for item in report.coverage}
    assert "ended before deadline" in (details["ssh"] or "")
    assert "ended before deadline" in (details["serial"] or "")
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.event_type == "kernel_panic"
    assert finding.evidence_refs == ["serial/serial.log", "serial/raw.bin"]

    run_dir = artifacts / report.observation_id
    events = load_events(artifacts, report.observation_id)
    assert events, "expected collected events"
    assert [event.sequence for event in events] == list(range(len(events)))
    assert all(event.run_id == report.observation_id for event in events)
    assert finding.event_ids[0] in {event.event_id for event in events}
    assert {event.source for event in events} == {"ssh", "serial", "metrics"}

    serial_events = [event for event in events if event.source == "serial"]
    assert any("Kernel panic" in event.payload.get("text", "") for event in serial_events)
    assert (run_dir / "serial" / "raw.bin").read_bytes().startswith(b"Starting kernel")

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest_paths = {entry["path"] for entry in manifest["files"]}
    assert {"events.jsonl", "report.json", "report.md", "ssh/system.log"} <= manifest_paths
    assert manifest["errors"] == []

    saved = load_report(artifacts, report.observation_id)
    assert saved.observation_id == report.observation_id
    assert saved.findings[0].event_type == "kernel_panic"
    assert (run_dir / "report.md").read_text(encoding="utf-8").startswith("# Observation Report")


@pytest.mark.asyncio
async def test_healthy_baseline_reports_no_findings(
    manager: ObservationManager, artifacts: Path
) -> None:
    report = await manager.observe("mock-nvr", 0.3, ["ssh", "serial"])
    assert report.status == "completed"
    assert report.findings == []
    assert "No candidate anomaly" in report.summary
    assert all(item.events > 0 for item in report.coverage)
    assert (artifacts / report.observation_id / "report.json").exists()


@pytest.mark.asyncio
async def test_unknown_source_is_explicitly_unavailable(manager: ObservationManager) -> None:
    report = await manager.observe("mock-nvr", 0.3, ["ssh", "web"])
    assert report.status == "partial"
    coverage = {item.source: item for item in report.coverage}
    assert coverage["ssh"].status is SourceStatus.AVAILABLE
    assert coverage["web"].status is SourceStatus.UNAVAILABLE
    assert "unknown source" in (coverage["web"].detail or "")
    assert "must not be treated as a pass" in report.summary


@pytest.mark.asyncio
async def test_all_sources_unavailable_marks_run_failed(
    manager: ObservationManager,
) -> None:
    report = await manager.observe("mock-nvr", 0.2, ["web"])
    assert report.status == "failed"
    assert report.findings == []
    assert "Data is insufficient" in report.summary


@pytest.mark.asyncio
async def test_single_collector_failure_is_isolated(
    manager: ObservationManager, artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingCollector(Collector):
        source = "metrics"
        collector_name = "failing-test-collector"

        async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
            raise RuntimeError("simulated collector failure")

    monkeypatch.setitem(COLLECTORS, "metrics", FailingCollector)
    assert manager_module.COLLECTORS is COLLECTORS

    report = await manager.observe("mock-nvr", 0.4, ["ssh", "serial", "metrics"])
    assert report.status == "partial"
    coverage = {item.source: item for item in report.coverage}
    assert coverage["ssh"].status is SourceStatus.AVAILABLE
    assert coverage["metrics"].status is SourceStatus.UNAVAILABLE
    assert "simulated collector failure" in (coverage["metrics"].detail or "")
    assert coverage["ssh"].events > 0

    manifest = json.loads(
        (artifacts / report.observation_id / "manifest.json").read_text(encoding="utf-8")
    )
    assert any("simulated collector failure" in error for error in manifest["errors"])


@pytest.mark.asyncio
async def test_cancellation_stops_collectors_and_still_writes_report(
    manager: ObservationManager, artifacts: Path
) -> None:
    task = asyncio.create_task(manager.observe("mock-nvr", 5.0, ["ssh", "serial"]))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    reports = list_reports(artifacts)
    assert reports and reports[0].status == "cancelled"
    assert (artifacts / reports[0].observation_id / "report.json").exists()

    # The device lock must have been released and the driver reusable.
    follow_up = await asyncio.wait_for(manager.observe("mock-nvr", 0.2, ["ssh"]), timeout=2)
    assert follow_up.status == "completed"


@pytest.mark.asyncio
async def test_concurrent_observations_are_serialized_per_device(
    manager: ObservationManager,
) -> None:
    async def run(duration: float) -> float:
        report = await manager.observe("mock-nvr", duration, ["ssh"])
        return report.started_at.timestamp()

    first, second = await asyncio.gather(run(0.3), run(0.3))
    # The second observation started only after the first finished, so the
    # run directories and device state never overlap.
    assert abs(first - second) >= 0.25
    reports = list_reports(manager.artifacts_root)
    assert len(reports) == 2
    assert len({item.observation_id for item in reports}) == 2


@pytest.mark.asyncio
async def test_invalid_duration_and_empty_sources_rejected(
    manager: ObservationManager,
) -> None:
    from device_studio.observation.manager import ObservationError

    with pytest.raises(ObservationError, match="duration_seconds"):
        await manager.observe("mock-nvr", 0, ["ssh"])
    with pytest.raises(ObservationError, match="at least one source"):
        await manager.observe("mock-nvr", 0.1, ["  "])
    with pytest.raises(Exception, match="unknown device"):
        await manager.observe("does-not-exist", 0.1, ["ssh"])


@pytest.mark.asyncio
async def test_device_busy_when_lock_is_held_by_another_process(
    manager: ObservationManager, artifacts: Path
) -> None:
    from device_studio.core.locks import DeviceBusyError, DeviceLocks
    from tests.conftest import hold_lock_in_other_process

    lock_path = DeviceLocks(artifacts / ".locks").path_for("mock-nvr")
    before = {path.name for path in artifacts.iterdir() if path.is_dir()}
    process = hold_lock_in_other_process(lock_path, 5.0)
    try:
        with pytest.raises(DeviceBusyError, match="mock-nvr"):
            await manager.observe("mock-nvr", 0.2, ["ssh"], lock_timeout=0.2)
    finally:
        process.kill()
        process.wait()
    # A locked device must not leave a half-written run directory behind.
    after = {path.name for path in artifacts.iterdir() if path.is_dir()}
    assert after == before

    report = await manager.observe("mock-nvr", 0.2, ["ssh"], lock_timeout=1.0)
    assert report.status == "completed"


async def test_counts_are_per_source_even_if_one_stream_is_empty(
    manager: ObservationManager, artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Empty(Collector):
        source = "serial"

        async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
            await asyncio.sleep(0.08)
            return "stream ended before deadline"

    monkeypatch.setitem(COLLECTORS, "serial", Empty)
    report = await manager.observe("mock-nvr", 0.2, ["ssh", "serial", "metrics"])
    events = load_events(artifacts, report.observation_id)
    assert report.sources["serial"] == SourceStatus.UNAVAILABLE
    for entry in report.coverage:
        assert entry.events == sum(e.source == entry.source for e in events)


async def test_failed_event_write_cannot_produce_success_or_untraceable_findings(
    manager: ObservationManager, artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from device_studio.observation.evidence import EvidenceError, EvidenceStore

    def fail(*args: object) -> None:
        raise EvidenceError("events unavailable")

    monkeypatch.setattr(EvidenceStore, "append_event", fail)
    report = await manager.observe("mock-nvr-crash", 0.2, ["serial"])
    assert report.status == "failed"
    assert report.coverage[0].events == 0
    assert not report.findings
    assert "events unavailable" in report.summary
    assert not load_events(artifacts, report.observation_id)


async def test_detector_failure_degrades_run(
    manager: ObservationManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from device_studio.observation.detectors import KernelPanicDetector

    def fail(*args: object) -> None:
        raise RuntimeError("broken detector")

    monkeypatch.setattr(KernelPanicDetector, "_match", fail)
    report = await manager.observe("mock-nvr", 0.1, ["serial"])
    assert report.status == "partial"
    assert "manifest.json" in report.summary
    assert "must not be treated as a pass" in report.summary


async def test_local_lock_timeout_and_independent_devices(manager: ObservationManager) -> None:
    from device_studio.core.locks import DeviceBusyError

    async with manager._resource_locks.hold("mock-nvr", 0):
        with pytest.raises(DeviceBusyError):
            await manager.observe("mock-nvr", 0.1, ["ssh"], lock_timeout=0.02)
        other = await manager.observe("mock-nvr-crash", 0.2, ["serial"], lock_timeout=0)
        assert other.findings[0].event_type == "kernel_panic"
    report = await manager.observe("mock-nvr", 0.1, ["ssh"], lock_timeout=0)
    assert report.status == "completed"


async def test_driver_timeout_does_not_count_as_normal_deadline(
    manager: ObservationManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from device_studio.core.mock_driver import MockDriver

    async def stalled(self: MockDriver):
        yield b"boot"
        raise TimeoutError("driver timeout")

    monkeypatch.setattr(MockDriver, "stream_serial", stalled)
    report = await manager.observe("mock-nvr", 1.0, ["serial"])
    assert report.status == "partial"
    assert "driver timeout" in report.summary


async def test_two_devices_collect_concurrently_with_separate_evidence(
    manager: ObservationManager, artifacts: Path
) -> None:
    healthy, crash = await asyncio.gather(
        manager.observe("mock-nvr", 0.3, ["serial"]),
        manager.observe("mock-nvr-crash", 0.3, ["serial"]),
    )
    assert max(healthy.started_at, crash.started_at) < min(healthy.finished_at, crash.finished_at)
    assert healthy.findings == []
    assert crash.findings[0].event_type == "kernel_panic"
    for report in (healthy, crash):
        events = load_events(artifacts, report.observation_id)
        assert {event.device_id for event in events} == {report.device_id}
        assert len(events) == report.coverage[0].events
