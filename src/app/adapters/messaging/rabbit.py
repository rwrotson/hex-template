import asyncio
import logging
from collections.abc import Mapping
from typing import Final, final, override

from faststream import AckPolicy
from faststream.rabbit import Channel, RabbitBroker, RabbitMessage, RabbitQueue

from app.adapters.messaging.transport import Delivery, DeliveryHandler, Transport

PING_TIMEOUT: Final[float] = 2.0
CONFIRMED: Final[str] = "Basic.Ack"


async def raw_body(message: RabbitMessage) -> bytes:
    """Hand the undecoded body to the handler, so a malformed one can be quarantined."""
    return message.body


@final
class RabbitTransport(Transport):
    """Durable RabbitMQ queue; publications are persistent, mandatory and confirmed."""

    def __init__(self, url: str, queue: str) -> None:
        # Publisher confirms make `publish` wait for the broker; unroutable messages raise.
        channel = Channel(publisher_confirms=True, on_return_raises=True)
        self.broker = RabbitBroker(url, default_channel=channel, log_level=logging.DEBUG)
        self.queue = RabbitQueue(queue, durable=True)

    @override
    async def start(self) -> None:
        """Connect and start the consumers."""
        await self.broker.start()

    @override
    async def stop(self) -> None:
        """Stop the consumers and close the connection."""
        await self.broker.stop()

    @override
    async def ping(self) -> None:
        """Check the connection."""
        async with asyncio.timeout(PING_TIMEOUT):
            if not await self.broker.ping(timeout=PING_TIMEOUT / 2):
                raise ConnectionError("RabbitMQ did not answer")

    @override
    async def publish(
        self,
        payload: bytes,
        *,
        key: str,
        message_id: str,
        headers: Mapping[str, str],
    ) -> None:
        """Declare the queue and publish a persistent message; RabbitMQ has no keys."""
        await self.broker.declare_queue(self.queue)
        confirmation = await self.broker.publish(
            payload,
            queue=self.queue,
            message_id=message_id,
            mandatory=True,
            persist=True,
            content_type="application/json",
            headers=dict(headers),
        )
        # aiormq returns its confirmation frame; anything but Basic.Ack is a rejection.
        if getattr(confirmation, "name", None) != CONFIRMED:
            raise ConnectionError("RabbitMQ did not confirm the message")

    @override
    def subscribe(self, group: str, handler: DeliveryHandler) -> None:
        """Consume the queue; every consumer group shares it, so run one consumer kind per queue."""

        async def receive(message: RabbitMessage) -> None:
            async def release() -> None:
                await message.nack(requeue=True)

            headers = {name: str(value) for name, value in message.headers.items()}
            await handler(Delivery(message.body, headers, message.ack, release))

        self.broker.subscriber(self.queue, ack_policy=AckPolicy.MANUAL, decoder=raw_body)(receive)
