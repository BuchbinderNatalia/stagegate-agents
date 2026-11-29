# SPDX-License-Identifier: Apache-2.0
import pytest


@pytest.fixture
def board(alice):
    for title in ["Buy milk", "50% off", "snake_case", "Read"]:
        alice.post("/api/tasks", {"title": title})
    alice.patch("/api/tasks/4", {"done": True})
    return alice


def titles(r):
    return [t["title"] for t in r.json["items"]]


def test_status(board):
    assert titles(board.get("/api/tasks?status=done")) == ["Read"]
    assert board.get("/api/tasks?status=open").json["total"] == 3


def test_search_literal_wildcards(board):
    assert titles(board.get("/api/tasks?q=MILK")) == ["Buy milk"]
    assert titles(board.get("/api/tasks?q=%25")) == ["50% off"]
    assert titles(board.get("/api/tasks?q=_")) == ["snake_case"]


def test_page_and_total(board):
    r = board.get("/api/tasks?limit=2&offset=1")
    assert titles(r) == ["50% off", "snake_case"] and r.json["total"] == 4


@pytest.mark.parametrize("query", ["status=x", "limit=0", "limit=101", "limit=a", "offset=-1"])
def test_invalid(board, query):
    assert board.get(f"/api/tasks?{query}").status == 400
