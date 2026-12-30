"""Normalization of raw device output into typed events."""

import re

from device_studio.core.models import Severity

_ERROR_RE = re.compile(r"\b(error|failed|failure|exited|segfault|panic|fatal)\b", re.IGNORECASE)
_WARN_RE = re.compile(r"\b(warn|warning|degraded|retry)\b", re.IGNORECASE)


def classify_ssh_line(line: str) -> tuple[str, Severity]:
    """Map one system-log line to (event_type, severity).

    This is intentionally a deterministic keyword heuristic; the raw line stays
    available as evidence, and detectors make their own independent decisions.
    """
    if re.search(r"kernel panic|not syncing", line, re.IGNORECASE):
        return "log", Severity.CRITICAL
    if _ERROR_RE.search(line):
        return "log", Severity.ERROR
    if _WARN_RE.search(line):
        return "log", Severity.WARNING
    return "log", Severity.INFO
