from collections.abc import AsyncIterator
from typing import Final, final
from uuid import UUID

from dishka import AsyncContainer, Provider, Scope, provide
from redis.asyncio import Redis
from taskiq import AsyncBroker

from app.adapters.outbound.redis.jobs import RedisJobs, Submit
from app.adapters.outbound.taskiq import TaskiqSubmitter, make_broker
from app.application.todos.ports import TodoSummaryJobs
from app.application.todos.use_cases import BuildSummary
from app.bootstrap.readiness import DependencyCheck
from app.config import JobsSettings, RedisSettings, Settings

SUMMARY_JOB: Final[str] = "todos.summary"
SUMMARY_PREFIX: Final[str] = "app:jobs:summary"


def jobs_settings(settings: Settings) -> tuple[JobsSettings, RedisSettings]:
    """Return the jobs and redis sections, which this module is only used with."""
    if settings.jobs is None or settings.redis is None:
        raise RuntimeError("Jobs require APP_JOBS__* and APP_REDIS__DSN")
    return settings.jobs, settings.redis


@final
class JobsRuntime:
    """The Taskiq broker with the registered job kinds, shared by the API and the worker."""

    def __init__(self, settings: Settings) -> None:
        jobs, redis = jobs_settings(settings)
        self.ttl = jobs.ttl
        self.submitter = TaskiqSubmitter(make_broker(jobs, redis))
        self.submit_summary: Submit = self.submitter.register(SUMMARY_JOB, self._run_summary)

    @property
    def broker(self) -> AsyncBroker:
        """Return the broker a worker serves."""
        return self.submitter.broker

    async def _run_summary(self, job_id: UUID, owner: str) -> bool:
        # The worker's startup handler stores its container on the broker state.
        container: AsyncContainer = self.broker.state.container
        jobs = RedisJobs(await container.get(Redis), SUMMARY_PREFIX, self.ttl)

        async def compute() -> dict[str, int]:
            async with container() as scope:
                return await (await scope.get(BuildSummary))()

        return await jobs.run(job_id, owner, compute)


class JobsProvider(Provider):
    """Taskiq job submission and Redis job state; replaces the inline summary jobs."""

    @provide(scope=Scope.APP)
    async def runtime(self, settings: Settings) -> AsyncIterator[JobsRuntime]:
        """Create the broker without connecting; the submitting side connects on first use."""
        runtime = JobsRuntime(settings)
        yield runtime
        await runtime.submitter.close()

    @provide(scope=Scope.APP)
    def summary_jobs(
        self,
        redis: Redis,
        runtime: JobsRuntime,
    ) -> TodoSummaryJobs:
        """Track summary jobs in Redis and submit them to the broker."""
        return RedisJobs(redis, SUMMARY_PREFIX, runtime.ttl, runtime.submit_summary)

    @provide(scope=Scope.APP)
    def jobs_check(self, runtime: JobsRuntime) -> DependencyCheck:
        """Connect to the broker, which the submitting side needs."""
        return DependencyCheck("jobs", runtime.submitter.connect)
