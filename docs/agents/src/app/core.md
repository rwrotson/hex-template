# Core

- `src/app/core/` holds operational support (`configure_logging` takes an optional `stream`; the CLI logs to stderr). It imports no business, adapter or bootstrap code, and no FastAPI, Starlette or dishka (the HTTP middleware and problem details live in `src/app/adapters/inbound/http/`).
- `logging.py`: `configure_logging()` routes stdlib and structlog records to stdout as JSON or console output and adds OpenTelemetry trace and span IDs. Lifespan calls it, so tests restore logging state.
- `metrics.py`: Prometheus collectors (`app_*` names), including `app_dependency_available`, the outbox gauges `app_outbox_pending`, `app_outbox_failed`, `app_outbox_oldest_pending_seconds` and `app_outbox_publications_total` (relay), `app_events_consumed_total` (consumers), `app_jobs_total` (job name and outcome, exported by the Taskiq worker) and `observe_database_operation()` for database adapters. Labels use route templates and bounded operation names, never raw paths, IDs, or user data. Metrics are per process; the image runs one worker.
- `telemetry.py`: `configure_tracing()` installs an OTLP/HTTP tracer provider only when `APP_OTLP_ENDPOINT` is set; `app.bootstrap.http` instruments FastAPI and skips probe and metrics routes.
- Update `docs/observability.md` when changing log fields, metrics, or tracing behavior.
- Ruff `banned-api` allows `logging.basicConfig`, `structlog.configure` and `logging.getLogger` only in `logging.py`; elsewhere use `structlog.get_logger()`.
- Start lifespan-scoped tasks with `context=contextvars.Context()` so the request-bound `request_id` does not leak into their logs (see the architecture guide).
