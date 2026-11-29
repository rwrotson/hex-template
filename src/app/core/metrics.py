import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS: Final[Counter] = Counter(
    "app_http_requests_total",
    "HTTP requests by method, route and status",
    ["method", "route", "status"],
)
HTTP_DURATION: Final[Histogram] = Histogram(
    "app_http_request_duration_seconds",
    "HTTP request duration by method and route",
    ["method", "route"],
)
HTTP_IN_PROGRESS: Final[Gauge] = Gauge(
    "app_http_requests_in_progress",
    "HTTP requests currently being handled",
)
DEPENDENCY_AVAILABLE: Final[Gauge] = Gauge(
    "app_dependency_available",
    "Whether a configured dependency passed its latest readiness check",
    ["dependency"],
)
DATABASE_OPERATIONS: Final[Counter] = Counter(
    "app_database_operations_total",
    "Database operations by backend, operation and result",
    ["backend", "operation", "result"],
)
DATABASE_DURATION: Final[Histogram] = Histogram(
    "app_database_operation_duration_seconds",
    "Database operation duration by backend and operation",
    ["backend", "operation"],
)
JOBS: Final[Counter] = Counter(
    "app_jobs_total",
    "Background job executions by job name and outcome",
    ["job", "status"],
)
OUTBOX_PENDING: Final[Gauge] = Gauge(
    "app_outbox_pending",
    "Outbox events waiting for delivery, sampled by the relay",
)
OUTBOX_FAILED: Final[Gauge] = Gauge(
    "app_outbox_failed",
    "Outbox events that exhausted their publication attempts, sampled by the relay",
)
OUTBOX_OLDEST_AGE: Final[Gauge] = Gauge(
    "app_outbox_oldest_pending_seconds",
    "Age of the oldest pending outbox event, sampled by the relay",
)
OUTBOX_PUBLICATIONS: Final[Counter] = Counter(
    "app_outbox_publications_total",
    "Outbox publication attempts by resulting state: delivered, pending (retry) or failed",
    ["status"],
)
EVENTS_CONSUMED: Final[Counter] = Counter(
    "app_events_consumed_total",
    "Consumed events by consumer and outcome: processed, quarantined or released",
    ["consumer", "status"],
)


@asynccontextmanager
async def observe_database_operation(backend: str, operation: str) -> AsyncIterator[None]:
    """Record an operation's duration and success or failure."""
    started = time.perf_counter()
    result = "ok"
    try:
        yield
    except Exception:
        result = "error"
        raise
    finally:
        DATABASE_OPERATIONS.labels(backend=backend, operation=operation, result=result).inc()
        DATABASE_DURATION.labels(backend=backend, operation=operation).observe(
            time.perf_counter() - started
        )
