# Tests

- `tests/` mirrors the layers: `domain/`, `application/`, `adapters/inbound/http/`, `adapters/outbound/memory/`, `bootstrap/`, `config/`, `core/`, plus `contracts/`. `test_architecture.py` checks feature and layer purity with grimp, `test_package.py` import side effects, `test_agent_docs.py` guide references.
- Tests run in parallel (pytest-xdist) and in random order (pytest-randomly); warnings are errors and each test has a 30-second timeout. `poe test` enforces 95% branch coverage. Reproduce an order-dependent failure serially with `uv run pytest -n 0 -p randomly --randomly-seed=<seed>`, using the seed pytest prints; under xdist the seed alone does not reproduce the order.
- Shared fakes live in `tests/fakes.py` and shared fixtures in `tests/conftest.py`. Autouse fixtures remove `APP_*` variables, run each test in a temporary working directory (so a local `.env` is not read), and restore logging and structlog configuration.
- Use `app`, `client`, and `settings` for HTTP tests with the default fail-closed authentication; `local_client` and `local_settings` run with `APP_AUTH__DISABLED`. Replace a component by passing an extra dishka provider to `make_container()` (see `tests/adapters/inbound/http/test_auth.py`).
- `tests/test_package.py` imports `app` and `app.bootstrap.http` in fresh interpreters and checks that import reads no `.env`, configures no logging, and loads no optional driver (`OPTIONAL_DRIVERS`); a further test imports every module found by `pkgutil.walk_packages` and runs the same checks except the driver one. A test requires a `description` on every setting.
- Behaviour that every port adapter must share belongs in `tests/contracts/`. Contract classes (`TodoUnitOfWorkContract`) are subclassed per adapter with a `unit_of_work_factory` fixture whose instances share storage.
- Use case tests run on the in-memory adapters, without FastAPI. Test the HTTP mapping separately.
- Tests never use the network: pytest-socket disables sockets (Unix sockets stay allowed for xdist).
- When tests need an external program, check for it once in `pytest_configure` and raise `pytest.UsageError` with one clear message.
- For endpoint changes, test status codes, response schemas, problem details (`code`), authentication (401 without credentials, 403 without the scope), and behavior when an optional component is absent.
- Test functions and fixtures need type annotations (mypy strict covers `tests/`) but no docstrings.
- Wait on events, conditions, or fake clocks instead of fixed `sleep` calls.
- Run a focused file or `-k` selection before the full suite.
