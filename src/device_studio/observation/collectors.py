"""Collectors: raw evidence capture plus normalized event publication."""

import asyncio
import json
import uuid
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import datetime

from device_studio.core.driver import Driver, DriverError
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
    counts: Counter[str] = field(default_factory=Counter)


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
        sequence=ctx.counts.total(),
        severity=severity,
        payload=payload,
        artifact_refs=artifact_refs,
    )
    # Only persisted events may contribute to coverage and findings.
    ctx.store.append_event(event)
    ctx.counts[source] += 1
    await ctx.bus.publish(event)
    return event


class Collector(ABC):
    """Collects one source for the whole requested duration."""

    source: str = ""
    collector_name: str = ""

    async def collect(self, ctx: CollectionContext, deadline: float) -> Coverage:
        detail: str | None = None
        timer = asyncio.timeout_at(deadline)
        try:
            async with timer:
                detail = await self._run(ctx, deadline)
        except Exception as exc:
            # Only the requested observation deadline is a normal timeout.
            if not (isinstance(exc, TimeoutError) and timer.expired()):
                detail = f"{type(exc).__name__}: {exc}"
                ctx.store.record_error(f"collector {self.source}: {detail}")
        produced = ctx.counts[self.source]
        if detail is not None:
            status = SourceStatus.PARTIAL if produced else SourceStatus.UNAVAILABLE
        elif not produced:
            status = SourceStatus.UNAVAILABLE
            detail = "no events received before deadline"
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


class LineCollector(Collector):
    """Preserve the input stream and frame lines independently of transport reads."""

    raw_path: str
    max_line_bytes = 64 * 1024

    @abstractmethod
    def stream(self, driver: Driver) -> AsyncGenerator[bytes, None]: ...

    async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
        pending = bytearray()
        offset = 0
        try:
            async with aclosing(self.stream(ctx.driver)) as stream:
                async for chunk in stream:
                    ctx.store.write_raw(self.raw_path, chunk)
                    pending.extend(chunk)
                    # Bound memory even when a device sends no line terminators.
                    while pending:
                        end = pending.find(b"\n", 0, self.max_line_bytes) + 1
                        if not end and len(pending) < self.max_line_bytes:
                            break
                        length = end or self.max_line_bytes
                        raw = bytes(pending[:length])
                        del pending[:length]
                        await self._record(ctx, raw, offset)
                        offset += length
                    await asyncio.sleep(0)
        except (asyncio.CancelledError, OSError, DriverError):
            if pending:
                await self._record(ctx, bytes(pending), offset)
            raise
        if pending:
            await self._record(ctx, bytes(pending), offset)
        return "stream ended before deadline"

    async def _record(self, ctx: CollectionContext, raw: bytes, offset: int) -> None:
        replaced = False
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
            replaced = True
        text = text.rstrip("\r\n")
        event_type, severity = classify_ssh_line(text)
        payload: dict[str, object] = {
            "byte_offset": offset,
            "byte_length": len(raw),
            "raw_path": self.raw_path,
            "encoding": "utf-8",
            "decoded_with_replacement": replaced,
        }
        refs = [self.raw_path]
        if self.source == "serial":
            ctx.store.write_raw(SERIAL_LOG, (text + "\n").encode("utf-8"))
            refs.insert(0, SERIAL_LOG)
            event_type = "serial"
            payload["text"] = text
        else:
            payload["line"] = text
        await emit(
            ctx,
            source=self.source,
            event_type=event_type,
            severity=severity,
            payload=payload,
            artifact_refs=refs,
        )


class SshLogCollector(LineCollector):
    source = "ssh"
    collector_name = "ssh-log"
    raw_path = SSH_LOG

    def stream(self, driver: Driver) -> AsyncGenerator[bytes, None]:
        return driver.stream_ssh()


class SerialCollector(LineCollector):
    source = "serial"
    collector_name = "serial-console"
    raw_path = SERIAL_RAW

    def stream(self, driver: Driver) -> AsyncGenerator[bytes, None]:
        return driver.stream_serial()


class MetricsCollector(Collector):
    source = "metrics"
    collector_name = "mock-metrics"

    async def _run(self, ctx: CollectionContext, deadline: float) -> str | None:
        async for payload in ctx.driver.stream_metrics():
            ctx.store.write_raw(
                METRICS_LOG,
                (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"),
            )
            typed_payload: dict[str, object] = {str(key): value for key, value in payload.items()}
            await emit(
                ctx,
                source=self.source,
                event_type="metric",
                severity=Severity.INFO,
                payload=typed_payload,
                artifact_refs=[METRICS_LOG],
            )
        return "stream ended before deadline"


COLLECTORS: dict[str, type[Collector]] = {
    "ssh": SshLogCollector,
    "serial": SerialCollector,
    "metrics": MetricsCollector,
}

# Which device resource must exist for a source to be observable.
SOURCE_RESOURCE_TYPE = {"ssh": "ssh", "serial": "serial", "metrics": "metrics"}
