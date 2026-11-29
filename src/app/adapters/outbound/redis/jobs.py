import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Final, cast, final, override
from uuid import UUID, uuid4

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.application.errors import DependencyUnavailableError, NotFoundError
from app.application.ports import Job, Jobs, JobStatus, JsonValue

type Submit = Callable[[UUID, str], Awaitable[None]]
type Compute = Callable[[], Awaitable[JsonValue]]
type Sleep = Callable[[float], Awaitable[None]]

# Reserve a job for its owner and take the submission lease: -1 other owner, 0 already submitted,
# 1 lease taken, 2 another submission holds the lease.
RESERVE: Final[str] = """
local owner = redis.call('HGET', KEYS[1], 'owner')
if owner and owner ~= ARGV[1] then return -1 end
if not owner then
    redis.call('HSET', KEYS[1], 'owner', ARGV[1], 'status', 'queued')
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
if redis.call('HGET', KEYS[1], 'submitted') then return 0 end
if redis.call('SET', KEYS[2], ARGV[3], 'NX', 'EX', 15) then return 1 end
return 2
"""

# Mark the job submitted when the caller still holds the submission lease.
CONFIRM: Final[str] = """
if redis.call('GET', KEYS[2]) == ARGV[1] and redis.call('EXISTS', KEYS[1]) == 1 then
    redis.call('HSET', KEYS[1], 'submitted', '1')
    redis.call('DEL', KEYS[2])
end
return 1
"""

# Take the run lease: 0 not runnable (other owner, missing, finished), 1 claimed, 2 held elsewhere.
CLAIM: Final[str] = """
local status = redis.call('HGET', KEYS[1], 'status')
if redis.call('HGET', KEYS[1], 'owner') ~= ARGV[1]
   or not status or status == 'succeeded' or status == 'failed' then return 0 end
if not redis.call('SET', KEYS[2], ARGV[2], 'NX', 'EX', 60) then return 2 end
redis.call('HSET', KEYS[1], 'status', 'running')
return 1
"""

# Record the outcome while the caller still holds the run lease and the job has not expired.
FINISH: Final[str] = """
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return 0 end
redis.call('DEL', KEYS[2])
local ttl = redis.call('PTTL', KEYS[1])
if ttl <= 0 then return 0 end
if ARGV[2] == 'succeeded' then
    redis.call('SET', KEYS[3], ARGV[3], 'PX', ttl)
end
redis.call('HSET', KEYS[1], 'status', ARGV[2])
return 1
"""

OTHER_OWNER: Final[int] = -1
SUBMIT_REQUIRED: Final[int] = 1
SUBMIT_IN_PROGRESS: Final[int] = 2
CLAIMED: Final[int] = 1
NOT_RUNNABLE: Final[int] = 0
ATTEMPTS: Final[int] = 3
SUBMIT_TIMEOUT: Final[float] = 5.0
COMPUTE_TIMEOUT: Final[float] = 5.0
CLAIM_RETRY_DELAY: Final[float] = 1.0
STATUSES: Final[Mapping[str, JobStatus]] = {
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "failed": "failed",
}

logger = structlog.get_logger()


@final
class RedisJobs(Jobs):
    """Redis job registry: owner-scoped state, an idempotent submission lease and a run lease.

    Per job, in one hash slot: the hash `{prefix}:{id}` (owner, status, submitted), the leases
    `:submit` and `:run`, and the JSON `:result`. Everything expires after `ttl`.
    """

    def __init__(
        self,
        redis: Redis,
        prefix: str,
        ttl: int,
        submit: Submit | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._redis = redis
        self._prefix = prefix
        self._ttl = ttl
        self._submit = submit
        self._sleep = sleep

    def key(self, job_id: UUID) -> str:
        """Return the hash key of a job; the braces keep its keys in one cluster slot."""
        return f"{self._prefix}:{{{job_id}}}"

    async def _script(self, source: str, keys: int, *args: str) -> int:
        return await cast("Awaitable[int]", self._redis.eval(source, keys, *args))

    @override
    async def request(self, job_id: UUID, owner: str) -> Job:
        """Submit the job once per ID; a retry by the same owner returns its current state."""
        if self._submit is None:
            raise RuntimeError("This process cannot submit jobs")
        key, token = self.key(job_id), str(uuid4())
        try:
            reserved = await self._script(
                RESERVE, 2, key, f"{key}:submit", owner, str(self._ttl), token
            )
            if reserved == OTHER_OWNER:
                raise NotFoundError(f"Job {job_id} was not found")
            if reserved == SUBMIT_IN_PROGRESS:
                raise DependencyUnavailableError("Job submission in progress; retry with the ID")
            if reserved == SUBMIT_REQUIRED:
                await self._submit_once(self._submit, job_id, owner)
                await self._script(CONFIRM, 2, key, f"{key}:submit", token)
            return await self.get(job_id, owner)
        except RedisError as error:
            raise DependencyUnavailableError("Job service unavailable") from error

    async def _submit_once(self, submit: Submit, job_id: UUID, owner: str) -> None:
        try:
            async with asyncio.timeout(SUBMIT_TIMEOUT):
                await submit(job_id, owner)
        except Exception as error:
            raise DependencyUnavailableError(
                "Could not confirm submission; retry with the same ID"
            ) from error

    @override
    async def get(self, job_id: UUID, owner: str) -> Job:
        """Return a job of this owner; another owner's job is reported as missing."""
        key = self.key(job_id)
        try:
            async with self._redis.pipeline(transaction=True) as pipeline:
                pipeline.hmget(key, ["owner", "status"])
                pipeline.get(f"{key}:result")
                (actual_owner, status), result = await pipeline.execute()
        except RedisError as error:
            raise DependencyUnavailableError("Job service unavailable") from error
        if actual_owner != owner or status not in STATUSES:
            raise NotFoundError(f"Job {job_id} was not found")
        return Job(job_id, STATUSES[status], json.loads(result) if result else None)

    async def run(self, job_id: UUID, owner: str, compute: Compute) -> bool:
        """Execute at most once per job; return whether a result was stored."""
        key, token = self.key(job_id), str(uuid4())
        while (claim := await self._script(CLAIM, 2, key, f"{key}:run", owner, token)) != CLAIMED:
            if claim == NOT_RUNNABLE:
                return False
            # A redelivery can arrive before the lease of a dead worker expires.
            await self._sleep(CLAIM_RETRY_DELAY)

        result, succeeded = await self._attempt(compute)
        await self._script(
            FINISH,
            3,
            key,
            f"{key}:run",
            f"{key}:result",
            token,
            "succeeded" if succeeded else "failed",
            json.dumps(result),
        )
        return succeeded

    async def _attempt(self, compute: Compute) -> tuple[JsonValue, bool]:
        for attempt in range(ATTEMPTS):
            try:
                async with asyncio.timeout(COMPUTE_TIMEOUT):
                    return await compute(), True
            except Exception as error:  # noqa: BLE001 - any failure is retried, then recorded
                logger.warning("job_attempt_failed", attempt=attempt, error=type(error).__name__)
                if attempt < ATTEMPTS - 1:
                    await self._sleep(2**attempt)
        return None, False
