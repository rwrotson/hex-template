from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from importlib.metadata import version
from typing import Final

import structlog
from dishka.integrations.starlette import ContainerMiddleware
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.routing import APIRoute
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.adapters.inbound.http.errors import register_error_handlers
from app.adapters.inbound.http.health import router as health_router
from app.adapters.inbound.http.middleware import RequestMiddleware
from app.adapters.inbound.http.todos.history import router as todo_history_router
from app.adapters.inbound.http.todos.rest import router as todos_router
from app.adapters.inbound.http.todos.summaries import router as todo_summaries_router
from app.bootstrap.ioc import api_providers, history_enabled, make_container
from app.config import Settings, load_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_tracing

DISTRIBUTION: Final[str] = "hex-app"
UNTRACED_URLS: Final[str] = "/live,/ready,/metrics"


def operation_id(route: APIRoute) -> str:
    """Generate stable OpenAPI operation IDs such as `todos-create`."""
    return f"{route.tags[0]}-{route.name}" if route.tags else route.name


def graphql_router(config: Settings) -> APIRouter:
    """Build the GraphQL router; the extra is imported only when GraphQL is enabled."""
    from app.adapters.inbound.http.graphql import graphql_router as build  # noqa: PLC0415
    from app.adapters.inbound.http.todos.graphql import (  # noqa: PLC0415
        TodoHistoryQuery,
        TodoMutation,
        TodoQuery,
    )

    queries: list[type] = [TodoQuery]
    if history_enabled(config):
        queries.append(TodoHistoryQuery)
    return build(
        queries,
        [TodoMutation],
        max_depth=config.graphql.max_depth,
        graphiql=config.resolved_docs_enabled,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application whose dependency container lives for one lifespan."""
    config = settings if settings is not None else load_settings()
    docs = config.resolved_docs_enabled

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configure_logging(config.log_level, config.resolved_log_format)
        try:
            async with AsyncExitStack() as cleanup:
                if tracer_provider is not None:
                    cleanup.callback(tracer_provider.shutdown)
                container = make_container(config, *api_providers(config))
                cleanup.push_async_callback(container.close)
                # dishka's ContainerMiddleware opens each request scope from this container.
                application.state.dishka_container = container
                structlog.get_logger().info("application_started", environment=config.environment)
                yield
        finally:
            structlog.get_logger().info("application_stopped")

    application = FastAPI(
        title=config.name,
        version=version(DISTRIBUTION),
        lifespan=lifespan,
        generate_unique_id_function=operation_id,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )

    application.add_middleware(ContainerMiddleware)
    allowed_hosts = sorted(set(config.allowed_hosts) | {"localhost", "127.0.0.1"})
    application.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=config.cors_allow_credentials,
        allow_methods=["*"],
        allow_headers=config.cors_allow_headers,
        expose_headers=["X-Request-ID"],
    )
    application.add_middleware(GZipMiddleware, minimum_size=1000)
    application.add_middleware(RequestMiddleware)

    register_error_handlers(application)
    application.include_router(health_router)
    application.include_router(todos_router)
    application.include_router(todo_summaries_router)
    if history_enabled(config):
        application.include_router(todo_history_router)

    if config.graphql.enabled:
        application.include_router(graphql_router(config), prefix="/graphql")

    tracer_provider = configure_tracing(config.otlp_endpoint, config.name)
    if tracer_provider is not None:
        FastAPIInstrumentor.instrument_app(
            application,
            tracer_provider=tracer_provider,
            excluded_urls=UNTRACED_URLS,
        )
    return application
