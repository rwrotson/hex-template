from collections.abc import AsyncIterator
from uuid import UUID

from dishka import (
    AsyncContainer,
    Provider,
    Scope,
    collect,
    from_context,
    make_async_container,
    provide,
)

from app.adapters.inbound.http.auth import Authenticator, LocalAuthenticator, RejectingAuthenticator
from app.adapters.inbound.http.health import ReadinessProbe
from app.adapters.outbound.memory.cache import NullCache
from app.adapters.outbound.memory.jobs import InlineJobs
from app.adapters.outbound.memory.todos import MemoryTodoStore, MemoryTodoUnitOfWork
from app.application.ports import JsonValue
from app.application.todos.ports import TodoCache, TodoSummaryJobs, TodoUnitOfWork
from app.application.todos.use_cases import (
    BuildSummary,
    CompleteTodo,
    CreateTodo,
    GetSummary,
    GetTodo,
    ListTodos,
    RequestSummary,
)
from app.bootstrap.readiness import DependencyCheck, Readiness
from app.config import Settings
from app.domain.todos.model import Todo


class PlatformProvider(Provider):
    """Settings, authentication and readiness shared by every feature."""

    settings = from_context(Settings, scope=Scope.APP)

    @provide(scope=Scope.APP)
    def authenticator(self, settings: Settings) -> Authenticator:
        """Grant a local principal when auth is disabled; otherwise fail closed."""
        if settings.auth.disabled:
            return LocalAuthenticator()
        return RejectingAuthenticator()

    # Every component provider contributes its `DependencyCheck`s; the defaults have none.
    checks = collect(DependencyCheck, scope=Scope.APP)

    @provide(scope=Scope.APP, provides=ReadinessProbe)
    async def readiness(
        self,
        settings: Settings,
        checks: list[DependencyCheck],
    ) -> AsyncIterator[Readiness]:
        """Check the configured dependencies; the in-memory defaults have none."""
        readiness = Readiness(
            checks,
            timeout=settings.readiness_timeout,
            cache_ttl=settings.readiness_cache_ttl,
        )
        yield readiness
        readiness.close()


class MemoryTodosProvider(Provider):
    """In-process todo storage, cache and jobs used when no backend is configured."""

    store = provide(MemoryTodoStore, scope=Scope.APP)
    unit_of_work = provide(MemoryTodoUnitOfWork, scope=Scope.REQUEST, provides=TodoUnitOfWork)

    @provide(scope=Scope.APP)
    def cache(self) -> TodoCache:
        """Disable caching."""
        return NullCache[UUID, Todo]()

    @provide(scope=Scope.APP)
    def summary_jobs(self, container: AsyncContainer) -> TodoSummaryJobs:
        """Build summaries inline, each in its own request scope."""

        async def build_summary() -> JsonValue:
            async with container() as request:
                use_case = await request.get(BuildSummary)
                return await use_case()

        return InlineJobs(build_summary)


class TodosProvider(Provider):
    """Todo use cases, resolved per request."""

    scope = Scope.REQUEST

    create = provide(CreateTodo)
    complete = provide(CompleteTodo)
    get = provide(GetTodo)
    list = provide(ListTodos)
    build_summary = provide(BuildSummary)
    request_summary = provide(RequestSummary)
    get_summary = provide(GetSummary)


def history_enabled(settings: Settings) -> bool:
    """Report whether the todo history runs: it needs MongoDB and the events that feed it."""
    return settings.mongodb is not None and settings.events is not None


def api_providers(settings: Settings) -> list[Provider]:
    """Return the providers only the HTTP API needs: the JWT verifier when it is configured."""
    if not settings.auth.jwt_configured:
        return []
    from app.bootstrap.auth import JWTProvider  # noqa: PLC0415 - lazy optional driver

    return [JWTProvider()]


def make_container(settings: Settings, *extra: Provider) -> AsyncContainer:
    """Assemble the providers for `settings`; `extra` providers override earlier ones."""
    components: list[Provider] = []
    if settings.postgres is not None:
        from app.bootstrap.postgres import PostgresProvider  # noqa: PLC0415 - lazy optional driver

        components.append(PostgresProvider())
    if settings.redis is not None:
        from app.bootstrap.redis import RedisProvider  # noqa: PLC0415 - lazy optional driver

        components.append(RedisProvider())
    if settings.jobs is not None:
        from app.bootstrap.taskiq import JobsProvider  # noqa: PLC0415 - lazy optional driver

        components.append(JobsProvider())
    if history_enabled(settings):
        from app.bootstrap.mongodb import MongoProvider  # noqa: PLC0415 - lazy optional driver

        components.append(MongoProvider())

    return make_async_container(
        PlatformProvider(),
        MemoryTodosProvider(),
        TodosProvider(),
        *components,
        *extra,
        context={Settings: settings},
    )
