from uuid import UUID, uuid4

import pytest
from prometheus_client import REGISTRY
from pydantic import SecretStr
from taskiq import InMemoryBroker
from taskiq_redis import RedisStreamBroker

from app.adapters.outbound.taskiq import TaskiqSubmitter, make_broker
from app.config import JobsSettings, RedisSettings


def outcome(job: str, status: str) -> float:
    return REGISTRY.get_sample_value("app_jobs_total", {"job": job, "status": status}) or 0.0


async def test_submitted_job_runs_with_its_arguments_and_counts() -> None:
    broker = InMemoryBroker()
    submitter = TaskiqSubmitter(broker)
    calls: list[tuple[UUID, str]] = []

    async def run(job_id: UUID, owner: str) -> bool:
        calls.append((job_id, owner))
        return True

    submit = submitter.register("test.succeeding", run)
    job_id = uuid4()
    before = outcome("test.succeeding", "succeeded")

    await submit(job_id, "alice")
    await broker.wait_all()

    assert calls == [(job_id, "alice")]
    assert outcome("test.succeeding", "succeeded") == before + 1
    await submitter.close()


async def test_unsuccessful_run_is_counted() -> None:
    broker = InMemoryBroker()
    submitter = TaskiqSubmitter(broker)

    async def run(job_id: UUID, owner: str) -> bool:
        return False

    submit = submitter.register("test.skipped", run)
    before = outcome("test.skipped", "unsuccessful")

    await submit(uuid4(), "alice")
    await broker.wait_all()

    assert outcome("test.skipped", "unsuccessful") == before + 1
    await submitter.close()


async def test_connect_starts_the_broker_once_and_close_stops_it() -> None:
    broker = InMemoryBroker()
    submitter = TaskiqSubmitter(broker)
    starts: list[str] = []
    stops: list[str] = []

    async def startup() -> None:
        starts.append("up")

    async def shutdown() -> None:
        stops.append("down")

    broker.startup = startup  # type: ignore[method-assign]
    broker.shutdown = shutdown  # type: ignore[method-assign]

    await submitter.close()
    await submitter.connect()
    await submitter.connect()
    await submitter.close()

    assert (starts, stops) == (["up"], ["down"])


def test_redis_transport_builds_a_stream_broker() -> None:
    redis = RedisSettings(dsn=SecretStr("redis://localhost:6379/0"), max_connections=4)

    broker = make_broker(JobsSettings(queue_name="queue"), redis)

    assert isinstance(broker, RedisStreamBroker)


def test_rabbitmq_transport_builds_an_aio_pika_broker() -> None:
    aio_pika = pytest.importorskip("taskiq_aio_pika")
    redis = RedisSettings(dsn=SecretStr("redis://localhost:6379/0"))
    jobs = JobsSettings(
        transport="rabbitmq", rabbitmq_url=SecretStr("amqp://guest:guest@localhost/")
    )

    assert isinstance(make_broker(jobs, redis), aio_pika.AioPikaBroker)


def test_rabbitmq_transport_without_a_url_is_rejected() -> None:
    redis = RedisSettings(dsn=SecretStr("redis://localhost:6379/0"))
    jobs = JobsSettings.model_construct(transport="rabbitmq", rabbitmq_url=None, queue_name="q")

    with pytest.raises(RuntimeError, match="RABBITMQ_URL"):
        make_broker(jobs, redis)
