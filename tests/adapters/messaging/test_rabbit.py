from dataclasses import dataclass
from unittest.mock import AsyncMock

import pytest
from faststream.rabbit import TestRabbitBroker

from app.adapters.messaging.rabbit import RabbitTransport
from app.adapters.messaging.transport import Delivery

URL = "amqp://app:app@localhost:1/"


@dataclass(frozen=True)
class Frame:
    """Stand-in for an aiormq confirmation frame."""

    name: str


async def test_subscribers_receive_messages_and_release_requeues() -> None:
    received: list[Delivery] = []

    async def handler(delivery: Delivery) -> None:
        received.append(delivery)
        await delivery.release()

    transport = RabbitTransport(URL, "events")
    transport.subscribe("app.test", handler)

    async with TestRabbitBroker(transport.broker, connect_only=False):
        # The test broker returns no confirmation frame, which counts as unconfirmed.
        with pytest.raises(ConnectionError):
            await transport.publish(b"not json", key="todo", message_id="m-1", headers={"x": "y"})

    (delivery,) = received
    assert delivery.body == b"not json"
    assert delivery.headers["x"] == "y"


@pytest.mark.parametrize(("frame", "confirmed"), [("Basic.Ack", True), ("Basic.Nack", False)])
async def test_publish_requires_a_broker_confirmation(frame: str, confirmed: bool) -> None:
    transport = RabbitTransport(URL, "events")
    transport.broker.declare_queue = AsyncMock()  # type: ignore[method-assign]
    publish = AsyncMock(return_value=Frame(frame))
    transport.broker.publish = publish  # type: ignore[method-assign]

    if confirmed:
        await transport.publish(b"{}", key="todo", message_id="m-1", headers={"x": "y"})
    else:
        with pytest.raises(ConnectionError):
            await transport.publish(b"{}", key="todo", message_id="m-1", headers={"x": "y"})

    transport.broker.declare_queue.assert_awaited_once_with(transport.queue)
    assert transport.queue.durable is True
    assert publish.await_args is not None
    assert publish.await_args.kwargs["mandatory"] is True
    assert publish.await_args.kwargs["persist"] is True
    assert publish.await_args.kwargs["message_id"] == "m-1"


async def test_ping_start_and_stop_delegate_to_the_broker() -> None:
    transport = RabbitTransport(URL, "events")
    transport.broker.ping = AsyncMock(return_value=False)  # type: ignore[method-assign]
    transport.broker.start = AsyncMock()  # type: ignore[method-assign]
    transport.broker.stop = AsyncMock()  # type: ignore[method-assign]

    with pytest.raises(ConnectionError):
        await transport.ping()
    transport.broker.ping = AsyncMock(return_value=True)  # type: ignore[method-assign]
    await transport.ping()
    await transport.start()
    await transport.stop()

    transport.broker.start.assert_awaited_once_with()
    transport.broker.stop.assert_awaited_once_with()
