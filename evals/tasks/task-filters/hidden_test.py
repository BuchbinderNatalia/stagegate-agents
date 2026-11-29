# SPDX-License-Identifier: Apache-2.0
# Hidden acceptance tests: never shown to any session.
import pytest

TITLES = ["Buy milk", "Call MUM", "buy bread", "Write report", "Milkshake"]


@pytest.fixture
def board(alice):
    for title in TITLES:
        alice.post("/api/tasks", {"title": title})
    alice.patch("/api/tasks/2", {"done": True})
    alice.patch("/api/tasks/5", {"done": True})
    return alice


def titles(r):
    return [t["title"] for t in r.json["items"]]


def test_default_lists_everything(board):
    r = board.get("/api/tasks")
    assert r.status == 200 and r.json["total"] == 5 and titles(r) == TITLES


def test_status_filter(board):
    assert titles(board.get("/api/tasks?status=open")) == ["Buy milk", "buy bread", "Write report"]
    assert titles(board.get("/api/tasks?status=done")) == ["Call MUM", "Milkshake"]
    assert board.get("/api/tasks?status=all").json["total"] == 5


def test_text_search_is_case_insensitive(board):
    r = board.get("/api/tasks?q=MILK")
    assert titles(r) == ["Buy milk", "Milkshake"] and r.json["total"] == 2
    assert titles(board.get("/api/tasks?q=buy&status=open")) == ["Buy milk", "buy bread"]


def test_pagination_and_total(board):
    r = board.get("/api/tasks?limit=2&offset=1")
    assert titles(r) == ["Call MUM", "buy bread"] and r.json["total"] == 5


def test_default_limit_is_50(alice):
    for i in range(51):
        alice.post("/api/tasks", {"title": f"t{i}"})
    r = alice.get("/api/tasks")
    assert len(r.json["items"]) == 50 and r.json["total"] == 51


@pytest.mark.parametrize(
    "query", ["status=finished", "limit=0", "limit=abc", "offset=-1", "limit=101"]
)
def test_invalid_values(board, query):
    r = board.get(f"/api/tasks?{query}")
    assert r.status == 400 and r.json["detail"]


def test_only_own_tasks(board):
    board.signup("bob")
    board.post("/api/tasks", {"title": "Buy milk too"})
    r = board.get("/api/tasks?q=milk")
    assert r.json == {"items": r.json["items"], "total": 1}
