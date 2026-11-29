# Dependencies

- Put runtime imports in `[project].dependencies` (FastAPI, Pydantic, dishka, structlog, Prometheus, OpenTelemetry), drivers of optional components in their own extra, development tools in the `dev` group, and documentation tools in the `docs` group. Extras: `postgres` (SQLAlchemy asyncio, psycopg binary, Alembic), `redis` (redis, taskiq, taskiq-redis) `rabbitmq` (faststream[rabbit], taskiq-aio-pika), `kafka` (faststream[kafka]; aiokafka 0.15 ships cp314 wheels) and `mongodb` (pymongo). The CI `lowest` job installs every extra, and `uv sync --all-extras` includes them. `faststream`, `aiokafka`, `aio_pika`, `pymongo` and `bson` are forbidden in the domain and application contracts.
- Change dependencies through uv (`uv add`, `uv remove`) so `pyproject.toml` and `uv.lock` change together. Verify the lock with `uv sync --locked --all-extras --all-groups`.
- Raise a direct dependency's lower bound when code needs a newer API. Verify new or upgraded dependencies against their declared lower bounds and the CI `lowest` job; the locked environment alone does not check them.
- A new optional component needs its own extra; a configured component requires its extra, and the base install stays usable without any of them.
- Do not import packages that are installed only as transitive dependencies. The "Transitive dependencies are not imported directly" contract enforces this; add a package's import name there when a new transitive dependency appears in `uv.lock`.
- Security floors for transitive dependencies go in `[tool.uv] constraint-dependencies`.
- Use the project environment for tools. Do not install packages manually into `.venv` or treat local installations as declared dependencies.
- `[tool.mypy] files` lists only existing directories (mypy fails on a missing path).
- The uv build backend loads `app` from `src/` (`[tool.uv.build-backend]`, `module-name = "app"`, `module-root = "src"`). `src/app/py.typed` marks the package as typed (PEP 561). See the [build backend notes](../notes.md#build-backend).
- Versioning: `uv run cz bump` bumps the version, updates `CHANGELOG.md`, and tags; `uv run cz changelog` updates the changelog only. See [Commitizen & Versioning](../notes.md#commitizen--versioning).
- `poe audit` exports all locked groups and extras to `requirements-audit.txt` (untracked) and runs pip-audit on it; raise `constraint-dependencies` floors only as the audit requires.
