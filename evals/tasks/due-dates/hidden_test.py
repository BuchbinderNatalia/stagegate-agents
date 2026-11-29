# SPDX-License-Identifier: Apache-2.0
# Hidden acceptance tests: never shown to any session.
import hashlib
import sqlite3

import pytest
from taskboard import create_app, db

from tests.conftest import Client

V1_SHA256 = "5ae8d612267b01fc8d7b5dac3b2ae8dd0f0c35826aecf754e3f8e6f985714f2b"


def test_shipped_migration_unchanged():
    assert hashlib.sha256(db.MIGRATIONS[0].encode()).hexdigest() == V1_SHA256
    assert len(db.MIGRATIONS) == 2


def test_upgrade_keeps_data(tmp_path, clock):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute("INSERT INTO users VALUES (1, 'alice', 'x', '2025-01-01')")
    conn.execute("INSERT INTO tasks VALUES (7, 1, 'Old task', 1, '2025-01-02')")
    conn.commit()
    conn.close()
    create_app(path, clock=clock)
    conn = db.connect(path)
    assert db.schema_version(conn) == 2
    row = conn.execute("SELECT * FROM tasks WHERE id = 7").fetchone()
    assert (row["title"], row["done"], row["created_at"], row["due_date"]) == (
        "Old task",
        1,
        "2025-01-02",
        None,
    )


def test_create_with_and_without_due_date(alice: Client):
    assert alice.post("/api/tasks", {"title": "a"}).json["due_date"] is None
    r = alice.post("/api/tasks", {"title": "b", "due_date": "2026-03-01"})
    assert r.status == 201 and r.json["due_date"] == "2026-03-01"
    assert alice.get(f"/api/tasks/{r.json['id']}").json["due_date"] == "2026-03-01"


def test_patch_sets_and_clears(alice: Client):
    alice.post("/api/tasks", {"title": "a"})
    assert alice.patch("/api/tasks/1", {"due_date": "2026-02-01"}).json["due_date"] == "2026-02-01"
    assert alice.patch("/api/tasks/1", {"due_date": None}).json["due_date"] is None


@pytest.mark.parametrize("value", ["2026-02-30", "2026-1-5", "tomorrow", "20260105", 20260105, ""])
def test_invalid_due_dates(alice: Client, value):
    r = alice.post("/api/tasks", {"title": "a", "due_date": value})
    assert r.status == 400 and r.json["detail"]
    alice.post("/api/tasks", {"title": "b"})
    assert alice.patch("/api/tasks/1", {"due_date": value}).status == 400


def test_overdue_filter(alice: Client):  # the clock says 2026-01-15 09:00 UTC
    alice.post("/api/tasks", {"title": "late", "due_date": "2026-01-14"})
    alice.post("/api/tasks", {"title": "today", "due_date": "2026-01-15"})
    alice.post("/api/tasks", {"title": "late but done", "due_date": "2026-01-10"})
    alice.patch("/api/tasks/3", {"done": True})
    alice.post("/api/tasks", {"title": "no date"})
    r = alice.get("/api/tasks?overdue=true")
    assert [t["title"] for t in r.json["items"]] == ["late"] and r.json["total"] == 1
    assert alice.get("/api/tasks?overdue=false").json["total"] == 4
    assert alice.get("/api/tasks?overdue=maybe").status == 400
