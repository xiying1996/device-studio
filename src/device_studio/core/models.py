"""Core domain models shared by drivers, observation and the CLI."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "1.0"


def utcnow() -> datetime:
    return datetime.now(UTC)


class SourceStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class DeviceStatus(StrEnum):
    UNKNOWN = "unknown"
    ONLINE = "online"
    OFFLINE = "offline"


class Resource(BaseModel):
    """A connection or observation endpoint attached to a device."""

    model_config = ConfigDict(extra="forbid")

    id: str
    type: Literal["ssh", "serial", "web", "http", "rtsp", "power", "video", "metrics"]
    driver: Literal["ssh", "serial-console", "telnet-console"] | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    status: DeviceStatus = DeviceStatus.UNKNOWN


class Device(BaseModel):
    """A managed embedded device. Resources are declared, never assumed."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    id: str
    name: str
    device_type: str
    profile: str
    capabilities: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    resources: list[Resource] = Field(default_factory=list)

    def resource(self, resource_type: str) -> Resource | None:
        for resource in self.resources:
            if resource.type == resource_type:
                return resource
        return None

    def resource_types(self) -> set[str]:
        return {resource.type for resource in self.resources}


class DeviceEvent(BaseModel):
    """A single normalized observation event. Raw evidence is referenced, not inlined."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    event_id: str
    run_id: str
    device_id: str
    source: str
    event_type: str
    timestamp: datetime
    monotonic_seconds: float
    sequence: int
    severity: Severity = Severity.INFO
    payload: dict[str, Any] = Field(default_factory=dict)
    artifact_refs: list[str] = Field(default_factory=list)


class Finding(BaseModel):
    """A candidate anomaly produced by a detector, always tied to evidence."""

    model_config = ConfigDict(extra="forbid")

    detector_id: str
    detector_version: str
    event_type: str
    severity: Severity
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    reason: str
    threshold: str | None = None
    evidence_refs: list[str] = Field(min_length=1)
    event_ids: list[str] = Field(default_factory=list)


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    status: SourceStatus
    collector: str | None = None
    resource_id: str | None = None
    driver: str | None = None
    start_offset_seconds: float | None = Field(default=None, ge=0)
    duration_seconds: float | None = Field(default=None, ge=0)
    detail: str | None = None
    events: int = 0


class ArtifactRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(ge=0, strict=True)


class EvidenceManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"]
    observation_id: str
    device_id: str
    created_at: datetime
    files: list[ArtifactRef]
    errors: list[str]


class ObservationReport(BaseModel):
    """The externally visible result of one observation run."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    observation_id: str
    device_id: str
    status: Literal["completed", "partial", "failed", "cancelled"]
    duration_seconds: float
    overlap_seconds: float | None = Field(default=None, ge=0)
    started_at: datetime
    finished_at: datetime
    coverage: list[Coverage]
    summary: str
    findings: list[Finding] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list)

    @property
    def sources(self) -> dict[str, SourceStatus]:
        return {item.source: item.status for item in self.coverage}


class RunIndexEntry(BaseModel):
    """One row of the lightweight run index used by `observation list`."""

    observation_id: str
    device_id: str
    status: str
    started_at: datetime
    finished_at: datetime
    findings: int
    run_dir: str


class DeviceConfig(BaseModel):
    """Decoded YAML device configuration file."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    devices: list[Device]

    @field_validator("schema_version")
    @classmethod
    def _known_schema(cls, value: str) -> str:
        if value != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version {value!r}, expected {SCHEMA_VERSION!r}")
        return value
