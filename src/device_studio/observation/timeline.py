"""Event timeline with filtering; keeps evidence references intact."""

from datetime import datetime

from device_studio.core.models import DeviceEvent, Severity


class Timeline:
    """Ordered view of all events in an observation run."""

    def __init__(self) -> None:
        self._events: list[DeviceEvent] = []

    def add(self, event: DeviceEvent) -> None:
        self._events.append(event)

    def all(self) -> list[DeviceEvent]:
        return sorted(self._events, key=lambda event: event.sequence)

    def filter(
        self,
        *,
        source: str | None = None,
        event_type: str | None = None,
        severity: Severity | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[DeviceEvent]:
        result = self.all()
        if source is not None:
            result = [event for event in result if event.source == source]
        if event_type is not None:
            result = [event for event in result if event.event_type == event_type]
        if severity is not None:
            result = [event for event in result if event.severity == severity]
        if start is not None:
            result = [event for event in result if event.timestamp >= start]
        if end is not None:
            result = [event for event in result if event.timestamp <= end]
        return result

    def __len__(self) -> int:
        return len(self._events)
