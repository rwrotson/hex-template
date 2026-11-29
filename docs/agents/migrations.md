# Migrations

- `migrations/` is the Alembic environment of the `postgres` extra. `alembic.ini` points to it, and mypy and Ruff check it.
- ORM rows inherit from `app.adapters.outbound.sql.base.Base` and are imported in `migrations/env.py`, which reads the DSN from `Settings.postgres` (`APP_POSTGRES__DSN`). Import every new row module there, or autogenerate and `alembic check` will not see it.
- Revisions: `0001_platform` creates the `outbox` and `event_quarantine` tables (the platform owns them; rows are written only when `APP_EVENTS__*` is configured, and the relay and consumers use them), `0002_todos` the `todos` table. Revision IDs are the file names.
- Add an Alembic revision for every ORM schema change: `uv run alembic revision --autogenerate -m '<message>'`, then review it and write `upgrade` and `downgrade` by hand where autogenerate cannot.
- The readiness check `postgres` runs `SELECT 1 FROM alembic_version`, so a database that was never migrated reads as not ready. Apply migrations before routing traffic: `uv run poe migrate`, or `docker compose --profile migrate run --rm migrate` with the production Compose file (the image carries `alembic.ini` and `migrations/` and needs the `postgres` extra in `UV_SYNC_EXTRAS`).
- Verify a revision against a migrated PostgreSQL database: `uv run poe migrate`, `uv run alembic check`, then `uv run poe test-live` with `APP_POSTGRES__DSN` set. CI runs the same sequence in the `integration` job. For a local database use `docker compose -f compose.yml -f compose.dev.yml --profile postgres up -d postgres`.
