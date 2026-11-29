from collections.abc import AsyncIterator

from dishka import Provider, Scope, provide
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.outbound.sql.todos import SQLTodoUnitOfWork
from app.application.todos.ports import TodoUnitOfWork
from app.bootstrap.readiness import DependencyCheck, ReadinessChecks
from app.config import PostgresSettings, Settings

# Outbox rows are staged only when an events component is configured; none exists yet.
STAGE_EVENTS = False


def postgres_settings(settings: Settings) -> PostgresSettings:
    """Return the postgres section, which this provider is only installed with."""
    if settings.postgres is None:
        raise RuntimeError("PostgresProvider requires APP_POSTGRES__DSN")
    return settings.postgres


class PostgresProvider(Provider):
    """SQL engine, sessions and todo unit of work; replaces the in-memory todo adapters."""

    @provide(scope=Scope.APP)
    async def engine(self, settings: Settings) -> AsyncIterator[AsyncEngine]:
        """Create the pooled engine; no connection opens until the first query."""
        postgres = postgres_settings(settings)
        engine = create_async_engine(
            postgres.dsn.get_secret_value(),
            pool_size=postgres.pool_size,
            max_overflow=postgres.max_overflow,
            pool_timeout=postgres.pool_timeout,
            connect_args={"connect_timeout": postgres.connect_timeout},
        )
        yield engine
        await engine.dispose()

    @provide(scope=Scope.APP)
    def sessions(self, engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
        """Build sessions that keep loaded rows readable after commit."""
        return async_sessionmaker(engine, expire_on_commit=False)

    @provide(scope=Scope.REQUEST)
    async def session(
        self,
        sessions: async_sessionmaker[AsyncSession],
    ) -> AsyncIterator[AsyncSession]:
        """Open one session per request and close it afterwards."""
        async with sessions() as session:
            yield session

    @provide(scope=Scope.REQUEST)
    def todo_unit_of_work(self, session: AsyncSession) -> TodoUnitOfWork:
        """Run todo use cases in a SQL transaction."""
        return SQLTodoUnitOfWork(session, stage_events=STAGE_EVENTS)

    @provide(scope=Scope.APP)
    def readiness_checks(self, engine: AsyncEngine) -> ReadinessChecks:
        """Probe the migrated schema, so an unmigrated database reads as not ready."""

        async def probe() -> None:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1 FROM alembic_version"))

        return ReadinessChecks((DependencyCheck("postgres", probe),))
