"""Cross-process device lock tests."""

from pathlib import Path

import pytest

from device_studio.core.locks import DeviceBusyError, DeviceLocks
from tests.conftest import hold_lock_in_other_process


@pytest.mark.asyncio
async def test_acquire_and_release(tmp_path: Path) -> None:
    locks = DeviceLocks(tmp_path)
    handle = await locks.acquire("device-a", timeout=0)
    try:
        assert locks.path_for("device-a").exists()
    finally:
        handle.release()
    again = await locks.acquire("device-a", timeout=0)
    again.release()


@pytest.mark.asyncio
async def test_lock_is_exclusive_across_processes(tmp_path: Path) -> None:
    locks = DeviceLocks(tmp_path)
    process = hold_lock_in_other_process(locks.path_for("device-a"), 5.0)
    try:
        with pytest.raises(DeviceBusyError, match="device-a"):
            await locks.acquire("device-a", timeout=0.2)
    finally:
        process.kill()
        process.wait()
    # After the other process is gone the lock is free again.
    handle = await locks.acquire("device-a", timeout=0.5)
    handle.release()


@pytest.mark.asyncio
async def test_waits_until_other_process_releases(tmp_path: Path) -> None:
    locks = DeviceLocks(tmp_path)
    process = hold_lock_in_other_process(locks.path_for("device-b"), 0.4)
    try:
        handle = await locks.acquire("device-b", timeout=5.0)
        handle.release()
    finally:
        process.wait(timeout=5)


@pytest.mark.asyncio
async def test_negative_timeout_rejected(tmp_path: Path) -> None:
    locks = DeviceLocks(tmp_path)
    with pytest.raises(ValueError, match="lock timeout"):
        await locks.acquire("device-c", timeout=-1)


def test_lock_path_is_sanitized(tmp_path: Path) -> None:
    locks = DeviceLocks(tmp_path)
    path = locks.path_for("../../etc/passwd")
    assert path.parent == tmp_path
    assert path.name == ".._.._etc_passwd.lock"
