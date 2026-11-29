from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.adapters.outbound.memory.jobs import InlineJobs
from app.application.errors import NotFoundError


async def test_job_runs_once_per_id() -> None:
    run = AsyncMock(return_value={"count": 1})
    jobs = InlineJobs(run)
    job_id = uuid4()

    first = await jobs.request(job_id, "alice")
    again = await jobs.request(job_id, "alice")

    assert first == again
    assert (first.status, first.result) == ("succeeded", {"count": 1})
    run.assert_awaited_once_with()


async def test_jobs_of_other_owners_are_hidden() -> None:
    jobs = InlineJobs(AsyncMock(return_value=None))
    job_id = uuid4()
    await jobs.request(job_id, "alice")

    with pytest.raises(NotFoundError):
        await jobs.request(job_id, "bob")
    with pytest.raises(NotFoundError):
        await jobs.get(job_id, "bob")
    with pytest.raises(NotFoundError):
        await jobs.get(uuid4(), "alice")


async def test_failed_job_is_recorded_without_its_error() -> None:
    jobs = InlineJobs(AsyncMock(side_effect=RuntimeError("secret")))
    job_id = uuid4()

    job = await jobs.request(job_id, "alice")

    assert (job.status, job.result) == ("failed", None)
    assert await jobs.get(job_id, "alice") == job
