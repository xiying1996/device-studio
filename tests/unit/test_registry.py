"""Unit tests for models and the device registry."""

from pathlib import Path

import pytest

from device_studio.core.models import Device, Resource
from device_studio.core.registry import ConfigError, DeviceRegistry, DriverRegistry
from tests.conftest import REPO_ROOT, write_config


def test_example_config_validates() -> None:
    registry = DeviceRegistry.from_file(REPO_ROOT / "configs" / "devices.yaml")
    ids = {device.id for device in registry.all()}
    assert {"mock-nvr", "mock-nvr-crash", "mock-ipc-crash"} <= ids
    for device in registry.all():
        assert device.metadata.get("synthetic") is True
        assert registry.validate(device) == []


def test_registry_rejects_duplicate_ids(tmp_path: Path) -> None:
    device = {
        "id": "dup",
        "name": "dup",
        "device_type": "nvr",
        "profile": "mock-nvr",
        "resources": [{"id": "ssh", "type": "ssh", "config": {"host": "127.0.0.1"}}],
    }
    path = write_config(tmp_path / "dupes.yaml", [device, device])
    with pytest.raises(ConfigError, match="duplicate device id"):
        DeviceRegistry.from_file(path)


def test_registry_reports_bad_device_definition(tmp_path: Path) -> None:
    device = {
        "id": "bad",
        "name": "bad",
        "device_type": "nvr",
        "profile": "mock-nvr",
        "capabilities": ["not.a.real.capability"],
        "resources": [{"id": "serial", "type": "serial", "config": {}}],
    }
    path = write_config(tmp_path / "bad.yaml", [device])
    with pytest.raises(ConfigError, match="invalid"):
        DeviceRegistry.from_file(path)


def test_registry_validate_reports_problems_for_missing_resource_fields() -> None:
    device = Device(
        id="d1",
        name="d1",
        device_type="nvr",
        profile="p",
        resources=[Resource(id="s", type="serial", config={})],
    )
    problems = DeviceRegistry().validate(device)
    assert "serial resource requires 'port'" in problems


def test_registry_unknown_device_raises() -> None:
    registry = DeviceRegistry()
    with pytest.raises(ConfigError, match="unknown device"):
        registry.get("missing")


def test_registry_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        DeviceRegistry.from_file(tmp_path / "nope.yaml")


def test_device_resource_lookup(registry: DeviceRegistry) -> None:
    device = registry.get("mock-nvr")
    assert device.resource("ssh") is not None
    assert device.resource("web") is None
    assert device.resource_types() == {"ssh", "serial", "metrics"}


def test_driver_registry_creates_mock_driver(registry: DeviceRegistry) -> None:
    driver = DriverRegistry.default().create(registry.get("mock-nvr"))
    assert driver.device.id == "mock-nvr"
    assert driver.describe()["scenario"] == "normal"  # type: ignore[attr-defined]
