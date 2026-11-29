from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.inbound.http.health import ReadinessProbe
from app.adapters.messaging.kafka import KafkaTransport
from app.adapters.messaging.rabbit import RabbitTransport
from app.adapters.messaging.transport import Transport
from app.adapters.outbound.sql.outbox import Outbox, SQLQuarantine
from app.application.todos.ports import TodoUnitOfWork
from app.bootstrap.events import EventsProvider, events_settings, make_transport
from app.bootstrap.ioc import make_container
from app.bootstrap.readiness import DependencyCheck
from app.config import EventsSettings, PostgresSettings, Settings
from app.domain.todos.model import Todo, TodoEvent
from tests.bootstrap.fakes import FakeEngine, FakeTransport, with_engine, with_transport

DSN = "postgresql+psycopg://app:secret@127.0.0.1:1/app"


def configured(events: EventsSettings | None = None) -> Settings:
    """Settings with PostgreSQL and, optionally, events; no server is reachable."""
    return Settings(
        environment="test",
        readiness_cache_ttl=0,
        postgres=PostgresSettings(dsn=SecretStr(DSN)),
        events=events,
    )


def test_transport_follows_the_settings() -> None:
    rabbit = EventsSettings(transport="rabbitmq", rabbitmq_url=SecretStr("amqp://a:b@host/"))

    assert isinstance(make_transport(EventsSettings()), KafkaTransport)
    assert isinstance(make_transport(rabbit), RabbitTransport)
    with pytest.raises(RuntimeError, match="RABBITMQ_URL"):
        make_transport(EventsSettings.model_construct(transport="rabbitmq", rabbitmq_url=None))


async def test_worker_components_and_the_broker_check() -> None:
    transport = FakeTransport()
    container = make_container(
        configured(EventsSettings()),
        EventsProvider(),
        with_engine(FakeEngine()),
        with_transport(transport),
    )

    assert isinstance(await container.get(Outbox), Outbox)
    assert isinstance(await container.get(SQLQuarantine), SQLQuarantine)
    checks = await container.get(list[DependencyCheck])
    status = await (await container.get(ReadinessProbe)).status()

    assert {check.name for check in checks} == {"postgres", "events"}
    assert status == {"postgres": "ok", "events": "ok"}
    await container.close()


async def test_the_api_does_not_check_the_broker() -> None:
    container = make_container(configured(EventsSettings()), with_engine(FakeEngine()))

    assert await (await container.get(ReadinessProbe)).status() == {"postgres": "ok"}
    await container.close()


async def test_the_real_transport_is_created_without_connecting() -> None:
    container = make_container(configured(EventsSettings()), EventsProvider())

    assert isinstance(await container.get(Transport), KafkaTransport)
    await container.close()


@pytest.mark.parametrize(("events", "staged"), [(EventsSettings(), 1), (None, 0)])
async def test_events_are_staged_only_with_an_events_component(
    events: EventsSettings | None,
    staged: int,
) -> None:
    container = make_container(configured(events))

    async with container() as request:
        unit_of_work = await request.get(TodoUnitOfWork)
        session = await request.get(AsyncSession)
        todo = Todo.create(uuid4(), "Todo", None, datetime.now(UTC))
        await unit_of_work.add_event(TodoEvent.of(todo, "todo.created"))
        assert len(session.new) == staged
    await container.close()


def test_workers_require_the_events_section() -> None:
    with pytest.raises(RuntimeError, match="APP_EVENTS"):
        events_settings(Settings(environment="test"))
