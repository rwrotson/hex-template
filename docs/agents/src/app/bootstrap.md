# Bootstrap

- `src/app/bootstrap/` is the composition root and the only platform package that may import feature modules.
- `ioc.py`: dishka providers. `PlatformProvider` provides `Settings` from context, the `Authenticator` selected by `settings.auth`, and the `ReadinessProbe`. `MemoryTodosProvider` provides the in-memory todo adapters, `TodosProvider` the use cases (request scope). `make_container(settings, *extra)` assembles them; later providers override earlier ones.
- Choose adapters from settings inside providers. A component's provider imports its driver; keep such imports out of `app.bootstrap.http` so importing it loads no optional driver (`tests/test_package.py`).
- `readiness.py`: `Readiness` runs named `DependencyCheck`s concurrently with `APP_READINESS_TIMEOUT`, caches the result for `APP_READINESS_CACHE_TTL`, and sets `app_dependency_available`; `close()` removes its series.
- `http.py`: `create_app()` (run with `uvicorn app.bootstrap.http:create_app --factory`). Each lifespan configures logging, creates a container and stores it as `app.state.dishka_container` for dishka's `ContainerMiddleware`, and closes it on shutdown, including after a failed startup. It installs middleware, error handlers, routers, and FastAPI tracing when `APP_OTLP_ENDPOINT` is set. `DISTRIBUTION` names the package for the OpenAPI version.
- Test providers and the factory in `tests/bootstrap/`.
