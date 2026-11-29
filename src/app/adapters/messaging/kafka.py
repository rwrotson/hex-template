import asyncio
import logging
from collections.abc import Mapping
from typing import Final, final, override

from faststream import AckPolicy
from faststream.kafka import KafkaBroker, KafkaMessage

from app.adapters.messaging.transport import Delivery, DeliveryHandler, Transport

PING_TIMEOUT: Final[float] = 2.0


async def raw_body(message: KafkaMessage) -> bytes:
    """Hand the undecoded body to the handler, so a malformed one can be quarantined."""
    return message.body


@final
class KafkaTransport(Transport):
    """Kafka topic; publications wait for all in-sync replicas and are keyed for ordering."""

    def __init__(self, bootstrap_servers: str, topic: str) -> None:
        self.broker = KafkaBroker(bootstrap_servers, acks="all", log_level=logging.DEBUG)
        self.topic = topic

    @override
    async def start(self) -> None:
        """Connect the producer and start the consumers."""
        await self.broker.start()

    @override
    async def stop(self) -> None:
        """Stop the consumers and the producer."""
        await self.broker.stop()

    @override
    async def ping(self) -> None:
        """Describe the cluster."""
        async with asyncio.timeout(PING_TIMEOUT):
            if not await self.broker.ping(timeout=PING_TIMEOUT / 2):
                raise ConnectionError("Kafka did not answer")

    @override
    async def publish(
        self,
        payload: bytes,
        *,
        key: str,
        message_id: str,
        headers: Mapping[str, str],
    ) -> None:
        """Publish to the partition of `key`; the message ID travels in a header."""
        await self.broker.publish(
            payload,
            topic=self.topic,
            key=key.encode(),
            headers={**headers, "message-id": message_id},
        )

    @override
    def subscribe(self, group: str, handler: DeliveryHandler) -> None:
        """Consume the topic from the earliest uncommitted offset; offsets commit on ack."""

        async def receive(message: KafkaMessage) -> None:
            async def release() -> None:
                """Leave the offset uncommitted; the message is redelivered after a restart."""

            headers = {name: value for name, value in message.headers.items() if value is not None}
            await handler(Delivery(message.body, headers, message.ack, release))

        self.broker.subscriber(
            self.topic,
            group_id=group,
            auto_offset_reset="earliest",
            ack_policy=AckPolicy.MANUAL,
            decoder=raw_body,
        )(receive)
