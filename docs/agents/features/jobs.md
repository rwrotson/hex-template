# Jobs feature

Background work is always called a job. The `todos` summary is the example: `POST /api/v1/todo-summaries` creates it, `GET /api/v1/todo-summaries/{id}` reads it. Jobs belong to the principal's subject and need the `jobs:manage` scope.

| Layer | Module |
| --- | --- |
| Application | `application/ports.py` (`Jobs`, `Job`, `JobStatus`, `Cache`), `application/todos/use_cases.py` (`BuildSummary`, `RequestSummary`, `GetSummary`) |
| Outbound | `adapters/outbound/memory/jobs.py` (`InlineJobs`, default), `adapters/outbound/redis/jobs.py` (`RedisJobs`), `adapters/outbound/redis/cache.py` (`JsonCache`), `adapters/outbound/taskiq.py` (`make_broker`, `TaskiqSubmitter`) |
| Bootstrap | `bootstrap/redis.py` (`RedisProvider`), `bootstrap/taskiq.py` (`JobsRuntime`, `JobsProvider`), `bootstrap/jobs.py` (worker entrypoint) |
| Inbound | `adapters/inbound/http/todos/summaries.py` |

## Flow

1. `RedisJobs.request()` runs `RESERVE`: it creates the job hash for the owner (`queued`, TTL `APP_JOBS__TTL`) or rejects another owner's ID as not found, and takes a 15 s submission lease unless the job was already submitted.
2. With the lease it submits through `TaskiqSubmitter` (task ID = job ID, trace context in the arguments, 5 s timeout) and confirms with `CONFIRM`. A failed submission raises `DependencyUnavailableError` (503); retrying with the same ID after the lease expires submits again. Another submission in progress also returns 503.
3. The worker runs `JobsRuntime._run_summary`: `RedisJobs.run()` claims the run lease with `CLAIM` (`running`; a finished or foreign job is skipped, a lease held elsewhere is waited for), computes with up to three attempts and backoff, and records `succeeded` with the JSON result or `failed` with `FINISH`. A redelivery therefore never recomputes a finished job.
4. `app_jobs_total{job,status}` counts each execution on the worker.

## Rules

- Job state lives in Redis for both transports; `APP_JOBS__*` requires `APP_REDIS__DSN` (validated). `rabbitmq` only changes how tasks are delivered.
- Keep the Lua keys of one job in one hash slot (`{id}` hash tag). Change scripts only with live tests in `tests/integration/test_redis.py`.
- Add a job kind by registering it in `JobsRuntime` (name, Redis prefix, a use case computed in a request scope of the worker container) and a feature `Jobs` port plus provider. The compute result must be JSON.
- The worker owns its container, tracer provider and metrics server (port 9100); `broker` stays a lazy attribute so imports need no settings.
- Tests: scripted `FakeRedis` and `InMemoryBroker` (`tests/adapters/outbound/redis/`, `tests/adapters/outbound/test_taskiq.py`, `tests/bootstrap/test_taskiq.py`, `test_jobs.py`); live Lua behaviour and the API flow in `tests/integration/test_redis.py`.
