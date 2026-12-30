"""Timeline tests."""

from datetime import UTC, datetime, timedelta

from device_studio.core.models import DeviceEvent, Severity
from device_studio.observation.timeline import Timeline


def _event(sequence: int, source: str, event_type: str, severity: Severity) -> DeviceEvent:
    return DeviceEvent(
        event_id=f"e{sequence}",
        run_id="run-1",
        device_id="mock-nvr",
        source=source,
        event_type=event_type,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=sequence),
        monotonic_seconds=sequence * 0.1,
        sequence=sequence,
        severity=severity,
        payload={"line": f"line {sequence}"},
        artifact_refs=["ssh/system.log"],
    )


def test_timeline_orders_by_sequence() -> None:
    timeline = Timeline()
    timeline.add(_event(2, "ssh", "log", Severity.INFO))
    timeline.add(_event(1, "serial", "serial", Severity.INFO))
    assert [event.sequence for event in timeline.all()] == [1, 2]


def test_timeline_filters_by_source_type_severity_and_time() -> None:
    timeline = Timeline()
    first = _event(1, "ssh", "log", Severity.INFO)
    second = _event(2, "serial", "serial", Severity.CRITICAL)
    third = _event(3, "ssh", "log", Severity.ERROR)
    for event in (first, second, third):
        timeline.add(event)
    assert [event.sequence for event in timeline.filter(source="ssh")] == [1, 3]
    assert [event.sequence for event in timeline.filter(event_type="serial")] == [2]
    assert [event.sequence for event in timeline.filter(severity=Severity.CRITICAL)] == [2]
    result = timeline.filter(start=second.timestamp, end=third.timestamp)
    assert [event.sequence for event in result] == [2, 3]
    assert len(timeline) == 3
