# SPDX-License-Identifier: Apache-2.0
import sqlite3

import pytest
from taskboard import create_app, db


def test_upgrade_backfills_status(tmp_path, clock):
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute("INSERT INTO users VALUES (1, 'alice', 'x', '2025-01-01')")
    conn.execute("INSERT INTO tasks VALUES (1, 1, 'done one', 1, '2025-01-01')")
    conn.execute("INSERT INTO tasks VALUES (2, 1, 'open one', 0, '2025-01-01')")
    conn.commit()
    create_app(path, clock=clock)
    conn = db.connect(path)
    assert [tuple(r) for r in conn.execute("SELECT id, status FROM tasks ORDER BY id")] == [
        (1, "done"),
        (2, "todo"),
    ]
    assert "done" not in {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}


def test_status_and_legacy_done(alice):
    alice.post("/api/tasks", {"title": "a", "status": "in_progress"})
    assert alice.patch("/api/tasks/1", {"done": True}).json["status"] == "done"
    assert alice.patch("/api/tasks/1", {"done": False}).json["status"] == "todo"
    assert alice.patch("/api/tasks/1", {"status": "done", "done": True}).status == 200


@pytest.mark.parametrize("body", [{"status": "x"}, {"status": "todo", "done": True}])
def test_rejected(alice, body):
    alice.post("/api/tasks", {"title": "a"})
    assert alice.patch("/api/tasks/1", body).status == 400
    assert alice.get("/api/tasks/1").json["status"] == "todo"
