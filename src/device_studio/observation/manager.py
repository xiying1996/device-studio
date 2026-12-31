"""Observation manager: runs a complete multi-source observation and stores evidence."""

import asyncio
import math
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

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
        self._resource_locks = DeviceLocks(artifacts_root / ".locks")

    async def observe(
        self,
        device_id: str,
        duration_seconds: float,
        sources: list[str] | None = None,
        lock_timeout: float = DEFAULT_LOCK_TIMEOUT,
    ) -> ObservationReport:
        if not math.isfinite(lock_timeout) or lock_timeout < 0:
            raise ObservationError("lock_timeout must be finite and non-negative")
        if not math.isfinite(duration_seconds) or duration_seconds <= 0:
            raise ObservationError("duration_seconds must be greater than 0")
        device = self.devices.get(device_id)
        resources = device.resource_types()
        if sources is None:
            sources = [s for s, resource in SOURCE_RESOURCE_TYPE.items() if resource in resources]
        requested = [source.strip().lower() for source in sources]
        requested = [source for source in dict.fromkeys(requested) if source]
        if not requested:
            raise ObservationError("at least one source is required")

        loop = asyncio.get_running_loop()
        bus = EventBus()
        timeline = Timeline()
        detector_instances: list[Detector] = [cls() for cls in DEFAULT_DETECTORS]

        coverage: dict[str, Coverage] = {}
        active: list[str] = []
        for source in requested:
            detail = None
            if source not in COLLECTORS:
                detail = f"unknown source {source!r}; supported: {', '.join(sorted(COLLECTORS))}"
            elif (required := SOURCE_RESOURCE_TYPE.get(source)) and required not in resources:
                detail = f"device {device.id} has no {required!r} resource"
            else:
                active.append(source)
            coverage[source] = Coverage(
                source=source, status=SourceStatus.UNAVAILABLE, detail=detail
            )

        drivers = self.drivers.for_resources(device, {SOURCE_RESOURCE_TYPE[s] for s in active})
        counts: Counter[str] = Counter()
        cancelled_exc: asyncio.CancelledError | None = None

        lock_deadline = loop.time() + lock_timeout
        async with self._resource_locks.hold(device_id, lock_timeout):
            observation_id = new_observation_id()
            store = EvidenceStore(self.artifacts_root, observation_id, device.id)

            async def on_event(event: DeviceEvent) -> None:
                timeline.add(event)

            bus.subscribe(on_event)
            for detector in detector_instances:
                bus.subscribe(detector.handle)

            started_at = datetime.now(UTC)
            started_monotonic = loop.time()
            try:
                async with asyncio.TaskGroup() as group:
                    for driver in drivers:
                        sources_for_driver = [
                            s
                            for s in active
                            if SOURCE_RESOURCE_TYPE[s] in driver.device.resource_types()
                        ]
                        ctx = CollectionContext(
                            run_id=observation_id,
                            device=device,
                            driver=driver,
                            bus=bus,
                            store=store,
                            started_at=started_at,
                            started_monotonic=started_monotonic,
                            counts=counts,
                        )
                        group.create_task(
                            self._collect_channel(
                                ctx, sources_for_driver, duration_seconds, lock_deadline, coverage
                            )
                        )
            except asyncio.CancelledError as exc:
                cancelled_exc = exc
                for source in active:
                    item = coverage[source]
                    if item.status == SourceStatus.UNAVAILABLE and item.detail is None:
                        item.events = counts[source]
                        item.status = (
                            SourceStatus.PARTIAL if item.events else SourceStatus.UNAVAILABLE
                        )
                        item.detail = "collection cancelled"
            finally:
                for handler, message in bus.errors:
                    store.record_error(f"subscriber {handler}: {message}")

        elapsed = loop.time() - started_monotonic
        findings: list[Finding] = [
            finding for det in detector_instances for finding in det.findings
        ]
        ordered_coverage = [coverage[source] for source in requested]
        status = self._overall_status(ordered_coverage, elapsed, cancelled_exc is not None)
        if status == "completed" and store.errors:
            status = "partial"
        overlap = self._overlap(ordered_coverage)
        if overlap == 0 and status == "completed":
            status = "partial"
        summary = self._summary(status, ordered_coverage, findings, counts.total())
        if overlap == 0:
            summary += " No shared collection window across all requested sources."
            if all(item.status is SourceStatus.AVAILABLE for item in ordered_coverage):
                summary += " This run must not be treated as a pass."
        if store.errors:
            summary += " Errors recorded in manifest.json."
            if overlap != 0 and all(
                item.status is SourceStatus.AVAILABLE for item in ordered_coverage
            ):
                summary += " This run must not be treated as a pass."
        report = ObservationReport(
            observation_id=observation_id,
            device_id=device.id,
            status=status,
            duration_seconds=round(elapsed, 3),
            overlap_seconds=overlap,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            coverage=ordered_coverage,
            summary=summary,
            findings=findings,
            artifacts=store.written_files(),
        )
        store.write_report(report)
        store.finalize()
        if cancelled_exc is not None:
            raise cancelled_exc
        return report

    async def _collect_channel(
        self,
        ctx: CollectionContext,
        sources: list[str],
        duration: float,
        lock_deadline: float,
        coverage: dict[str, Coverage],
    ) -> None:
        """Let each transport start collecting as soon as it connects."""
        loop = asyncio.get_running_loop()
        driver = ctx.driver
        for source in sources:
            resource = driver.device.resource(SOURCE_RESOURCE_TYPE[source])
            coverage[source].resource_id = resource.id if resource else None
            coverage[source].driver = type(driver).__name__

        async def collect(source: str, start: float) -> None:
            item = coverage[source]
            item.start_offset_seconds = round(start - ctx.started_monotonic, 6)
            try:
                result = await COLLECTORS[source]().collect(ctx, start + duration)
                item.status = result.status
                item.collector = result.collector
                item.detail = result.detail
            except Exception as exc:
                item.detail = f"collector {source} failed: {exc}"
                ctx.store.record_error(item.detail)
                if ctx.counts[source]:
                    item.status = SourceStatus.PARTIAL
            finally:
                item.events = ctx.counts[source]
                item.duration_seconds = round(loop.time() - start, 6)

        remaining = max(0.0, lock_deadline - loop.time())
        try:
            async with self._resource_locks.hold_channel(driver.device, remaining):
                try:
                    await driver.connect()
                    start = loop.time()
                    async with asyncio.TaskGroup() as group:
                        for source in sources:
                            group.create_task(collect(source, start))
                finally:
                    try:
                        await driver.disconnect()
                    except Exception as exc:
                        ctx.store.record_error(f"disconnect {sources} failed: {exc}")
        except Exception as exc:
            message = f"cannot connect to {ctx.device.id} ({', '.join(sources)}): {exc}"
            ctx.store.record_error(message)
            for source in sources:
                coverage[source].detail = message

    @staticmethod
    def _overlap(coverage: list[Coverage]) -> float | None:
        """Intersection of collector lifetimes, not evidence of continuous traffic."""
        if len(coverage) < 2:
            return None
        starts, ends = [], []
        for item in coverage:
            start, length = item.start_offset_seconds, item.duration_seconds
            if start is None or length is None or item.status is SourceStatus.UNAVAILABLE:
                return 0.0
            starts.append(start)
            ends.append(start + length)
        return round(max(0.0, min(ends) - max(starts)), 6)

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
        if not findings and total_events and status == "completed":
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
