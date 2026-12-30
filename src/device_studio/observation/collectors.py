"""Collectors: raw evidence capture plus normalized event publication."""

import asyncio
import itertools
import json
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime

from device_studio.core.driver import Driver
from device_studio.core.models import (
    Coverage,
    Device,
    DeviceEvent,
    Severity,
    SourceStatus,
    utcnow,
)
from device_studio.observation.bus import EventBus
from device_studio.observation.evidence import EvidenceStore
from device_studio.observation.normalizer import classify_ssh_line

SSH_LOG = "ssh/system.log"
SERIAL_RAW = "serial/raw.bin"
SERIAL_LOG = "serial/serial.log"
METRICS_LOG = "metrics/metrics.jsonl"


@dataclass
class CollectionContext:
    run_id: str
    device: Device
    driver: Driver
    bus: EventBus
    store: EvidenceStore
    started_at: datetime
    started_monotonic: float
    sequence: Iterator[int] = field(default_factory=lambda: itertools.count())
    events_emitted: int = 0
    source_counts: dict[str, int] = field(default_factory=dict)


async def emit(
    ctx: CollectionContext,
    *,
    source: str,
    event_type: str,
    severity: Severity,
    payload: dict[str, object],
    artifact_refs: list[str],
) -> DeviceEvent:
    event = DeviceEvent(
        event_id=uuid.uuid4().hex,
        run_id=ctx.run_id,
        device_id=ctx.device.id,
        source=source,
        event_type=event_type,
        timestamp=utcnow(),
        monotonic_seconds=asyncio.get_running_loop().time() - ctx.started_monotonic,
        sequence=next(ctx.sequence),
        severity=severity,
        payload=payload,
        artifact_refs=artifact_refs,
    )
    ctx.events_emitted += 1
    ctx.source_counts[source] = ctx.source_counts.get(source, 0) + 1
    await ctx.bus.publish(event)
    return event


class Collector(ABC):
    """Collects one source for the whole requested duration."""

    source: str = ""
    collector_name: str = ""

    async def collect(self, ctx: CollectionContext, deadline: float) -> Coverage:
        before = ctx.source_counts.get(self.source, 0)
        detail: str | None = None
        error: str | None = None
        try:
            detail = await self._run(ctx, deadline)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - failures become coverage, not crashes
            error = f"{type(exc).__name__}: {exc}"
            ctx.store.record_error(f"collector {self.source}: {error}")
        produced = ctx.source_counts.get(self.source, 0) - before
        if error is not None:
            status = SourceStatus.PARTIAL if produced else SourceStatus.UNAVAILABLE
            detail = error
        elif detail == "stream ended before deadline":
            status = SourceStatus.PARTIAL if produced else SourceStatus.UNAVAILABLE
        else:
            status = SourceStatus.AVAILABLE
        return Coverage(
            source=self.source,
            status=status,
            collector=self.collector_name,
            detail=detail,
            events=produced,
        )

    @abstractmethod
    async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
        """Consume the source until the deadline; return an optional detail note."""


class SshLogCollector(Collector):
    source = "ssh"
    collector_name = "ssh-log"

    async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
        ended_early = False
        try:
            async with asyncio.timeout_at(deadline):
                async for line in ctx.driver.stream_ssh():
                    ctx.store.write_raw(SSH_LOG, (line + "\n").encode("utf-8"))
                    event_type, severity = classify_ssh_line(line)
                    await emit(
                        ctx,
                        source=self.source,
                        event_type=event_type,
                        severity=severity,
                        payload={"line": line},
                        artifact_refs=[SSH_LOG],
                    )
                ended_early = True
        except TimeoutError:
            pass
        return "stream ended before deadline" if ended_early else None


class SerialCollector(Collector):
    source = "serial"
    collector_name = "serial-console"

    async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
        ended_early = False
        try:
            async with asyncio.timeout_at(deadline):
                async for raw in ctx.driver.stream_serial():
                    ctx.store.write_raw(SERIAL_RAW, raw)
                    text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    ctx.store.write_raw(SERIAL_LOG, (text + "\n").encode("utf-8"))
                    _, severity = classify_ssh_line(text)
                    await emit(
                        ctx,
                        source=self.source,
                        event_type="serial",
                        severity=severity,
                        payload={
                            "text": text,
                            "encoding": "utf-8",
                            "decoded_with_replacement": True,
                        },
                        artifact_refs=[SERIAL_LOG, SERIAL_RAW],
                    )
                ended_early = True
        except TimeoutError:
            pass
        return "stream ended before deadline" if ended_early else None


class MetricsCollector(Collector):
    source = "metrics"
    collector_name = "mock-metrics"

    async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
        ended_early = False
        try:
            async with asyncio.timeout_at(deadline):
                async for payload in ctx.driver.stream_metrics():
                    ctx.store.write_raw(
                        METRICS_LOG,
                        (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode(
                            "utf-8"
                        ),
                    )
                    typed_payload: dict[str, object] = {
                        str(key): value for key, value in payload.items()
                    }
                    await emit(
                        ctx,
                        source=self.source,
                        event_type="metric",
                        severity=Severity.INFO,
                        payload=typed_payload,
                        artifact_refs=[METRICS_LOG],
                    )
                ended_early = True
        except TimeoutError:
            pass
        return "stream ended before deadline" if ended_early else None


COLLECTORS: dict[str, type[Collector]] = {
    "ssh": SshLogCollector,
    "serial": SerialCollector,
    "metrics": MetricsCollector,
}

# Which device resource must exist for a source to be observable.
SOURCE_RESOURCE_TYPE = {"ssh": "ssh", "serial": "serial", "metrics": "metrics"}
