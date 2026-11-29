# Docker and VPS deployment

## Local development

```bash
cp .env.example .env
docker compose -f compose.yml -f compose.dev.yml up --build
```

The development stage installs all extras and the dev group, mounts `src/`, and reloads on code changes. It binds to host localhost. The default components are in memory, so no backing services are needed. `--profile postgres` also starts a PostgreSQL 18 container (`127.0.0.1:5432`, user, password and database `app`, data in the `postgres-data` volume). Inside the development container reach it as host `postgres`, for example `APP_POSTGRES__DSN=postgresql+psycopg://app:app@postgres:5432/app`; apply migrations with `docker compose -f compose.yml -f compose.dev.yml --profile postgres run --rm migrate`. `--profile redis` starts Redis 8 (`127.0.0.1:6379`, no password; inside the container the host is `redis`), and `--profile jobs` the Taskiq worker with hot-reloaded sources. `--profile mongodb` starts MongoDB 8 (`127.0.0.1:27017`, no password; host `mongodb` in containers), `--profile kafka` a single-node Kafka 4 (`localhost:9092` from the host, `kafka:19092` from containers) and `--profile rabbitmq` RabbitMQ 4 (`127.0.0.1:5672`, user and password `app`; host `rabbitmq`). `--profile events` and `--profile history` start the relay and the history consumer. `--profile full` starts all of them together (see below).

## The full development stack

One command starts every backend and every service of the application, wired together with development credentials:

```bash
APP_ENV_FILE=deploy/dev/full.env docker compose -f compose.yml -f compose.dev.yml --profile full up --build --wait
```

It runs PostgreSQL, Redis, MongoDB, Kafka and Keycloak, applies the migrations (`migrate`), and starts the API (`127.0.0.1:8000`, JWT through Keycloak, GraphQL enabled), the Taskiq `jobs` worker, the event `relay` and the `history` consumer. `deploy/dev/full.env` holds the settings with Compose service names as hosts (and the same credentials as `.env.example` and the backend services); `APP_ENV_FILE` replaces `.env` for the development services, so no `.env` is needed. Keycloak takes about a minute, and the API waits for it. If port 8000 is taken, set `APP_PORT`. Fetch a token with the README "Authentication" `curl` command (client `hex-app-local`), create and complete a todo, and read `/api/v1/todos/ID/history` and a summary job. Stop everything and delete the volumes with `docker compose -f compose.yml -f compose.dev.yml --profile full down -v`. Single profiles (`postgres`, `redis`, `mongodb`, `kafka`, `rabbitmq`, `keycloak`, `jobs`, `events`, `history`, `migrate`) still work on their own with the API reading `.env`.

## Keycloak (development)

`compose.dev.yml` has a `keycloak` service (profile `keycloak`, Keycloak `start-dev`, `127.0.0.1:8081`) that imports `deploy/keycloak/realm.json` on start and is healthy once the realm's discovery document answers (about a minute). Tokens are issued for `http://localhost:8081/realms/app` (`KC_HOSTNAME`); the dynamic back channel lets containers fetch the JWKS from `http://keycloak:8080/...`, so inside the Compose network use that URL as `APP_AUTH__JWKS_URL` and keep `http://localhost:8081/realms/app` as `APP_AUTH__ISSUER`. The realm and its secrets are for development only; in production use a managed identity provider, set the three `APP_AUTH__` values and build the image with the `jwt` extra (`UV_SYNC_EXTRAS=--extra postgres --extra jwt`).

## Jobs worker

`compose.yml` has a `jobs` service (profile `jobs`, same image and hardening as the API) that runs `taskiq worker app.bootstrap.jobs:broker --workers 1`. It reads the same `.env` (`APP_REDIS__DSN`, `APP_JOBS__*`, `APP_POSTGRES__DSN`), so the image needs the `redis` extra (and `rabbitmq` for that transport). It serves Prometheus metrics on container port 9100 (not published), which its healthcheck polls; keep one process per container. Start it with `docker compose --profile jobs up -d jobs`.

## Event workers

