"""Command line interface: ``devicectl``.

Exit codes: 0 success, 1 operational/validation error, 2 invalid usage.
"""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

import typer
from pydantic import BaseModel

from device_studio import __version__
from device_studio.core.driver import Driver, DriverError
from device_studio.core.locks import DeviceBusyError, DeviceLocks
from device_studio.core.models import DeviceEvent, ObservationReport, Severity
from device_studio.core.registry import ConfigError, DeviceRegistry, DriverRegistry
from device_studio.core.serial_driver import local_ports
from device_studio.observation.evidence import (
    EvidenceError,
    export_evidence,
    finalized_run,
    list_reports,
    load_events,
    load_report,
    verify_evidence,
)
from device_studio.observation.manager import ObservationError, ObservationManager
from device_studio.observation.timeline import Timeline

CONFIG_ENV = "DEVICE_STUDIO_CONFIG"
ARTIFACTS_ENV = "DEVICE_STUDIO_ARTIFACTS"
DEFAULT_CONFIG = "configs/devices.yaml"
DEFAULT_ARTIFACTS = "artifacts"

app = typer.Typer(no_args_is_help=True, add_completion=False, invoke_without_command=True)
device_app = typer.Typer(no_args_is_help=True)
serial_app = typer.Typer(no_args_is_help=True)
observation_app = typer.Typer(no_args_is_help=True)
app.add_typer(device_app, name="device")
app.add_typer(serial_app, name="serial")
app.add_typer(observation_app, name="observation")


class CliState:
    def __init__(self, config: Path, artifacts: Path) -> None:
        self.config = config
        self.artifacts = artifacts


def _state(ctx: typer.Context) -> CliState:
    state: CliState = ctx.obj
    return state


def _fail(message: str, code: int = 1) -> NoReturn:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code)


