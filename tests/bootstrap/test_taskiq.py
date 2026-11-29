from uuid import uuid4

import pytest
from pydantic import SecretStr
from taskiq import InMemoryBroker

from app.adapters.inbound.http.health import ReadinessProbe
from app.adapters.outbound.redis.jobs import RedisJobs
from app.application.todos.ports import TodoSummaryJobs
from app.application.todos.use_cases import CreateTodo, RequestSummary
from app.bootstrap import taskiq as bootstrap_taskiq
from app.bootstrap.ioc import make_container
from app.bootstrap.taskiq import JobsRuntime, jobs_settings
from app.config import JobsSettings, RedisSettings, Settings
from tests.adapters.outbound.redis.fakes import FakeRedis
from tests.bootstrap.fakes import with_redis


@pytest.fixture(autouse=True)
def memory_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bootstrap_taskiq, "make_broker", lambda jobs, redis: InMemoryBroker())


def configured() -> Settings:
    return Settings(
        environment="test",
        readiness_cache_ttl=0,
        redis=RedisSettings(dsn=SecretStr("redis://127.0.0.1:1/0")),
        jobs=JobsSettings(),
    )


async def test_jobs_replace_the_inline_summary() -> None:
    container = make_container(configured(), with_redis(FakeRedis()))

    assert isinstance(await container.get(TodoSummaryJobs), RedisJobs)
    await container.close()


async def test_request_is_submitted_and_executed_by_the_worker() -> None:
    fake = FakeRedis(*[1] * 10)
    container = make_container(configured(), with_redis(fake))
    runtime = await container.get(JobsRuntime)
    runtime.broker.state.container = container
    job_id = uuid4()
    fake.hashes[f"app:jobs:summary:{{{job_id}}}"] = {"owner": "alice", "status": "queued"}
    async with container() as request:
        await (await request.get(CreateTodo))(uuid4(), "Todo", None)
        job = await (await request.get(RequestSummary))(job_id, "alice")

    await runtime.broker.wait_all()  # type: ignore[attr-defined]

    assert job.status == "queued"
    assert fake.evals[-1][1][-2:] == ("succeeded", '{"open": 1, "done": 0}')
    await container.close()


async def test_readiness_connects_to_the_broker() -> None:
    container = make_container(configured(), with_redis(FakeRedis()))

    status = await (await container.get(ReadinessProbe)).status()

    assert status == {"redis": "ok", "jobs": "ok"}
    await container.close()


def test_runtime_requires_the_jobs_sections() -> None:
    with pytest.raises(RuntimeError, match="APP_JOBS"):
        jobs_settings(Settings(environment="test"))
