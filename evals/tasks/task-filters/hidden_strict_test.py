# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import pytest


@pytest.fixture
def board(alice):
    for title in ["100% done", "a_b", "axb", "plain", "Ünïcode"]:
        alice.post("/api/tasks", {"title": title})
    return alice


def titles(r):
    return [t["title"] for t in r.json["items"]]


def test_percent_and_underscore_are_literal(board):
    assert titles(board.get("/api/tasks?q=%25")) == ["100% done"]
    assert titles(board.get("/api/tasks?q=_")) == ["a_b"]


def test_empty_q_matches_everything(board):
    assert board.get("/api/tasks?q=").json["total"] == 5


def test_limit_bounds(board):
    assert board.get("/api/tasks?limit=100").status == 200
    assert board.get("/api/tasks?limit=1").status == 200
    assert board.get("/api/tasks?limit=1.5").status == 400


def test_offset_past_the_end_keeps_total(board):
    r = board.get("/api/tasks?offset=10")
    assert r.status == 200 and r.json == {"items": [], "total": 5}


def test_unknown_parameters_are_ignored(board):
    assert board.get("/api/tasks?sort=desc&page=2").json["total"] == 5


def test_total_respects_every_filter(board):
    board.patch("/api/tasks/2", {"done": True})
    r = board.get("/api/tasks?q=b&status=open&limit=1")
    assert titles(r) == ["axb"] and r.json["total"] == 1


def test_invalid_values_still_need_auth(board):
    assert board.get("/api/tasks?status=bad", token="nope").status == 401


@pytest.mark.parametrize("arg", ["limit", "offset"])
def test_very_long_numbers_are_a_client_error_not_a_crash(board, arg):
    # Python 3.11+ int() refuses strings over 4300 digits with a plain ValueError.
    for value in ["9" * 5000, "-" + "9" * 5000]:
        assert board.get(f"/api/tasks?{arg}={value}").status in (200, 400)
