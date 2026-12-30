"""Device registry: loads and validates YAML device configuration."""

from pathlib import Path

import yaml
from pydantic import ValidationError

from .driver import Driver
from .mock_driver import MockDriver
from .models import Device, DeviceConfig
from .telnet_driver import TelnetConsoleDriver

SUPPORTED_RESOURCE_TYPES = {"ssh", "serial", "web", "http", "rtsp", "power", "video", "metrics"}
SUPPORTED_CAPABILITIES = {
    "shell.execute",
    "shell.interactive",
    "serial.read",
    "serial.write",
    "device.info",
    "device.reboot",
    "firmware.upgrade",
    "firmware.rollback",
    "web.navigate",
    "web.screenshot",
    "video.capture",
    "logs.collect",
    "metrics.collect",
}


class ConfigError(Exception):
    """Raised when the device configuration cannot be loaded."""


class DriverRegistry:
    """Maps a device type/profile to a driver implementation."""

    def __init__(self) -> None:
        self._drivers: dict[str, type[Driver]] = {}

    def register(self, device_type: str, driver_cls: type[Driver]) -> None:
        self._drivers[device_type] = driver_cls

    def supports(self, device_type: str) -> bool:
        return device_type in self._drivers

    def create(self, device: Device) -> Driver:
        driver_cls = self._drivers.get(device.device_type)
        if driver_cls is None:
            raise ConfigError(
                f"no driver registered for device_type {device.device_type!r} "
                f"(device {device.id!r})"
            )
        return driver_cls(device)

    @classmethod
    def default(cls) -> "DriverRegistry":
        registry = cls()
        registry.register("nvr", MockDriver)
        registry.register("ipc", MockDriver)
        registry.register("dvr", MockDriver)
        registry.register("linux", MockDriver)
        registry.register("telnet-console", TelnetConsoleDriver)
        return registry


class DeviceRegistry:
    """In-memory device catalogue backed by a YAML file."""

    def __init__(self, devices: list[Device] | None = None) -> None:
        self._devices: dict[str, Device] = {}
        for device in devices or []:
            self._add(device)

    def _add(self, device: Device) -> None:
        if device.id in self._devices:
            raise ConfigError(f"duplicate device id {device.id!r}")
        self._devices[device.id] = device

    @classmethod
    def from_file(cls, path: Path) -> "DeviceRegistry":
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"device config not found: {path}") from exc
        except yaml.YAMLError as exc:
            raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"device config {path} must be a mapping")
        try:
            config = DeviceConfig.model_validate(raw)
        except ValidationError as exc:
            raise ConfigError(f"invalid device config {path}: {exc}") from exc
        registry = cls(config.devices)
        for device in registry.all():
            problems = registry.validate(device)
            if problems:
                raise ConfigError(f"device {device.id!r} is invalid: {'; '.join(problems)}")
        return registry

    def all(self) -> list[Device]:
        return list(self._devices.values())

    def get(self, device_id: str) -> Device:
        try:
            return self._devices[device_id]
        except KeyError as exc:
            raise ConfigError(f"unknown device {device_id!r}") from exc

    def validate(self, device: Device) -> list[str]:
        """Return a list of configuration problems; empty means valid."""
        problems: list[str] = []
        if not device.id:
            problems.append("id must not be empty")
        seen_types: set[str] = set()
        for resource in device.resources:
            if resource.type not in SUPPORTED_RESOURCE_TYPES:
                problems.append(f"unsupported resource type {resource.type!r}")
            if resource.type in seen_types:
                problems.append(f"duplicate resource type {resource.type!r}")
            seen_types.add(resource.type)
            if resource.type == "ssh" and not {"host"} <= resource.config.keys():
                problems.append("ssh resource requires 'host'")
            if resource.type == "serial" and not {"port"} <= resource.config.keys():
                problems.append("serial resource requires 'port'")
            if resource.type == "web" and not {"url"} <= resource.config.keys():
                problems.append("web resource requires 'url'")
            if resource.type == "rtsp" and not {"url"} <= resource.config.keys():
                problems.append("rtsp resource requires 'url'")
        for capability in device.capabilities:
            if capability not in SUPPORTED_CAPABILITIES:
                problems.append(f"unsupported capability {capability!r}")
        if not DriverRegistry.default().supports(device.device_type):
            problems.append(f"no driver for device_type {device.device_type!r}")
        return problems
