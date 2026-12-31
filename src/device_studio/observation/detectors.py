"""Deterministic detectors. No LLM involvement and no guessed root causes."""

import re
from abc import ABC, abstractmethod

from device_studio.core.models import DeviceEvent, Finding, Severity

DETECTOR_VERSION = "1.0"

_TEXT_FIELDS = ("line", "text")


def _text(event: DeviceEvent) -> str | None:
    for field_name in _TEXT_FIELDS:
        value = event.payload.get(field_name)
        if isinstance(value, str):
            return value
    return None


class Detector(ABC):
    """Emits at most one finding per run to keep reports readable."""

    detector_id: str = ""
    event_type: str = ""
    severity: Severity = Severity.WARNING
    confidence: float = 0.0
    threshold: str | None = None

    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self._matched_sources: set[str] = set()

    async def handle(self, event: DeviceEvent) -> None:
        if event.source in self._matched_sources:
            return
        reason = self._match(event)
        if reason is None:
            return
        self._matched_sources.add(event.source)
        if self.findings:
            # Preserve one example from each source without inferring causality.
            finding = self.findings[0]
            finding.event_ids.append(event.event_id)
            finding.evidence_refs = list(
                dict.fromkeys([*finding.evidence_refs, *event.artifact_refs])
            )
            return
        self.findings.append(
            Finding(
                detector_id=self.detector_id,
                detector_version=DETECTOR_VERSION,
                event_type=self.event_type,
                severity=self.severity,
                confidence=self.confidence,
                reason=reason,
                threshold=self.threshold,
                evidence_refs=list(event.artifact_refs),
                event_ids=[event.event_id],
            )
        )

    @abstractmethod
    def _match(self, event: DeviceEvent) -> str | None:
        """Return a human-readable reason when the event matches, else None."""


class TextPatternDetector(Detector):
    pattern: re.Pattern[str]
    description: str

    def _match(self, event: DeviceEvent) -> str | None:
        text = _text(event)
        if text is None:
            return None
        match = self.pattern.search(text)
        if match is None:
            return None
        snippet = text.strip()
        if len(snippet) > 200:
            snippet = snippet[:197] + "..."
        return f"{self.description}; matched {match.group(0)!r} in: {snippet}"


class KernelPanicDetector(TextPatternDetector):
    detector_id = "kernel-panic"
    event_type = "kernel_panic"
    severity = Severity.CRITICAL
    confidence = 0.95
    pattern = re.compile(r"kernel panic|not syncing", re.IGNORECASE)
    description = "Kernel panic text observed on a device console"


class ProcessCrashDetector(TextPatternDetector):
    detector_id = "process-crash"
    event_type = "process_crash"
    severity = Severity.ERROR
    confidence = 0.90
    pattern = re.compile(
        r"segfault at|core dumped|Main process exited, code=signal|exited, code=.*SEGV",
        re.IGNORECASE,
    )
    description = "A process crash signature was reported by the kernel or service manager"


class RebootDetector(TextPatternDetector):
    detector_id = "reboot"
    event_type = "reboot"
    severity = Severity.WARNING
    confidence = 0.80
    pattern = re.compile(
        r"Reached target reboot|reboot: Restarting system|rebooting", re.IGNORECASE
    )
    description = "Device reboot activity observed"


class MemoryGrowthDetector(Detector):
    detector_id = "memory-growth"
    event_type = "memory_growth"
    severity = Severity.WARNING
    confidence = 0.60
    threshold = "mem_used_mb >= 700.0"
    limit = 700.0

    def _match(self, event: DeviceEvent) -> str | None:
        if event.source != "metrics":
            return None
        value = event.payload.get("mem_used_mb")
        if not isinstance(value, (int, float)):
            return None
        if value < self.limit:
            return None
        return (
            f"Memory usage reported at {value} MB, above the configured candidate threshold "
            f"of {self.limit} MB; this is a candidate signal that needs scenario calibration"
        )


DEFAULT_DETECTORS: tuple[type[Detector], ...] = (
    KernelPanicDetector,
    ProcessCrashDetector,
    RebootDetector,
    MemoryGrowthDetector,
)
