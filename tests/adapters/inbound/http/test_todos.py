from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


def create(client: TestClient, title: str = "Todo") -> dict[str, object]:
    """Create a todo and return its body."""
    response = client.post("/api/v1/todos", json={"id": str(uuid4()), "title": title})
    assert response.status_code == 201
    body: dict[str, object] = response.json()
    return body


def test_create_is_idempotent_by_client_id(local_client: TestClient) -> None:
    payload = {"id": str(uuid4()), "title": "Todo", "description": "details"}

    created = local_client.post("/api/v1/todos", json=payload)
    retried = local_client.post("/api/v1/todos", json=payload)
    conflict = local_client.post("/api/v1/todos", json={**payload, "title": "Other"})

    assert created.status_code == 201
    assert created.json()["status"] == "open"
    assert created.json()["version"] == 1
    assert retried.status_code == 200
    assert retried.json() == created.json()
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "CONFLICT"


def test_create_rejects_unknown_fields_and_invalid_titles(local_client: TestClient) -> None:
    unknown = local_client.post("/api/v1/todos", json={"id": str(uuid4()), "title": "x", "x": 1})
    blank = local_client.post("/api/v1/todos", json={"id": str(uuid4()), "title": "  "})

    assert unknown.status_code == 422
    assert blank.status_code == 422
    assert blank.json()["code"] == "INVALID_INPUT"


def test_complete_requires_the_current_version(local_client: TestClient) -> None:
    todo = create(local_client)
    url = f"/api/v1/todos/{todo['id']}/complete"

    stale = local_client.post(url, json={"expected_version": 2})
    done = local_client.post(url, json={"expected_version": 1})
    again = local_client.post(url, json={"expected_version": 2})

    assert stale.status_code == 409
    assert stale.json()["code"] == "CONFLICT"
    assert done.status_code == 200
    assert (done.json()["status"], done.json()["version"]) == ("done", 2)
    assert again.status_code == 409
    assert again.json()["code"] == "INVALID_STATE"


def test_read_returns_the_todo_or_404(local_client: TestClient) -> None:
    todo = create(local_client)

    assert local_client.get(f"/api/v1/todos/{todo['id']}").json() == todo
    missing = local_client.get(f"/api/v1/todos/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"
    assert (
        local_client.post(
            f"/api/v1/todos/{uuid4()}/complete", json={"expected_version": 1}
        ).status_code
        == 404
    )


def test_list_paginates_and_filters(local_client: TestClient) -> None:
    first, second, third = (create(local_client, title) for title in "abc")
    local_client.post(f"/api/v1/todos/{second['id']}/complete", json={"expected_version": 1})

    page = local_client.get("/api/v1/todos", params={"limit": 2}).json()
    last = local_client.get("/api/v1/todos", params={"offset": 2, "limit": 2}).json()
    open_todos = local_client.get("/api/v1/todos", params={"status": "open"}).json()

    assert [todo["title"] for todo in page["items"]] == ["a", "b"]
    assert (page["offset"], page["limit"], page["has_more"]) == (0, 2, True)
    assert [todo["id"] for todo in last["items"]] == [third["id"]]
    assert last["has_more"] is False
    assert [todo["id"] for todo in open_todos["items"]] == [first["id"], third["id"]]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_list_rejects_invalid_pages(local_client: TestClient, params: dict[str, int]) -> None:
    assert local_client.get("/api/v1/todos", params=params).status_code == 422


def test_summary_job_counts_todos_for_its_owner(local_client: TestClient) -> None:
    create(local_client)
    job_id = str(uuid4())

    requested = local_client.post("/api/v1/todo-summaries", json={"id": job_id})
    read = local_client.get(f"/api/v1/todo-summaries/{job_id}")

    assert requested.status_code == 202
    assert requested.json() == {
        "id": job_id,
        "status": "succeeded",
        "result": {"open": 1, "done": 0},
    }
    assert read.json() == requested.json()
    assert local_client.get(f"/api/v1/todo-summaries/{uuid4()}").status_code == 404


def test_applications_do_not_share_todos(local_client: TestClient, client: TestClient) -> None:
    todo = create(local_client)

    assert local_client.get(f"/api/v1/todos/{todo['id']}").status_code == 200
    assert client.get(f"/api/v1/todos/{todo['id']}").status_code == 401
