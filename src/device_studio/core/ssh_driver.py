"""AsyncSSH transport for explicitly configured and authorized endpoints."""

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from pathlib import Path, PurePosixPath
from typing import Annotated, Self

import asyncssh
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .driver import CapabilityNotSupported, Driver, DriverError, ExecResult
from .models import Device

_BLOCK = 16 * 1024
_SingleLine = Annotated[str, Field(min_length=1, pattern=r"^[^\r\n\x00]+$")]


class SSHConfig(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, hide_input_in_errors=True, allow_inf_nan=False
    )

    host: _SingleLine
    port: int = Field(default=22, ge=1, le=65535)
    username: _SingleLine
    known_hosts: _SingleLine
    credential_ref: str = Field(pattern=r"^env:DEVICE_STUDIO_SSH_KEY_[A-Z0-9_]+$")
    connect_timeout: float = Field(default=5.0, gt=0)
    command_timeout: float = Field(default=10.0, gt=0)
    allowed_commands: list[_SingleLine] = Field(default_factory=list)
    log_command: _SingleLine | None = None
    sftp_log_path: _SingleLine | None = None

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        if not self.host.strip() or not self.username.strip():
            raise ValueError("host and username cannot be blank")
        if not Path(self.known_hosts).is_absolute():
            raise ValueError("known_hosts must be an absolute file path")
        if self.log_command and self.sftp_log_path:
            raise ValueError("select only one SSH log source")
        if self.sftp_log_path:
            path = PurePosixPath(self.sftp_log_path)
            if not path.is_absolute() or ".." in path.parts or not path.name:
                raise ValueError("sftp_log_path must be an absolute file path without '..'")
        if any(not cmd.strip() for cmd in self.allowed_commands) or (
            self.log_command is not None and not self.log_command.strip()
        ):
            raise ValueError("SSH commands cannot be blank")
        return self

    @classmethod
    def for_device(cls, device: Device) -> Self:
        resource = device.resource("ssh")
        if resource is None or len(device.resources) != 1:
            raise ValueError("ssh requires exactly one SSH resource")
        config = cls.model_validate(resource.config)
        capabilities = set(device.capabilities)
        if capabilities - {"logs.collect", "shell.execute"}:
            raise ValueError("unsupported SSH capability")
        if ("logs.collect" in capabilities) != bool(config.log_command or config.sftp_log_path):
            raise ValueError("logs.collect requires exactly one configured SSH log source")
        if ("shell.execute" in capabilities) != bool(config.allowed_commands):
            raise ValueError("shell.execute requires an explicit allowed_commands list")
        return config


def _load_identity(config: SSHConfig) -> tuple[asyncssh.SSHKey, asyncssh.SSHKnownHosts]:
    key_path = Path(os.environ.get(config.credential_ref.removeprefix("env:"), ""))
    if not key_path.is_absolute():
        raise DriverError("SSH credential reference must resolve to an absolute key file path")
    try:
        trusted = asyncssh.read_known_hosts(config.known_hosts)
    except (OSError, ValueError):
        raise DriverError("cannot read SSH known_hosts") from None
    try:
        key = asyncssh.read_private_key(key_path)
    except (OSError, ValueError):
        raise DriverError("cannot load the referenced SSH identity") from None
    return key, trusted


def _text(value: str | bytes | None) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value or ""


