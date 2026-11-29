# SPDX-License-Identifier: Apache-2.0
from tests.conftest import Client


def test_create_and_list(alice: Client) -> None:
    r = alice.post("/api/tasks", {"title": "  Buy milk "})
    assert r.status == 201
    assert r.json == {
        "id": 1,
        "title": "Buy milk",
        "done": False,
        "created_at": r.json["created_at"],
        "due_date": None,
    }
    alice.post("/api/tasks", {"title": "Call mum"})
    listing = alice.get("/api/tasks").json
    assert listing["total"] == 2 and [t["title"] for t in listing["items"]] == [
        "Buy milk",
        "Call mum",
    ]


def test_created_at_comes_from_the_clock(alice: Client, clock) -> None:
    assert alice.post("/api/tasks", {"title": "x"}).json["created_at"] == clock.now.isoformat()


def test_title_validation(alice: Client) -> None:
    for body in ({}, {"title": ""}, {"title": "   "}, {"title": 5}, {"title": "x" * 201}):
        assert alice.post("/api/tasks", body).status == 400, body


def test_update(alice: Client) -> None:
    alice.post("/api/tasks", {"title": "Buy milk"})
    r = alice.patch("/api/tasks/1", {"done": True, "title": "Buy oat milk"})
    assert r.status == 200 and r.json["done"] is True and r.json["title"] == "Buy oat milk"
    assert alice.get("/api/tasks/1").json["done"] is True


def test_update_validation(alice: Client) -> None:
    alice.post("/api/tasks", {"title": "Buy milk"})
    assert alice.patch("/api/tasks/1", {"done": "yes"}).status == 400
    assert alice.patch("/api/tasks/1", {"colour": "red"}).status == 400
    assert alice.patch("/api/tasks/1", {"title": ""}).status == 400


def test_tasks_are_private(client: Client) -> None:
    client.signup("alice")
    client.post("/api/tasks", {"title": "alice's"})
    client.signup("bob")
    assert client.get("/api/tasks").json == {"items": [], "total": 0}
    assert client.get("/api/tasks/1").status == 404
    assert client.patch("/api/tasks/1", {"done": True}).status == 404


def test_missing_task(alice: Client) -> None:
    assert alice.get("/api/tasks/99").status == 404


def test_bad_json(alice: Client) -> None:
    assert alice.request("POST", "/api/tasks", raw=b"{not json").status == 400
    assert alice.post("/api/tasks", ["a list"]).status == 400
