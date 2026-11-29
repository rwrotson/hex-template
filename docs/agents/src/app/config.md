# Config

- `src/app/config/settings.py` defines `Settings` (Pydantic Settings): defaults in code, `APP_*` environment variables, and `.env`. Nested sections use `__` (`APP_AUTH__DISABLED`).
- `auth` (`AuthSettings`) is always present; optional component sections are `None` until configured and enable their adapters. Secrets are `SecretStr`.
- `postgres` (`PostgresSettings`): `dsn` (must start with `postgresql+psycopg://`) and pool settings; setting the DSN requires the `postgres` extra and replaces the in-memory todo storage.
- `redis` (`RedisSettings`): `dsn`, pool and timeouts, `cache_ttl`; setting the DSN requires the `redis` extra and replaces the null cache. `jobs` (`JobsSettings`): `transport` (`redis` or `rabbitmq`), `rabbitmq_url` (`SecretStr`, required for rabbitmq), `ttl`, `queue_name`; any `APP_JOBS__*` variable enables Taskiq jobs. `check_jobs` requires `redis` whenever `jobs` is set, because job state lives in Redis in both transports.
- `events` (`EventsSettings`): `transport` (`kafka` or `rabbitmq`), `kafka_bootstrap_servers`, `rabbitmq_url` (`SecretStr`, required for rabbitmq, separate from the jobs URL), `destination`, `consumer_group_prefix`, `publish_attempts`, `delivery_attempts`; any `APP_EVENTS__*` variable enables it and `check_events` requires `postgres`. `mongodb` (`MongoDBSettings`): `dsn` (`SecretStr`), `database`, `max_pool_size`, `server_selection_timeout`; `check_history` requires `events`, since only events feed the history.
- The `check_production` validator rejects development switches when `environment == "production"` (`auth.disabled`) and a missing `postgres` section: production requires durable storage.
- Every field needs a `description`; the docs configuration page is generated from `Settings` (do not edit the generated page).
- Every setting must appear in `.env.example`; a test enforces it. Also update README, `docs/`, and `compose.yml` when a setting is public or affects deployment.
- `create_app()` owns one settings instance and passes it to the dishka container as context; code receives `Settings` from the container. Do not read the environment elsewhere or keep module-level mutable settings.
- `app.config` imports nothing from the other application packages; import-linter enforces it.
- A setting that holds a credential is a `SecretStr` and gets step-by-step instructions in a README "Credentials" section in the same change.
- Ruff `banned-api` bans `os.environ`, `os.getenv` and `os.putenv` outside `src/app/config/` and `tests/`.
