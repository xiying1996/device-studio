"""Cross-process device exclusivity backed by file locks.

The in-process ``asyncio.Lock`` in :class:`ObservationManager` only serializes
observations inside one Python process. A device console must also be exclusive
across processes (for example a CLI run and a long observation), so each device
gets a lock file created with the mature ``filelock`` library. Acquisition is
polled without blocking the event loop.
"""

import asyncio
import hashlib
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from filelock import FileLock, Timeout

from .models import Device

DEFAULT_LOCK_TIMEOUT = 30.0
POLL_INTERVAL = 0.05


class DeviceBusyError(Exception):
    """Raised when a device lock cannot be acquired within the timeout."""

    def __init__(self, device_id: str, timeout: float) -> None:
        self.device_id = device_id
        self.timeout = timeout
        super().__init__(
            f"device {device_id!r} is locked by another process or observation "
            f"(waited {timeout:.1f}s)"
        )


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", value)
    return cleaned if cleaned not in {"", ".", ".."} else "device"


class DeviceLocks:
    """Creates and holds file locks for devices under ``root``."""

    def __init__(self, root: Path) -> None:
        self._local: dict[str, asyncio.Lock] = {}
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def hold(
        self, device_id: str, timeout: float = DEFAULT_LOCK_TIMEOUT
    ) -> AsyncIterator[None]:
        """Apply one waiting budget across the local queue and the file lock."""
        local = self._local.setdefault(device_id, asyncio.Lock())
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        try:
            async with asyncio.timeout_at(deadline):
                await local.acquire()
        except TimeoutError:
            raise DeviceBusyError(device_id, timeout) from None
        try:
            lock = await self.acquire(device_id, max(0.0, deadline - loop.time()))
            try:
                yield
            finally:
                lock.release()
        finally:
            local.release()

    @asynccontextmanager
    async def hold_channel(
        self, device: Device, timeout: float = DEFAULT_LOCK_TIMEOUT
    ) -> AsyncIterator[None]:
        """Also serialize aliases of the same real endpoint under this lock root."""
        if device.device_type not in {"ssh", "serial-console", "telnet-console"}:
            yield
            return
        resource = device.resource("ssh" if device.device_type == "ssh" else "serial")
        if resource is None:
            raise ValueError("missing channel resource")
        config = resource.config
        if device.device_type == "serial-console":
            port = str(config["port"]).strip()
            address = "serial:" + os.path.normcase(os.path.realpath(port))
        else:
            host = str(config["host"]).strip().casefold().rstrip(".")
            address = f"tcp:[{host}]:{config.get('port', 22)}"
        key = hashlib.sha256(address.encode()).hexdigest()
        channels = DeviceLocks(self.root / "resources")
        try:
            handle = await channels.acquire(key, timeout)
        except DeviceBusyError:
            raise DeviceBusyError(f"{device.id}/{resource.id}", timeout) from None
        try:
            yield
        finally:
            handle.release()

    def path_for(self, device_id: str) -> Path:
        return self.root / f"{_safe_name(device_id)}.lock"

    async def acquire(self, device_id: str, timeout: float) -> FileLock:
        if timeout < 0:
            raise ValueError("lock timeout must be >= 0")
        lock = FileLock(self.path_for(device_id))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            try:
                lock.acquire(timeout=0)
                return lock
            except Timeout:
                if loop.time() >= deadline:
                    raise DeviceBusyError(device_id, timeout) from None
                await asyncio.sleep(min(POLL_INTERVAL, deadline - loop.time()))
