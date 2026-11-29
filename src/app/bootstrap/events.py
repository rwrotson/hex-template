from collections.abc import AsyncIterator

from dishka import Provider, Scope, provide
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.messaging.transport import Transport
from app.adapters.outbound.sql.outbox import Outbox, SQLQuarantine
from app.bootstrap.readiness import DependencyCheck
from app.config import EventsSettings, Settings


def events_settings(settings: Settings) -> EventsSettings:
    """Return the events section, which this module is only used with."""
    if settings.events is None:
        raise RuntimeError("Event workers require APP_EVENTS__*")
    return settings.events


def make_transport(events: EventsSettings) -> Transport:
    """Create the configured broker transport without connecting; its driver loads on demand."""
    if events.transport == "rabbitmq":
        from app.adapters.messaging.rabbit import RabbitTransport  # noqa: PLC0415 - optional extra

        if events.rabbitmq_url is None:
            raise RuntimeError("APP_EVENTS__RABBITMQ_URL is required for the rabbitmq transport")
        return RabbitTransport(events.rabbitmq_url.get_secret_value(), events.destination)

    from app.adapters.messaging.kafka import KafkaTransport  # noqa: PLC0415 - optional extra

    return KafkaTransport(events.kafka_bootstrap_servers, events.destination)


class EventsProvider(Provider):
    """Broker transport, outbox and quarantine for event workers; the API never installs it."""

    @provide(scope=Scope.APP)
    async def transport(self, settings: Settings) -> AsyncIterator[Transport]:
        """Create the transport; the worker starts it and it stops when the container closes."""
        transport = make_transport(events_settings(settings))
        yield transport
        await transport.stop()

    @provide(scope=Scope.APP)
    def outbox(self, sessions: async_sessionmaker[AsyncSession], settings: Settings) -> Outbox:
        """Lease outbox rows for the relay."""
        return Outbox(sessions, max_attempts=events_settings(settings).publish_attempts)

    @provide(scope=Scope.APP)
    def quarantine(self, sessions: async_sessionmaker[AsyncSession]) -> SQLQuarantine:
        """Store messages that consumers cannot apply."""
        return SQLQuarantine(sessions)

    @provide(scope=Scope.APP)
    def events_check(self, transport: Transport) -> DependencyCheck:
        """Ping the broker; only workers check it, because API writes go to the outbox."""
        return DependencyCheck("events", transport.ping)
