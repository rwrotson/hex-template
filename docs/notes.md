# Notes

## Build Backend

`uv_build` loads the `app` package from `src/`:

```toml
[tool.uv.build-backend]
module-name = "app"
module-root = "src"
```

The wheel includes `py.typed`, so type checkers use the package's inline annotations.

## structlog Integration

`app.core.logging.configure_logging()` connects [structlog](https://www.structlog.org/) to stdlib logging through `ProcessorFormatter`:

- Application and library modules use stdlib loggers or structlog; their records share one stdout handler.
- Logs are JSON lines, or colourised `ConsoleRenderer` output with `APP_LOG_FORMAT=console` (the default in development).
- Timestamps are ISO 8601 in UTC; the level and logger name are added to every event.
- When tracing is active, `trace_id` and `span_id` of the current OpenTelemetry span are added.
- `structlog.contextvars` fields are merged into every event; the request middleware binds the request ID this way.
- Uvicorn's loggers propagate to the root handler, and its access log is silenced because `RequestMiddleware` writes the access log.

Lifespan calls `configure_logging()`, which replaces the root handlers.

## Documentation Toolchain

The site is built with [ProperDocs](https://properdocs.org/), a maintained continuation of MkDocs 1.x that reads the same configuration (`properdocs.yml`) and runs MkDocs themes and plugins unchanged. MkDocs 2.0 drops the plugin and theme system, and Material for MkDocs requires `mkdocs<2`, so the `mkdocs` package stays on 1.x as a library dependency of the plugins. Running `properdocs` instead of `mkdocs` also avoids the MkDocs 2.0 warnings printed by Material and the plugins.

[Zensical](https://zensical.org/), the successor to Material for MkDocs, does not support `mkdocs-gen-files` yet; the API reference and configuration pages depend on it.

## Commitizen & Versioning

[Commitizen](https://commitizen-tools.github.io/commitizen/) reads Conventional Commit messages to select the next version and update `CHANGELOG.md`. Its settings are in `pyproject.toml`:

```toml
version_provider = "uv"
update_changelog_on_bump = true
major_version_zero = true
```

The `commit-msg` hook checks Conventional Commit format. A `v*` tag runs the release workflow, which publishes the image and the docs.

## Renaming the Template

Choose names before editing: a distribution name and console script (for example, `my-service`), an import package (`my_service`, optional), an environment prefix (`MY_SERVICE_`, optional), an image name, and names for the development stack (database, Keycloak realm and clients, audience, broker destinations). Search for the old value after each step, for example `grep -rIn "hex-app" . --exclude-dir=.git --exclude-dir=.venv`.

1. **Distribution and script.** Set `[project].name`, the description, authors, keywords and URLs in `pyproject.toml`, the `hex-app` entry of `[project.scripts]` (it is also the CLI name in `bootstrap/cli.py` and the `DISTRIBUTION` constant in `src/app/bootstrap/http.py`), and the default of `Settings.name`. Then update `hex-app` in README, `docs/`, `AGENTS.md`, `docs/agents/` and `tests/`.
2. **Import package.** Rename `src/app/` and `docs/agents/src/app/`, then replace `app` in imports under `src/`, `tests/` and `docs/`, in `docs/gen_ref_pages.py` and `docs/gen_config_page.py`, in `PACKAGE` in `tests/test_architecture.py` and `tests/test_package.py`, and in `module-name` under `[tool.uv.build-backend]`, `[tool.coverage.run].source`, `[tool.ruff.lint.isort].known-first-party`, `[tool.importlinter]` (every contract names `app.`), `[tool.poe.tasks]`, `migrations/env.py`, and the `app.bootstrap` commands in `Dockerfile`, `compose.yml`, `compose.dev.yml`, `.env.example` and README (`uvicorn app.bootstrap.http:create_app`, `taskiq worker app.bootstrap.jobs:broker`, `python -m app.bootstrap.workers`).
3. **Environment prefix.** Edit `env_prefix` in `src/app/config/settings.py`, the `APP_` default in `env_fields()`, the validator messages that name `APP_*` variables, `.env.example`, `deploy/dev/full.env`, `compose.dev.yml`, README, docs and the tests that set `APP_*` variables.
4. **Runtime names.** Replace the generated identifiers that carry the project name: the Redis key prefixes `app:cache:todo` (`bootstrap/redis.py`) and `app:jobs:summary` (`bootstrap/taskiq.py`), the defaults `app.taskiq` (job queue), `app.todo-events` (event destination), `app` (`consumer_group_prefix`, MongoDB `database`) in `Settings`, the Prometheus metric names `app_*` in `src/app/core/metrics.py` (and `docs/observability.md`, dashboards and alerts). Changing a destination or consumer group in a running system needs the [transport switch procedure](operations.md).
5. **Development stack.** In `compose.dev.yml` change the PostgreSQL user, password and database (`app`), the RabbitMQ user, and the DSNs in `.env.example`, `deploy/dev/full.env` and the README to match. In `deploy/keycloak/realm.json` rename the realm (`app`), the clients (`hex-app-local`, `hex-app-reader`), the audience (`hex-app-api`), the secret and the scopes if they change, and update `APP_AUTH__ISSUER`, `JWKS_URL` and `AUDIENCE`, the Compose healthcheck URL (`/realms/app/...`), `tests/integration/test_keycloak.py` and the README token example together.
6. **Site and repository.** Update `properdocs.yml` (`site_name`, `site_url`, repository links, watch path), names and links in README, `docs/`, `AGENTS.md` and `docs/agents/`, and the copyright holder in `LICENSE`.
7. **Images.** Update the image name in `compose.yml` and `compose.dev.yml` (`hex-app:dev`), `.env.example` (`IMAGE_REF`), `docs/gen_config_page.py`, `.github/workflows/ci.yml` (`hex-app:ci`, `hex-app:ci-all`), the Dockerfile label and README and docs examples (`ghcr.io/OWNER/REPO`). The release workflow derives the GHCR name from the repository.
8. **GitHub.** Configure Pages (Source: GitHub Actions; the `github-pages` environment must allow `v*` tags) and the `UV_SYNC_EXTRAS` repository variable (for example `--extra postgres --extra redis`; production requires `postgres`).
9. **Verify.** Regenerate the lockfile with `uv lock`, then run `uv sync --locked --all-extras --all-groups`, `uv run poe check`, `uv run --all-extras --group docs properdocs build --strict`, and `docker build --target production .`. Start a fresh stack with a new Compose project name and fresh volumes (`docker compose -p NAME ... up`) to check the renamed credentials end to end.
