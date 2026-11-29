from collections.abc import AsyncIterator
from uuid import UUID

from dishka import AsyncContainer, Provider, Scope, from_context, make_async_container, provide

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
from app.bootstrap.readiness import Readiness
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

    @provide(scope=Scope.APP, provides=ReadinessProbe)
    async def readiness(self, settings: Settings) -> AsyncIterator[Readiness]:
        """Check the configured dependencies; the in-memory defaults have none."""
        readiness = Readiness(
            (),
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


def make_container(settings: Settings, *extra: Provider) -> AsyncContainer:
    """Assemble the providers for `settings`; `extra` providers override earlier ones."""
    return make_async_container(
        PlatformProvider(),
        MemoryTodosProvider(),
        TodosProvider(),
        *extra,
        context={Settings: settings},
    )
