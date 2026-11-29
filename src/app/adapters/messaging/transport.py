from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Protocol, final


@final
@dataclass(frozen=True, slots=True)
class Delivery:
    """A received message that must be acknowledged or released exactly once."""

    body: bytes
    headers: Mapping[str, str]
    ack: Callable[[], Awaitable[None]]
    # Leaves the message for redelivery; used when the consumer stops mid-handling.
    release: Callable[[], Awaitable[None]]


type DeliveryHandler = Callable[[Delivery], Awaitable[None]]


class Transport(Protocol):
    """A broker connection that publishes confirmed messages and runs subscriptions."""

    async def start(self) -> None:
        """Connect and start the registered subscriptions."""
        ...

    async def stop(self) -> None:
        """Stop the subscriptions and disconnect."""
        ...

    async def ping(self) -> None:
        """Raise unless the broker answers."""
        ...

    async def publish(
        self,
        payload: bytes,
        *,
        key: str,
        message_id: str,
        headers: Mapping[str, str],
    ) -> None:
        """Publish a message and return once the broker confirmed it."""
        ...

    def subscribe(self, group: str, handler: DeliveryHandler) -> None:
        """Register a handler that receives every message for a consumer group."""
        ...
