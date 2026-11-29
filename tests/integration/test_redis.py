import asyncio
import os
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Final, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.asyncio import Redis
from taskiq import InMemoryBroker

from app.adapters.outbound.redis.cache import JsonCache
from app.adapters.outbound.redis.jobs import RedisJobs
from app.application.errors import NotFoundError
from app.bootstrap import taskiq as bootstrap_taskiq
from app.bootstrap.http import create_app
from app.bootstrap.taskiq import JobsRuntime
from app.config import AuthSettings, JobsSettings, RedisSettings, Settings
from app.domain.todos.model import Todo

DSN: Final[str | None] = os.environ.get("APP_REDIS__DSN")
POLL_SECONDS: Final[float] = 10.0

pytestmark = [
    pytest.mark.enable_socket,
    pytest.mark.skipif(DSN is None, reason="APP_REDIS__DSN is not set; Redis tests need a server"),
]


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(cast("str", DSN), decode_responses=True)
    yield client
    await client.aclose()


def make_jobs(redis: Redis, submit: object = None) -> RedisJobs:
    return RedisJobs(redis, f"test:{uuid4()}", 600, submit)  # type: ignore[arg-type]


async def test_cache_round_trips_with_a_ttl_and_invalidates(redis: Redis) -> None:
    cache = JsonCache(redis, f"test:{uuid4()}", Todo, key_of=lambda todo: todo.id, ttl=30)
    todo = Todo.create(uuid4(), "Cached", None, datetime.now(UTC))

    await cache.put(todo)

    assert await cache.get(todo.id) == todo
    assert 0 < await redis.ttl(cache.key(todo.id)) <= 30
    await cache.invalidate(todo.id)
    assert await cache.get(todo.id) is None


async def test_corrupt_cache_entry_is_a_miss(redis: Redis) -> None:
    cache = JsonCache(redis, f"test:{uuid4()}", Todo, key_of=lambda todo: todo.id, ttl=30)
    key = uuid4()
    await redis.set(cache.key(key), "{not json", ex=30)

    assert await cache.get(key) is None


async def test_submission_happens_once_per_job_and_owner(redis: Redis) -> None:
    submitted: list[tuple[UUID, str]] = []

    async def submit(job_id: UUID, owner: str) -> None:
        submitted.append((job_id, owner))

    jobs = make_jobs(redis, submit)
    job_id = uuid4()

    first = await jobs.request(job_id, "alice")
    again = await jobs.request(job_id, "alice")

    assert submitted == [(job_id, "alice")]
    assert (first.status, again.status) == ("queued", "queued")
    with pytest.raises(NotFoundError):
        await jobs.request(job_id, "bob")
    with pytest.raises(NotFoundError):
        await jobs.get(job_id, "bob")


async def test_failed_submission_can_be_retried(redis: Redis) -> None:
    attempts: list[str] = []

    async def submit(job_id: UUID, owner: str) -> None:
        attempts.append("try")
        if len(attempts) == 1:
            raise OSError("broker down")

    jobs = make_jobs(redis, submit)
    job_id = uuid4()
    with pytest.raises(Exception, match="Could not confirm"):
        await jobs.request(job_id, "alice")
    await redis.delete(f"{jobs.key(job_id)}:submit")

    job = await jobs.request(job_id, "alice")

    assert (len(attempts), job.status) == (2, "queued")


async def test_run_executes_once_and_stores_the_result(redis: Redis) -> None:
    async def submit(job_id: UUID, owner: str) -> None:
        return None

    jobs = make_jobs(redis, submit)
    job_id = uuid4()
    await jobs.request(job_id, "alice")
    calls: list[int] = []

    async def compute() -> dict[str, int]:
        calls.append(1)
        return {"open": 2}

    assert await jobs.run(job_id, "bob", compute) is False
    assert await jobs.run(job_id, "alice", compute) is True
    assert await jobs.run(job_id, "alice", compute) is False

    job = await jobs.get(job_id, "alice")
    assert (job.status, job.result, calls) == ("succeeded", {"open": 2}, [1])


async def test_concurrent_deliveries_run_the_job_once(redis: Redis) -> None:
    async def submit(job_id: UUID, owner: str) -> None:
        return None

    jobs = make_jobs(redis, submit)
    job_id = uuid4()
    await jobs.request(job_id, "alice")
    calls: list[int] = []

    async def compute() -> int:
        calls.append(1)
        await asyncio.sleep(0.05)
        return 1

    results = await asyncio.gather(*(jobs.run(job_id, "alice", compute) for _ in range(3)))

    assert sorted(results) == [False, False, True]
    assert calls == [1]


async def test_failing_job_is_recorded_as_failed(redis: Redis) -> None:
    async def submit(job_id: UUID, owner: str) -> None:
        return None

    jobs = RedisJobs(redis, f"test:{uuid4()}", 600, submit, sleep=_no_sleep)
    job_id = uuid4()
    await jobs.request(job_id, "alice")

    async def compute() -> int:
        raise ValueError("boom")

    assert await jobs.run(job_id, "alice", compute) is False
    job = await jobs.get(job_id, "alice")
    assert (job.status, job.result) == ("failed", None)


async def _no_sleep(delay: float) -> None:
    return None


def test_api_serves_ready_cache_and_summary_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bootstrap_taskiq, "make_broker", lambda jobs, redis: InMemoryBroker())
    settings = Settings(
        environment="test",
        readiness_cache_ttl=0,
        auth=AuthSettings(disabled=True),
        redis=RedisSettings(dsn=SecretStr(cast("str", DSN))),
        jobs=JobsSettings(queue_name=f"test.{uuid4()}"),
    )
    todo_id, job_id = str(uuid4()), str(uuid4())

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        container = client.app.state.dishka_container  # type: ignore[attr-defined]
        runtime = client.portal.call(container.get, JobsRuntime)  # type: ignore[union-attr]
        runtime.broker.state.container = container

        ready = client.get("/ready")
        created = client.post("/api/v1/todos", json={"id": todo_id, "title": "Cached"})
        fetched = [client.get(f"/api/v1/todos/{todo_id}") for _ in range(2)]
        accepted = client.post("/api/v1/todo-summaries", json={"id": job_id})
        deadline = time.monotonic() + POLL_SECONDS
        while (job := client.get(f"/api/v1/todo-summaries/{job_id}").json())[
            "status"
        ] != "succeeded":
            assert time.monotonic() < deadline, job
            time.sleep(0.05)

    assert ready.json()["dependencies"] == {"redis": "ok", "jobs": "ok"}
    assert created.status_code == 201
    assert [response.status_code for response in fetched] == [200, 200]
    assert accepted.status_code == 202
    assert job["result"]["open"] >= 1