def _dump_model(model: BaseModel, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(model.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return
    typer.echo(model.model_dump_json(indent=2))


def _registry(state: CliState) -> DeviceRegistry:
    return DeviceRegistry.from_file(state.config)


@asynccontextmanager
async def _connected(locks: DeviceLocks, driver: Driver) -> AsyncIterator[None]:
    async with locks.hold_channel(driver.device):
        try:
            await driver.connect()
            yield
        finally:
            await driver.disconnect()


def _manager(state: CliState) -> ObservationManager:
    return ObservationManager(_registry(state), state.artifacts)


@app.callback()
def root(
    ctx: typer.Context,
    config: Path = typer.Option(
        Path(os.environ.get(CONFIG_ENV, DEFAULT_CONFIG)),
        "--config",
        "-c",
        help="Device configuration YAML.",
    ),
    artifacts: Path = typer.Option(
        Path(os.environ.get(ARTIFACTS_ENV, DEFAULT_ARTIFACTS)),
        "--artifacts",
        "-a",
        help="Directory containing observation evidence.",
    ),
    version: bool = typer.Option(False, "--version", help="Show version and exit."),
) -> None:
    """Device Studio command line: control, observe and inspect devices."""
    if version:
        typer.echo(__version__)
        raise typer.Exit(0)
    ctx.obj = CliState(config, artifacts)


# -- device --------------------------------------------------------------------
@device_app.command("list")
def device_list(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """List configured devices."""
    try:
        registry = _registry(_state(ctx))
    except ConfigError as exc:
        _fail(str(exc))
    devices = registry.all()
    if as_json:
        typer.echo(
            json.dumps(
                [device.model_dump(mode="json") for device in devices], ensure_ascii=False, indent=2
            )
        )
        return
    if not devices:
        typer.echo("no devices configured")
        return
    typer.echo(f"{'ID':<20} {'TYPE':<10} {'STATUS':<10} NAME")
    for device in devices:
        problems = registry.validate(device)
        status = "ok" if not problems else "invalid"
        typer.echo(f"{device.id:<20} {device.device_type:<10} {status:<10} {device.name}")


@device_app.command("info")
def device_info(
    ctx: typer.Context, device_id: str, as_json: bool = typer.Option(False, "--json")
) -> None:
    """Show one device definition."""
    try:
        device = _registry(_state(ctx)).get(device_id)
    except ConfigError as exc:
        _fail(str(exc))
    if as_json:
        typer.echo(json.dumps(device.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return
    typer.echo(f"id: {device.id}")
    typer.echo(f"name: {device.name}")
    typer.echo(f"type: {device.device_type}")
    typer.echo(f"profile: {device.profile}")
    typer.echo(f"capabilities: {', '.join(device.capabilities) or '-'}")
    for resource in device.resources:
        config = json.dumps(resource.config, ensure_ascii=False)
        typer.echo(f"resource: {resource.type} ({resource.id}) {config}")
    if device.metadata:
        typer.echo(f"metadata: {json.dumps(device.metadata, ensure_ascii=False)}")


@device_app.command("validate")
def device_validate(ctx: typer.Context, device_id: str) -> None:
    """Validate one device definition."""
    try:
        registry = _registry(_state(ctx))
        device = registry.get(device_id)
    except ConfigError as exc:
        _fail(str(exc))
    problems = registry.validate(device)
    if problems:
        for problem in problems:
            typer.echo(f"- {problem}")
        _fail(f"device {device_id!r} has {len(problems)} problem(s)")
    typer.echo(f"device {device_id!r} is valid")


@device_app.command("health")
def device_health(
    ctx: typer.Context, device_id: str, as_json: bool = typer.Option(False, "--json")
) -> None:
    """Connect to a device and report its health."""
    state = _state(ctx)
    try:
        device = _registry(state).get(device_id)
        drivers = DriverRegistry.default().for_resources(device)
    except (ConfigError, DriverError) as exc:
        _fail(str(exc))

    async def run() -> dict[str, Any]:
        locks = DeviceLocks(state.artifacts / ".locks")

        async def probe(driver: Driver) -> dict[str, Any]:
            item: dict[str, Any] = {
                "driver": type(driver).__name__,
                "resources": [r.id for r in driver.device.resources],
            }
            try:
                async with _connected(locks, driver):
                    item["healthy"] = await driver.health_check()
            except (DeviceBusyError, DriverError, OSError) as exc:
                item.update(healthy=False, error=str(exc))
            return item

        async with locks.hold(device_id):
            channels = await asyncio.gather(*(probe(driver) for driver in drivers))
        payload: dict[str, Any] = {
            "device_id": device_id,
            "healthy": all(item["healthy"] for item in channels),
            "channels": channels,
        }
        if len(drivers) == 1:
            describe = getattr(drivers[0], "describe", None)
            if callable(describe):
                payload["driver"] = describe()
        return payload

    try:
        payload = asyncio.run(run())
    except (DeviceBusyError, DriverError, OSError) as exc:
        _fail(str(exc))
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        result = "healthy" if payload["healthy"] else "unhealthy"
        typer.echo(f"device {device_id!r} is {result}")
        for item in payload["channels"]:
            if "error" in item:
                typer.echo(f"{item['driver']}: {item['error']}", err=True)
    if not payload["healthy"]:
        raise typer.Exit(1)


@app.command("exec")
def exec_command(
    ctx: typer.Context,
    device_id: str,
    command: str,
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Run one command on a device and print its structured result."""
    state = _state(ctx)
    try:
        device = _registry(state).get(device_id)
        registry = DriverRegistry.default()
        if device.device_type == "composite":
            (driver,) = registry.for_resources(device, {"ssh"})
        else:
            driver = registry.create(device)
    except ConfigError as exc:
        _fail(str(exc))

    if device.device_type in {"serial-console", "telnet-console"}:
        _fail("serial consoles do not support structured exec")

    async def run() -> Any:
        locks = DeviceLocks(state.artifacts / ".locks")
        async with locks.hold(device.id), _connected(locks, driver):
            return await driver.exec_command(command)

    try:
        driver.check_command(command)
        result = asyncio.run(run())
    except (DeviceBusyError, DriverError, OSError) as exc:
        _fail(str(exc))
    if as_json:
        typer.echo(json.dumps(result.model_dump(), ensure_ascii=False, indent=2))
    else:
        if result.stdout:
            typer.echo(result.stdout, nl=False)
        if result.stderr:
            typer.echo(result.stderr, err=True, nl=False)
    raise typer.Exit(result.exit_code)


# -- serial --------------------------------------------------------------------
@serial_app.command("list")
def serial_list(
    ctx: typer.Context,
    as_json: bool = typer.Option(False, "--json"),
    local: bool = typer.Option(False, "--local", help="Enumerate OS ports without opening them."),
) -> None:
    """List configured resources, or enumerate local serial ports with --local."""
    if local:
        try:
            ports = local_ports()
        except OSError as exc:
            _fail(str(exc))
        if as_json:
            typer.echo(json.dumps([{"port": port} for port in ports], ensure_ascii=False))
        else:
            typer.echo("\n".join(ports) or "no local serial ports found")
        return
    try:
        devices = _registry(_state(ctx)).all()
    except ConfigError as exc:
        _fail(str(exc))
    entries = []
    for device in devices:
        for resource in device.resources:
            if resource.type == "serial":
                entries.append(
                    {
                        "device_id": device.id,
                        "port": resource.config.get("port"),
                        "baudrate": resource.config.get("baudrate", 115200),
                    }
                )
    if as_json:
        typer.echo(json.dumps(entries, ensure_ascii=False, indent=2))
        return
    if not entries:
        typer.echo("no serial resources configured")
        return
    for entry in entries:
        typer.echo(f"{entry['device_id']}: port={entry['port']} baudrate={entry['baudrate']}")


# -- observe -------------------------------------------------------------------
def _parse_sources(sources: str) -> list[str]:
    return [part.strip().lower() for part in sources.split(",") if part.strip()]


def _print_report(report: ObservationReport, artifacts: Path) -> None:
    typer.echo(f"Observation {report.observation_id}: {report.status}")
    typer.echo(f"Device: {report.device_id}  Duration: {report.duration_seconds:.2f}s")
    if report.overlap_seconds is not None:
        typer.echo(f"Shared collection window: {report.overlap_seconds:.3f}s")
    typer.echo("Coverage:")
    for item in report.coverage:
        detail = f" ({item.detail})" if item.detail else ""
        timing = ""
        if item.start_offset_seconds is not None and item.duration_seconds is not None:
            timing = (
                f" start=+{item.start_offset_seconds:.3f}s duration={item.duration_seconds:.3f}s"
            )
        typer.echo(f"  {item.source}: {item.status} events={item.events}{timing}{detail}")
    if report.findings:
        typer.echo("Findings:")
        for finding in report.findings:
            evidence = ", ".join(finding.evidence_refs)
            typer.echo(
                f"  [{finding.event_type}] severity={finding.severity} "
                f"confidence={finding.confidence:.2f} evidence={evidence}"
            )
            typer.echo(f"    {finding.reason}")
    else:
        typer.echo("Findings: none")
    typer.echo(f"Report: {artifacts / report.observation_id / 'report.md'}")


@app.command("observe")
def observe(
    ctx: typer.Context,
    device_id: str,
    duration: float = typer.Option(10.0, "--duration", help="Observation duration in seconds."),
    sources: str | None = typer.Option(
        None, "--sources", help="Comma-separated sources. Defaults to configured resources."
    ),
    lock_timeout: float = typer.Option(
        30.0, "--lock-timeout", help="Seconds to wait for exclusive device access."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON."),
) -> None:
    """Collect multiple event sources for a duration and generate evidence."""
    state = _state(ctx)
    try:
        report = asyncio.run(
            _manager(state).observe(
                device_id,
                duration,
                _parse_sources(sources) if sources is not None else None,
                lock_timeout=lock_timeout,
            )
        )
    except (
        ConfigError,
        ObservationError,
        EvidenceError,
        DriverError,
        DeviceBusyError,
    ) as exc:
        _fail(str(exc))
    if as_json:
        typer.echo(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))
    else:
        _print_report(report, state.artifacts)
    if report.status == "failed":
        raise typer.Exit(1)


@serial_app.command("monitor")
def serial_monitor(
    ctx: typer.Context,
    device_id: str,
    duration: float = typer.Option(10.0, "--duration"),
    lock_timeout: float = typer.Option(30.0, "--lock-timeout"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Capture the serial stream for a bounded duration and report its evidence."""
    observe(ctx, device_id, duration, "serial", lock_timeout, as_json)


@observation_app.command("list")
def observation_list(ctx: typer.Context, as_json: bool = typer.Option(False, "--json")) -> None:
    """List observed runs found under the artifacts directory."""
    references = list_reports(_state(ctx).artifacts)
    if as_json:
        rows = [
            {
                "observation_id": item.observation_id,
                "device_id": item.device_id,
                "status": item.status,
                "started_at": item.started_at.isoformat(),
                "findings": len(item.findings),
            }
            for item in references
        ]
        typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not references:
        typer.echo("no observations found")
        return
    typer.echo(f"{'OBSERVATION ID':<34} {'DEVICE':<18} {'STATUS':<10} {'FINDINGS':<8} STARTED")
    for item in references:
        typer.echo(
            f"{item.observation_id:<34} {item.device_id:<18} {item.status:<10} "
            f"{len(item.findings):<8} {item.started_at.isoformat()}"
        )


@observation_app.command("report")
def observation_report(
    ctx: typer.Context,
    observation_id: str,
    as_json: bool = typer.Option(False, "--json", help="Print the JSON report."),
    markdown: bool = typer.Option(False, "--markdown", help="Print the Markdown report."),
) -> None:
    """Show the report of one observation (JSON by default with --json, Markdown otherwise)."""
    state = _state(ctx)
    try:
        if markdown or not as_json:
            path = finalized_run(state.artifacts, observation_id) / "report.md"
            if not path.exists():
                raise EvidenceError(f"observation {observation_id!r} has no Markdown report")
            typer.echo(path.read_text(encoding="utf-8"))
        else:
            _dump_model(load_report(state.artifacts, observation_id), True)
    except EvidenceError as exc:
        _fail(str(exc))


def _format_event(event: DeviceEvent) -> str:
    payload = event.payload
    text_value = payload.get("line") or payload.get("text")
    if text_value is None:
        text_value = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return (
        f"{event.sequence:05d} {event.timestamp.isoformat()} "
        f"[{event.source}] {event.severity.value:<8} {event.event_type:<12} {text_value}"
    )


def _timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        _fail("expected ISO 8601 date and time with a timezone", 2)
    if timestamp.utcoffset() is None:
        _fail("timeline timestamps must include a timezone (Z or UTC offset)", 2)
    return timestamp


@observation_app.command("timeline")
def observation_timeline(
    ctx: typer.Context,
    observation_id: str,
    source: str | None = typer.Option(None, "--source"),
    event_type: str | None = typer.Option(None, "--event-type"),
    severity: Severity | None = typer.Option(None, "--severity"),
    start: str | None = typer.Option(
        None, "--start", help="Inclusive ISO 8601 time with timezone."
    ),
    end: str | None = typer.Option(None, "--end", help="Inclusive ISO 8601 time with timezone."),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Print the ordered event timeline of one observation."""
    state = _state(ctx)
    try:
        events = load_events(state.artifacts, observation_id)
    except EvidenceError as exc:
        _fail(str(exc))
    timeline = Timeline()
    for event in events:
        timeline.add(event)
    lower, upper = _timestamp(start), _timestamp(end)
    if lower and upper and upper < lower:
        _fail("--end must not be earlier than --start", 2)
    selected = timeline.filter(
        source=source, event_type=event_type, severity=severity, start=lower, end=upper
    )
    if as_json:
        typer.echo(
            json.dumps(
                [event.model_dump(mode="json") for event in selected], ensure_ascii=False, indent=2
            )
        )
        return
    for event in selected:
        typer.echo(_format_event(event))


@observation_app.command("verify")
def observation_verify(
    ctx: typer.Context,
    observation_id: str,
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Verify the file inventory, byte counts, and SHA256 values against the manifest."""
    try:
        manifest = verify_evidence(_state(ctx).artifacts, observation_id)
    except EvidenceError as exc:
        if as_json:
            typer.echo(
                json.dumps({"observation_id": observation_id, "valid": False, "error": str(exc)})
            )
            raise typer.Exit(1) from exc
        _fail(str(exc))
    result = {
        "observation_id": observation_id,
        "valid": True,
        "files": len(manifest.files),
        "size_bytes": sum(item.size_bytes for item in manifest.files),
        "collection_errors": len(manifest.errors),
    }
    if as_json:
        typer.echo(json.dumps(result))
    else:
        typer.echo(
            f"Verified {result['files']} files ({result['size_bytes']} bytes). "
            f"Collection errors: {result['collection_errors']}."
        )


@observation_app.command("export")
def observation_export(ctx: typer.Context, observation_id: str) -> None:
    """Verify evidence while exporting a single observation as a ZIP archive."""
    try:
        archive = export_evidence(_state(ctx).artifacts, observation_id)
    except EvidenceError as exc:
        _fail(str(exc))
    typer.echo(str(archive))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