class SSHDriver(Driver):
    def __init__(self, device: Device) -> None:
        super().__init__(device)
        self.config = SSHConfig.for_device(device)
        self._connection: asyncssh.SSHClientConnection | None = None

    async def connect(self) -> None:
        if self._connection is not None:
            raise DriverError("SSH already connected")
        cfg = self.config
        try:
            async with asyncio.timeout(cfg.connect_timeout):
                key, trusted = await asyncio.to_thread(_load_identity, cfg)
                self._connection = await asyncssh.connect(
                    cfg.host,
                    cfg.port,
                    username=cfg.username,
                    config=None,
                    known_hosts=trusted,
                    client_keys=[key],
                    agent_path=None,
                    preferred_auth="publickey",
                    agent_forwarding=False,
                )
        except asyncssh.HostKeyNotVerifiable:
            raise DriverError("SSH host key verification failed") from None
        except asyncssh.PermissionDenied:
            raise DriverError("SSH public key authentication failed") from None
        except TimeoutError:
            raise DriverError("SSH connection timed out") from None
        except (asyncssh.Error, OSError, ValueError) as exc:
            raise DriverError(f"SSH connection failed ({type(exc).__name__})") from None

    async def disconnect(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            connection.close()
            await connection.wait_closed()

    async def health_check(self) -> bool:
        return self._connection is not None and not self._connection.is_closed()

    def _connected(self) -> asyncssh.SSHClientConnection:
        if self._connection is None or self._connection.is_closed():
            raise DriverError("SSH is not connected")
        return self._connection

    def check_command(self, command: str) -> None:
        if (
            "shell.execute" not in self.device.capabilities
            or command not in self.config.allowed_commands
        ):
            raise CapabilityNotSupported("SSH command is not in the device allowlist")

    async def exec_command(self, command: str) -> ExecResult:
        self.check_command(command)
        connection = self._connected()
        try:
            async with asyncio.timeout(self.config.command_timeout):
                process: asyncssh.SSHClientProcess[bytes] = await connection.create_process(
                    command, encoding=None, stdin=asyncssh.DEVNULL
                )
                try:
                    result = await process.wait()
                finally:
                    process.close()
        except TimeoutError:
            raise DriverError("SSH command timed out; remote state is unknown") from None
        except (asyncssh.Error, OSError) as exc:
            raise DriverError(f"SSH command failed ({type(exc).__name__})") from None
        if result.exit_status is None or result.exit_status < 0:
            raise DriverError("SSH command ended without an exit code")
        return ExecResult(
            command=command,
            stdout=_text(result.stdout),
            stderr=_text(result.stderr),
            exit_code=result.exit_status,
        )

    async def stream_ssh(self) -> AsyncGenerator[bytes, None]:
        if "logs.collect" not in self.device.capabilities:
            raise CapabilityNotSupported("SSH log collection is disabled")
        connection = self._connected()
        try:
            if self.config.sftp_log_path:
                resources = AsyncExitStack()
                try:
                    async with asyncio.timeout(self.config.command_timeout):
                        sftp = await resources.enter_async_context(connection.start_sftp_client())
                        remote = await resources.enter_async_context(
                            sftp.open(self.config.sftp_log_path, "rb", encoding=None)
                        )
                    while True:
                        async with asyncio.timeout(self.config.command_timeout):
                            data = await remote.read(_BLOCK)
                        if not isinstance(data, bytes):
                            raise DriverError("SFTP did not return binary data")
                        if data:
                            yield data
                        else:
                            await asyncio.sleep(0.1)
                finally:
                    async with asyncio.timeout(self.config.command_timeout):
                        await resources.aclose()
            else:
                async with asyncio.timeout(self.config.command_timeout):
                    process: asyncssh.SSHClientProcess[bytes] = await connection.create_process(
                        self.config.log_command,
                        encoding=None,
                        stdin=asyncssh.DEVNULL,
                        stderr=asyncssh.STDOUT,
                    )
                try:
                    while chunk := await process.stdout.read(_BLOCK):
                        yield chunk
                    async with asyncio.timeout(self.config.command_timeout):
                        await process.wait_closed()
                    if process.exit_status != 0:
                        raise DriverError(
                            f"SSH log command ended with status {process.exit_status}"
                        )
                finally:
                    process.close()
        except TimeoutError:
            raise DriverError("SSH log operation timed out") from None
        except (asyncssh.Error, OSError) as exc:
            raise DriverError(f"SSH log stream failed ({type(exc).__name__})") from None
