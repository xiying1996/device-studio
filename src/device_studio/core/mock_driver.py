"""Deterministic mock device driver.

The mock driver exists so that the observation pipeline can be developed and
tested without hardware. All output it produces is synthetic; scenario names
are configuration, never real device protocols.
"""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from .driver import Driver, DriverError, ExecResult
from .models import Device

TICK_SECONDS = 0.05


class MockDriver(Driver):
    """Simulated NVR with ssh logs, a serial console and simple metrics."""

    def __init__(self, device: Device) -> None:
        super().__init__(device)
        self.scenario = str(device.metadata.get("scenario", "normal"))
        self.connected = False
        self._tick = 0

    async def connect(self) -> None:
        await asyncio.sleep(0)
        self.connected = True

    async def disconnect(self) -> None:
        await asyncio.sleep(0)
        self.connected = False

    async def health_check(self) -> bool:
        return self.connected

    async def exec_command(self, command: str) -> ExecResult:
        if not self.connected:
            raise DriverError("mock device is not connected")
        if command == "uname -a":
            return ExecResult(
                command=command,
                stdout="Linux mock-nvr 5.10.0-mock #1 SMP PREEMPT_GNU/Linux aarch64 GNU/Linux\n",
                stderr="",
                exit_code=0,
            )
        if command in {"reboot", "poweroff"}:
            raise DriverError(f"refusing to run destructive command {command!r} on a mock device")
        return ExecResult(command=command, stdout=f"mock: {command}\n", stderr="", exit_code=0)

    # -- ssh system log stream ------------------------------------------------
    async def stream_ssh(self) -> AsyncGenerator[bytes, None]:
        if not self.connected:
            raise DriverError("mock device is not connected")
        index = 0
        while True:
            index += 1
            line = self._ssh_line(index)
            if line is None:
                return
            yield (line + "\n").encode("utf-8")
            await asyncio.sleep(TICK_SECONDS)

    def _ssh_line(self, index: int) -> str | None:
        base = f"systemd[1]: mock-nvr: tick {index}"
        if self.scenario == "kernel-panic":
            if index == 2:
                return "kernel: BUG: soft lockup - CPU#0 stuck for 22s! [mock-app:123]"
            if index >= 4:
                return None  # ssh becomes unreachable after the panic
            return f"sshd[900]: session {index} accepted"
        if self.scenario == "process-crash":
            if index == 2:
                return "kernel: mock-app[1234]: segfault at 0 ip 00000000 sp 00000000 error 4"
            if index == 3:
                return "systemd[1]: mock-app.service: Main process exited, code=signal, status=SEGV"
            if index == 4:
                return "systemd[1]: mock-app.service: Scheduled restart job"
        if self.scenario == "reboot" and index == 2:
            return "systemd[1]: Reached target reboot.target"
        if self.scenario == "memory-leak" and index % 2 == 0:
            return f"mock-app[222]: memory usage growing, tick {index}"
        if index == 5:
            return f"mock-app[222]: heartbeat ok (tick {index})"
        return base

    # -- serial console stream ------------------------------------------------
    async def stream_serial(self) -> AsyncGenerator[bytes, None]:
        if not self.connected:
            raise DriverError("mock device is not connected")
        index = 0
        while True:
            index += 1
            text = self._serial_line(index)
            if text is None:
                return
            yield text.encode("utf-8")
            await asyncio.sleep(TICK_SECONDS)

    def _serial_line(self, index: int) -> str | None:
        if self.scenario == "kernel-panic":
            if index == 1:
                return "Starting kernel ...\r\n"
            if index == 2:
                return (
                    "Kernel panic - not syncing: VFS: Unable to mount root fs "
                    "on unknown-block(0,0)\r\n"
                )
            if index >= 3:
                return None
        if self.scenario == "normal" and index == 1:
            return "mock-nvr login: \r\n"
        return f"serial: boot tick {index}\r\n"

    # -- metrics stream --------------------------------------------------------
    async def stream_metrics(self) -> AsyncIterator[dict[str, Any]]:
        if not self.connected:
            raise DriverError("mock device is not connected")
        index = 0
        while True:
            index += 1
            mem_mb = 300.0 + (index * 60.0 if self.scenario == "memory-leak" else 0.0)
            if self.scenario == "kernel-panic" and index >= 3:
                mem_mb = 0.0  # device is dead; collector keeps polling
            yield {
                "cpu_percent": 5.0 if self.scenario != "kernel-panic" else 0.0,
                "mem_used_mb": round(mem_mb, 1),
                "uptime_seconds": index * 10,
            }
            await asyncio.sleep(TICK_SECONDS)

    def describe(self) -> dict[str, Any]:
        return {
            "driver": "mock",
            "scenario": self.scenario,
            "tick_seconds": TICK_SECONDS,
            "streams": {"ssh": "text lines", "serial": "raw bytes", "metrics": "json objects"},
        }


def dump_metric(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)
