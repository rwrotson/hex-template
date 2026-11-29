from uuid import uuid4

from app.adapters.inbound.http.auth import Authenticator, LocalAuthenticator, RejectingAuthenticator
from app.adapters.inbound.http.health import ReadinessProbe
from app.application.todos.ports import TodoSummaryJobs
from app.application.todos.use_cases import CreateTodo
from app.bootstrap.ioc import make_container
from app.config import AuthSettings, Settings


async def test_authenticator_follows_settings() -> None:
    closed = make_container(Settings(environment="test"))
    local = make_container(Settings(environment="test", auth=AuthSettings(disabled=True)))

    assert isinstance(await closed.get(Authenticator), RejectingAuthenticator)
    assert isinstance(await local.get(Authenticator), LocalAuthenticator)
    await closed.close()
    await local.close()


async def test_memory_components_share_state_within_one_container() -> None:
    container = make_container(Settings(environment="test"))

    async with container() as request:
        create = await request.get(CreateTodo)
        await create(uuid4(), "Todo", None)
    jobs = await container.get(TodoSummaryJobs)
    job = await jobs.request(uuid4(), "owner")

    assert job.result == {"open": 1, "done": 0}
    assert await (await container.get(ReadinessProbe)).status() == {}
    await container.close()
