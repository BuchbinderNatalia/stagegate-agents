# SPDX-License-Identifier: Apache-2.0
import sqlite3

import pytest
from taskboard import create_app, db


def test_upgrade_from_version_1(tmp_path, clock):
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute("INSERT INTO users VALUES (1, 'alice', 'x', '2025-01-01')")
    conn.execute("INSERT INTO tasks VALUES (1, 1, 'kept', 0, '2025-01-01')")
    conn.commit()
    create_app(path, clock=clock)
    conn = db.connect(path)
    assert db.schema_version(conn) == 2
    assert conn.execute("SELECT title, due_date FROM tasks").fetchone()[:] == ("kept", None)


def test_set_keep_clear(alice):
    alice.post("/api/tasks", {"title": "a", "due_date": "2026-02-01"})
    assert alice.patch("/api/tasks/1", {"title": "b"}).json["due_date"] == "2026-02-01"
    assert alice.patch("/api/tasks/1", {"due_date": None}).json["due_date"] is None


@pytest.mark.parametrize("value", ["2026-02-30", "20260201", "2026-2-1", 5])
def test_invalid(alice, value):
    assert alice.post("/api/tasks", {"title": "a", "due_date": value}).status == 400


def test_overdue(alice, clock):
    alice.post("/api/tasks", {"title": "late", "due_date": "2026-01-14"})
    alice.post("/api/tasks", {"title": "today", "due_date": "2026-01-15"})
    assert [t["title"] for t in alice.get("/api/tasks?overdue=true").json["items"]] == ["late"]
    clock.advance(days=1)
    assert alice.get("/api/tasks?overdue=true").json["total"] == 2
    assert alice.get("/api/tasks?overdue=1").status == 400
