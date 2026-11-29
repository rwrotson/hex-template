import json
from typing import cast
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from redis.asyncio import Redis

from app.adapters.outbound.redis.jobs import ATTEMPTS, RedisJobs
from app.application.errors import DependencyUnavailableError, NotFoundError
from tests.adapters.outbound.redis.fakes import FakeRedis

OTHER_OWNER, SUBMIT, SUBMITTED, IN_PROGRESS = -1, 1, 0, 2
CLAIMED, NOT_RUNNABLE, HELD = 1, 0, 2


class Clock:
    """Records sleeps instead of waiting."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def make_jobs(
    fake: FakeRedis, submit: AsyncMock | None = None, clock: Clock | None = None
) -> RedisJobs:
    return RedisJobs(
        cast("Redis", fake),
        "test",
        600,
        submit,
        clock if clock is not None else Clock(),
    )


def seed(fake: FakeRedis, jobs: RedisJobs, job_id: UUID, **fields: str) -> None:
    fake.hashes[jobs.key(job_id)] = fields


async def test_request_submits_once_and_returns_the_state() -> None:
    fake = FakeRedis(SUBMIT, 1)
    submit = AsyncMock()
    jobs = make_jobs(fake, submit)
    job_id = uuid4()
    seed(fake, jobs, job_id, owner="alice", status="queued")

    job = await jobs.request(job_id, "alice")

    submit.assert_awaited_once_with(job_id, "alice")
    assert (job.id, job.status, job.result) == (job_id, "queued", None)
    assert len(fake.evals) == 2


async def test_retry_after_submission_does_not_submit_again() -> None:
    fake = FakeRedis(SUBMITTED)
    submit = AsyncMock()
    jobs = make_jobs(fake, submit)
    job_id = uuid4()
    seed(fake, jobs, job_id, owner="alice", status="succeeded")
    fake.data[f"{jobs.key(job_id)}:result"] = json.dumps({"open": 1})

    job = await jobs.request(job_id, "alice")

    submit.assert_not_awaited()
    assert (job.status, job.result) == ("succeeded", {"open": 1})


async def test_request_of_another_owners_job_is_not_found() -> None:
    jobs = make_jobs(FakeRedis(OTHER_OWNER), AsyncMock())

    with pytest.raises(NotFoundError):
        await jobs.request(uuid4(), "bob")


async def test_concurrent_submission_asks_the_client_to_retry() -> None:
    jobs = make_jobs(FakeRedis(IN_PROGRESS), AsyncMock())

    with pytest.raises(DependencyUnavailableError, match="in progress"):
        await jobs.request(uuid4(), "alice")


async def test_failed_submission_is_unavailable_and_not_confirmed() -> None:
    fake = FakeRedis(SUBMIT)
    jobs = make_jobs(fake, AsyncMock(side_effect=OSError("broker down")))

    with pytest.raises(DependencyUnavailableError, match="Could not confirm"):
        await jobs.request(uuid4(), "alice")

    assert len(fake.evals) == 1


async def test_request_without_a_submitter_is_a_programming_error() -> None:
    with pytest.raises(RuntimeError, match="cannot submit"):
        await make_jobs(FakeRedis()).request(uuid4(), "alice")


async def test_redis_failures_are_unavailable() -> None:
    fake = FakeRedis()
    fake.down = True
    jobs = make_jobs(fake, AsyncMock())

    with pytest.raises(DependencyUnavailableError):
        await jobs.request(uuid4(), "alice")
    with pytest.raises(DependencyUnavailableError):
        await jobs.get(uuid4(), "alice")


@pytest.mark.parametrize(
    "fields",
    [{}, {"owner": "bob", "status": "queued"}, {"owner": "alice", "status": "unknown"}],
)
async def test_get_hides_missing_foreign_and_unknown_jobs(fields: dict[str, str]) -> None:
    fake = FakeRedis()
    jobs = make_jobs(fake)
    job_id = uuid4()
    seed(fake, jobs, job_id, **fields)

    with pytest.raises(NotFoundError):
        await jobs.get(job_id, "alice")


async def test_run_stores_the_result_under_the_lease() -> None:
    fake = FakeRedis(CLAIMED, 1)
    jobs = make_jobs(fake)
    job_id = uuid4()

    succeeded = await jobs.run(job_id, "alice", AsyncMock(return_value={"open": 2}))

    assert succeeded is True
    claim, finish = fake.evals
    assert claim[1][2] == "alice"
    assert finish[1][-2:] == ("succeeded", json.dumps({"open": 2}))


async def test_run_skips_jobs_that_cannot_run() -> None:
    fake = FakeRedis(NOT_RUNNABLE)
    compute = AsyncMock()

    assert await make_jobs(fake).run(uuid4(), "alice", compute) is False

    compute.assert_not_awaited()
    assert len(fake.evals) == 1


async def test_run_waits_for_a_lease_held_elsewhere() -> None:
    clock = Clock()
    jobs = make_jobs(FakeRedis(HELD, HELD, CLAIMED, 1), clock=clock)

    assert await jobs.run(uuid4(), "alice", AsyncMock(return_value=1)) is True

    assert clock.delays == [1.0, 1.0]


async def test_run_retries_with_backoff_then_records_failure() -> None:
    clock = Clock()
    fake = FakeRedis(CLAIMED, 1)
    compute = AsyncMock(side_effect=ValueError("boom"))

    assert await make_jobs(fake, clock=clock).run(uuid4(), "alice", compute) is False

    assert compute.await_count == ATTEMPTS
    assert clock.delays == [1, 2]
    assert fake.evals[-1][1][-2:] == ("failed", "null")


async def test_run_recovers_from_a_transient_failure() -> None:
    clock = Clock()
    compute = AsyncMock(side_effect=[ValueError("once"), {"ok": True}])

    assert await make_jobs(FakeRedis(CLAIMED, 1), clock=clock).run(uuid4(), "a", compute) is True

    assert clock.delays == [1]
