"""Local-only transports for the single and multi-channel test suites."""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncssh
import pytest

from device_studio.core.models import Device, Resource

SSH_KEY_VAR = "DEVICE_STUDIO_SSH_KEY_TEST"
SSH_RAW = b"boot: \xff\r\nKernel panic - test only\nlast fragment"


@pytest.fixture
async def endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Device]:
    server_key = asyncssh.generate_private_key("ssh-ed25519")
    identity = asyncssh.generate_private_key("ssh-ed25519")
    key_file = tmp_path / "identity"
    identity.write_private_key(key_file)
    monkeypatch.setenv(SSH_KEY_VAR, str(key_file))
    root = tmp_path / "sftp"
    root.mkdir()

    class Server(asyncssh.SSHServer):
        def public_key_auth_supported(self) -> bool:
            return True

        def validate_public_key(self, username: str, key: asyncssh.SSHKey) -> bool:
            return username == "tester" and key == identity.convert_to_public()

    async def respond(process: asyncssh.SSHServerProcess[bytes]) -> None:
        if process.command == "status":
            process.stdout.write(b"ready\n")
            process.stderr.write(b"warning\n")
            process.exit(7)
        elif process.command == "drop":
            process.stdout.write(b"message before disconnect\n")
            await asyncio.sleep(0.04)
            process.channel.get_connection().abort()
        elif process.command == "slow":
            await process.wait_closed()
        elif process.command in ("logs", "short"):
            process.stdout.write(SSH_RAW[:12])
            await asyncio.sleep(0.015)
            process.stdout.write(SSH_RAW[12:])
            if process.command == "short":
                process.exit(3)
            else:
                await process.wait_closed()
        else:
            process.exit(127)

    async with asyncssh.listen(
        "127.0.0.1",
        0,
        server_factory=Server,
        server_host_keys=[server_key],
        process_factory=respond,
        encoding=None,
        sftp_factory=lambda channel: asyncssh.SFTPServer(channel, chroot=os.fsencode(root)),
    ) as listener:
        port = listener.get_port()
        known = tmp_path / "known_hosts"
        known.write_bytes(f"[127.0.0.1]:{port} ".encode() + server_key.export_public_key())
        yield Device(
            id="local-ssh",
            name="local",
            device_type="ssh",
            profile="test",
            capabilities=["logs.collect", "shell.execute"],
            resources=[
                Resource(
                    id="main",
                    type="ssh",
                    config={
                        "host": "127.0.0.1",
                        "port": port,
                        "username": "tester",
                        "credential_ref": "env:" + SSH_KEY_VAR,
                        "known_hosts": str(known),
                        "allowed_commands": ["status", "slow"],
                        "log_command": "logs",
                    },
                )
            ],
        )


@pytest.fixture
def terminal() -> Iterator[tuple[int, str]]:
    if os.name != "posix":
        pytest.skip("pseudo-terminal requires POSIX")
    master, slave = os.openpty()
    try:
        yield master, os.ttyname(slave)
    finally:
        os.close(slave)
        os.close(master)
