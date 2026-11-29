# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import pytest
from taskboard import create_app, db

from tests.conftest import Client


def test_patch_without_due_date_keeps_it(alice: Client):
    alice.post("/api/tasks", {"title": "a", "due_date": "2026-05-05"})
    r = alice.patch("/api/tasks/1", {"title": "renamed", "done": True})
    assert r.json["due_date"] == "2026-05-05"


def test_overdue_follows_the_clock(alice: Client, clock):
    alice.post("/api/tasks", {"title": "today", "due_date": "2026-01-15"})
    clock.advance(hours=14, minutes=59)  # 23:59 UTC on the 15th
    assert alice.get("/api/tasks?overdue=true").json["total"] == 0
    clock.advance(minutes=1)  # midnight: the 16th
    assert alice.get("/api/tasks?overdue=true").json["total"] == 1


@pytest.mark.parametrize("value", ["2028-02-29", "2026-12-31", "0001-01-01"])
def test_valid_edge_dates(alice: Client, value):
    assert alice.post("/api/tasks", {"title": "a", "due_date": value}).json["due_date"] == value


@pytest.mark.parametrize("value", ["2026-02-29", "2026-13-01", "2026-01-15T00:00", " 2026-01-15"])
def test_invalid_edge_dates(alice: Client, value):
    assert alice.post("/api/tasks", {"title": "a", "due_date": value}).status == 400


def test_invalid_patch_changes_nothing(alice: Client):
    alice.post("/api/tasks", {"title": "a", "due_date": "2026-05-05"})
    assert alice.patch("/api/tasks/1", {"title": "b", "due_date": "nope"}).status == 400
    task = alice.get("/api/tasks/1").json
    assert task["title"] == "a" and task["due_date"] == "2026-05-05"


def test_reopening_the_app_is_idempotent(db_path, clock):
    create_app(db_path, clock=clock)
    create_app(db_path, clock=clock)
    assert db.schema_version(db.connect(db_path)) == 2


def test_overdue_respects_privacy(client: Client):
    client.signup("alice")
    client.post("/api/tasks", {"title": "alice late", "due_date": "2020-01-01"})
    client.signup("bob")
    assert client.get("/api/tasks?overdue=true").json == {"items": [], "total": 0}