`compose.yml` has a `relay` service (profile `events`) and a `history` service (profile `history`) that run `python -m app.bootstrap.workers relay` and `... history` with the API's hardening (read-only root filesystem, `/tmp` tmpfs, no capabilities). Each keeps `/tmp/app-worker-ready` while the dependencies it needs answer, and its healthcheck tests that file; metrics are on container port 9100 (not published). They read the same `.env` (`APP_POSTGRES__DSN`, `APP_EVENTS__*`, `APP_MONGODB__DSN` for `history`), so the image needs the `postgres` extra, `kafka` or `rabbitmq`, and `mongodb` for the history. Start them with `docker compose --profile events --profile history up -d`; run one-off commands such as `docker compose run --rm relay python -m app.bootstrap.workers retry-event EVENT_UUID`. Docker stops them with a 30-second grace period: SIGTERM stops consuming and releases unfinished messages. The [operations runbook](operations.md) covers recovery.

## Release and VPS

The release workflow runs for a `v*` tag and can also be started manually. It first runs the full CI workflow (which smoke-tests the container by waiting for `200` on `/live`); on tags it checks that the tag matches the project version. It then scans the image with Trivy (CRITICAL/HIGH vulnerabilities that have a fix fail the release) and, on tags only, publishes a production image for `linux/amd64` and `linux/arm64` to `ghcr.io/OWNER/REPO` with the tags `X.Y.Z`, `X.Y`, `latest`, and `sha-…`, and deploys the ProperDocs site to GitHub Pages. Manual runs build and scan the image but neither push it nor deploy the docs. Set Pages Source to **GitHub Actions** and permit `v*` tags in the `github-pages` environment. GHCR permissions are granted to the release workflow through `GITHUB_TOKEN`. Set the repository variable `UV_SYNC_EXTRAS` to `--extra` flags before tagging when the production image needs optional components. The default image contains only core dependencies; `UV_SYNC_EXTRAS=--all-extras` adds every component's drivers. The same image runs the workers (`python -m app.bootstrap.workers relay|history`, `taskiq worker app.bootstrap.jobs:broker --workers 1`), migrations (`alembic upgrade head`) and the operator CLI (`hex-app`, extra `cli`) by changing only the command. If the image is private, authenticate Docker on the VPS before pulling.

`APP_ENVIRONMENT=production` requires `APP_POSTGRES__DSN`, so set the repository variable `UV_SYNC_EXTRAS=--extra postgres` before tagging; the image then contains the driver, `alembic.ini` and `migrations/`. Apply migrations before starting (and after every upgrade) with the one-shot service `docker compose --profile migrate run --rm migrate`; `/ready` returns 503 until the schema exists, while `/live` and startup are unaffected. Provision the database and credentials outside Compose, as in the README "Credentials" section.

On the VPS, place `compose.yml` and a private `.env` file in one directory. Set `IMAGE_REF` to the exact released image (for example `ghcr.io/OWNER/REPO:0.1.0`), `APP_ENVIRONMENT=production`, `APP_ALLOWED_HOSTS` to your public hostname, and any required service settings. Remove `APP_AUTH__DISABLED`: production settings reject it, and the application does not start. Then:

```bash
docker compose pull
docker compose up -d
docker compose ps
curl http://127.0.0.1:8000/ready
```

The service listens on `127.0.0.1:${APP_PORT:-8000}` of the VPS. Terminate TLS in an external Caddy, Nginx, or Traefik reverse proxy, pass requests to that address, and block `/metrics` publicly. Set HSTS and any request rate limits at the reverse proxy. Allow your Prometheus scraper to reach the internal address. Uvicorn runs with `--proxy-headers`, and Compose sets `FORWARDED_ALLOW_IPS=*` so access logs show the real client address; this is safe only because the port is bound to the host's localhost. Set `FORWARDED_ALLOW_IPS` to your proxy addresses if the port is reachable otherwise. For example, a Caddyfile can deny public metrics while routing API requests:

```caddyfile
api.example.com {
    @metrics path /metrics
    respond @metrics 404
    header Strict-Transport-Security "max-age=31536000"
    reverse_proxy 127.0.0.1:8000
}
```

Set `APP_ALLOWED_HOSTS=["api.example.com"]` for this example. Scrape Prometheus directly from localhost on the VPS. The container runs as a non-root user with a read-only root filesystem and a `/tmp` tmpfs; it writes logs to stdout, and Compose rotates them at 3 × 10 MB. Docker stops the app with a 30-second grace period, and Uvicorn finishes in-flight requests for up to 20 seconds.

`/live` is the container healthcheck; use `/ready` for traffic admission. No automatic SSH deployment occurs. To roll back, set `IMAGE_REF` to an earlier tag and repeat the pull/up commands.
