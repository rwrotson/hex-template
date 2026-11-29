import asyncio
from collections.abc import Awaitable, Callable
from typing import final, override
from uuid import UUID

import structlog

from app.application.errors import NotFoundError
from app.application.ports import Job, Jobs, JsonValue

logger = structlog.get_logger()


@final
class InlineJobs(Jobs):
    """Run each job to completion when it is requested and keep the results in process memory."""

    def __init__(self, run: Callable[[], Awaitable[JsonValue]]) -> None:
        self._run = run
        self._jobs: dict[UUID, tuple[str, Job]] = {}
        self._lock = asyncio.Lock()

    @override
    async def request(self, job_id: UUID, owner: str) -> Job:
        """Run the job once per ID; a retry by the same owner returns the stored state."""
        async with self._lock:
            if job_id in self._jobs:
                return self._owned(job_id, owner)

            try:
                result = await self._run()
            except Exception:
                logger.exception("job_failed", job_id=str(job_id))
                job = Job(job_id, "failed")
            else:
                job = Job(job_id, "succeeded", result)
            self._jobs[job_id] = (owner, job)
            return job

    @override
    async def get(self, job_id: UUID, owner: str) -> Job:
        """Return a job of this owner."""
        return self._owned(job_id, owner)

    def _owned(self, job_id: UUID, owner: str) -> Job:
        # A job of another owner is reported as missing so its existence is not disclosed.
        stored = self._jobs.get(job_id)
        if stored is None or stored[0] != owner:
            raise NotFoundError(f"Job {job_id} was not found")
        return stored[1]
