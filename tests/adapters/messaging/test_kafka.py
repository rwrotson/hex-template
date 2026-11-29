from unittest.mock import AsyncMock

import pytest
from faststream.kafka import TestKafkaBroker

from app.adapters.messaging.kafka import KafkaTransport
from app.adapters.messaging.transport import Delivery


async def test_published_messages_reach_subscribers_with_headers() -> None:
    received: list[Delivery] = []

    async def handler(delivery: Delivery) -> None:
        received.append(delivery)
        await delivery.release()
        await delivery.ack()

    transport = KafkaTransport("localhost:1", "events")
    transport.subscribe("app.test", handler)

    async with TestKafkaBroker(transport.broker, connect_only=False):
        await transport.publish(
            b"not json",
            key="todo",
            message_id="m-1",
            headers={"x": "y", "content-type": "application/json"},
        )

    (delivery,) = received
    assert delivery.body == b"not json"
    assert delivery.headers["x"] == "y"
    assert delivery.headers["message-id"] == "m-1"


async def test_publish_is_keyed_and_waits_for_the_topic() -> None:
    transport = KafkaTransport("localhost:1", "events")
    publish = AsyncMock()
    transport.broker.publish = publish  # type: ignore[method-assign]

    await transport.publish(b"{}", key="todo", message_id="m-1", headers={})

    publish.assert_awaited_once_with(
        b"{}",
        topic="events",
        key=b"todo",
        headers={"message-id": "m-1"},
    )


async def test_ping_fails_when_the_cluster_does_not_answer() -> None:
    transport = KafkaTransport("localhost:1", "events")
    transport.broker.ping = AsyncMock(return_value=False)  # type: ignore[method-assign]

    with pytest.raises(ConnectionError):
        await transport.ping()

    transport.broker.ping = AsyncMock(return_value=True)  # type: ignore[method-assign]
    await transport.ping()


async def test_start_and_stop_delegate_to_the_broker() -> None:
    transport = KafkaTransport("localhost:1", "events")
    transport.broker.start = AsyncMock()  # type: ignore[method-assign]
    transport.broker.stop = AsyncMock()  # type: ignore[method-assign]

    await transport.start()
    await transport.stop()

    transport.broker.start.assert_awaited_once_with()
    transport.broker.stop.assert_awaited_once_with()
