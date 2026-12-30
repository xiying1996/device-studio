"""Observation manager: runs a complete multi-source observation and stores evidence."""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from device_studio.core.driver import Driver
from device_studio.core.locks import DEFAULT_LOCK_TIMEOUT, DeviceLocks
from device_studio.core.models import (
    Coverage,
    DeviceEvent,
    Finding,
    ObservationReport,
    SourceStatus,
)
from device_studio.core.registry import DeviceRegistry, DriverRegistry
from device_studio.observation.bus import EventBus
from device_studio.observation.collectors import (
    COLLECTORS,
    SOURCE_RESOURCE_TYPE,
    CollectionContext,
)
from device_studio.observation.detectors import DEFAULT_DETECTORS, Detector
from device_studio.observation.evidence import EvidenceStore
from device_studio.observation.timeline import Timeline


class ObservationError(Exception):
    """Raised when an observation cannot be started at all."""


def new_observation_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


class ObservationManager:
    """Owns the observation lifecycle and per-device resource locks."""

    def __init__(
        self,
        devices: DeviceRegistry,
        artifacts_root: Path,
        drivers: DriverRegistry | None = None,
    ) -> None:
        self.devices = devices
        self.artifacts_root = artifacts_root
        self.drivers = drivers or DriverRegistry.default()
        self._locks: dict[str, asyncio.Lock] = {}
        self._resource_locks = DeviceLocks(artifacts_root / ".locks")

    def _lock(self, device_id: str) -> asyncio.Lock:
        return self._locks.setdefault(device_id, asyncio.Lock())

    async def observe(
        self,
        device_id: str,
        duration_seconds: float,
        sources: list[str] | None = None,
        lock_timeout: float = DEFAULT_LOCK_TIMEOUT,
    ) -> ObservationReport:
        if duration_seconds <= 0:
            raise ObservationError("duration_seconds must be greater than 0")
        requested = [source.strip().lower() for source in (sources or ["ssh", "serial", "metrics"])]
        requested = [source for source in dict.fromkeys(requested) if source]
        if not requested:
            raise ObservationError("at least one source is required")

        device = self.devices.get(device_id)
        driver = self.drivers.create(device)

        loop = asyncio.get_running_loop()
        bus = EventBus()
        timeline = Timeline()
        detector_instances: list[Detector] = [cls() for cls in DEFAULT_DETECTORS]

        coverage: dict[str, Coverage] = {}
        tasks: list[asyncio.Task[Coverage]] = []
        cancelled = False
        cancelled_exc: asyncio.CancelledError | None = None

        async with self._lock(device_id):
            file_lock = await self._resource_locks.acquire(device_id, lock_timeout)
            try:
                observation_id = new_observation_id()
                store = EvidenceStore(self.artifacts_root, observation_id, device.id)

                async def persist_event(event: DeviceEvent) -> None:
                    store.append_event(event)

                async def on_event(event: DeviceEvent) -> None:
                    timeline.add(event)

                bus.subscribe(persist_event)
                bus.subscribe(on_event)
                for detector in detector_instances:
                    bus.subscribe(detector.handle)

                try:
                    await driver.connect()
                except Exception as exc:
                    raise ObservationError(f"cannot connect to {device_id}: {exc}") from exc
                started_at = datetime.now(UTC)
                started_monotonic = loop.time()
                ctx = CollectionContext(
                    run_id=observation_id,
                    device=device,
                    driver=driver,
                    bus=bus,
                    store=store,
                    started_at=started_at,
                    started_monotonic=started_monotonic,
                )
                try:
                    for source in requested:
                        if source not in COLLECTORS:
                            coverage[source] = Coverage(
                                source=source,
                                status=SourceStatus.UNAVAILABLE,
                                detail=(
                                    f"unknown source {source!r}; "
                                    f"supported: {', '.join(sorted(COLLECTORS))}"
                                ),
                            )
                            continue
                        required = SOURCE_RESOURCE_TYPE.get(source)
                        if required is not None and required not in device.resource_types():
                            coverage[source] = Coverage(
                                source=source,
                                status=SourceStatus.UNAVAILABLE,
                                detail=f"device {device.id} has no {required!r} resource",
                            )
                            continue
                        coverage[source] = Coverage(
                            source=source,
                            status=SourceStatus.UNAVAILABLE,
                            detail="not started",
                        )
                        collector = COLLECTORS[source]()
                        tasks.append(
                            asyncio.create_task(
                                collector.collect(ctx, started_monotonic + duration_seconds)
                            )
                        )
                    results = await asyncio.gather(*tasks, return_exceptions=True)
                    for result in results:
                        if isinstance(result, Coverage):
                            coverage[result.source] = result
                        elif isinstance(result, BaseException):
                            store.record_error(f"collector task failed: {result!r}")
                    for handler, message in bus.errors:
                        store.record_error(f"subscriber {handler}: {message}")
                except asyncio.CancelledError as exc:
                    cancelled = True
                    cancelled_exc = exc
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                finally:
                    await self._safe_disconnect(driver, store)
            finally:
                file_lock.release()

        elapsed = loop.time() - started_monotonic
        findings: list[Finding] = [
            finding for det in detector_instances for finding in det.findings
        ]
        ordered_coverage = [coverage[source] for source in requested]
        status = self._overall_status(ordered_coverage, elapsed, cancelled)
        report = ObservationReport(
            observation_id=observation_id,
            device_id=device.id,
            status=status,
            duration_seconds=round(elapsed, 3),
            started_at=started_at,
            finished_at=datetime.now(UTC),
            coverage=ordered_coverage,
            summary=self._summary(status, ordered_coverage, findings, ctx.events_emitted),
            findings=findings,
            artifacts=store.written_files(),
        )
        store.write_report(report)
        store.finalize()
        if cancelled_exc is not None:
            raise cancelled_exc
        return report

    @staticmethod
    async def _safe_disconnect(driver: Driver, store: EvidenceStore) -> None:
        try:
            await driver.disconnect()
        except Exception as exc:  # noqa: BLE001 - disconnect must not mask the run result
            store.record_error(f"disconnect failed: {type(exc).__name__}: {exc}")

    @staticmethod
    def _overall_status(
        coverage: list[Coverage], elapsed: float, cancelled: bool
    ) -> Literal["completed", "partial", "failed", "cancelled"]:
        if cancelled:
            return "cancelled"
        if elapsed <= 0:
            return "failed"
        if not coverage or all(item.status is SourceStatus.UNAVAILABLE for item in coverage):
            return "failed"
        if all(item.status is SourceStatus.AVAILABLE for item in coverage):
            return "completed"
        return "partial"

    @staticmethod
    def _summary(
        status: str,
        coverage: list[Coverage],
        findings: list[Finding],
        total_events: int,
    ) -> str:
        parts = [
            f"Observation {status}: {total_events} event(s) collected, "
            f"{len(findings)} candidate finding(s)."
        ]
        if not findings:
            parts.append("No candidate anomaly was detected in the available sources.")
        for item in coverage:
            if item.status is not SourceStatus.AVAILABLE:
                parts.append(
                    f"Source {item.source} was {item.status.value}: {item.detail or ''}".strip()
                )
        incomplete = [item for item in coverage if item.status is not SourceStatus.AVAILABLE]
        if incomplete and all(item.status is SourceStatus.UNAVAILABLE for item in coverage):
            parts.append("Data is insufficient; this run must not be treated as a pass.")
        elif incomplete:
            parts.append(
                "Data is incomplete for sources that were not fully available; "
                "this run must not be treated as a pass."
            )
        return " ".join(parts)
