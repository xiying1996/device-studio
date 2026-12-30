"""In-process event bus with failure-isolated subscribers."""

import asyncio
from collections.abc import Awaitable, Callable

from device_studio.core.models import DeviceEvent

EventHandler = Callable[[DeviceEvent], Awaitable[None]]


class EventBus:
    """Publishes events to asynchronous subscribers.

    One broken subscriber must not stop the others, so handler failures are
    recorded and logged rather than raised into the publisher.
    """

    def __init__(self) -> None:
        self._handlers: list[EventHandler] = []
        self.errors: list[tuple[str, str]] = []

    def subscribe(self, handler: EventHandler) -> None:
        self._handlers.append(handler)

    @property
    def subscribers(self) -> int:
        return len(self._handlers)

    async def publish(self, event: DeviceEvent) -> None:
        for handler in self._handlers:
            try:
                await handler(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - subscriber isolation is the point
                self.errors.append((getattr(handler, "__qualname__", repr(handler)), str(exc)))
