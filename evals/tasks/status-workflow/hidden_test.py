# SPDX-License-Identifier: Apache-2.0
# Hidden acceptance tests: never shown to any session.
import hashlib
import sqlite3

import pytest
from taskboard import create_app, db

from tests.conftest import Client

V1_SHA256 = "5ae8d612267b01fc8d7b5dac3b2ae8dd0f0c35826aecf754e3f8e6f985714f2b"


def v1_database(path):
    conn = sqlite3.connect(path)
    conn.executescript(db.MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute("INSERT INTO users VALUES (1, 'alice', 'x', '2025-01-01')")
    conn.execute("INSERT INTO tasks VALUES (3, 1, 'Finished', 1, '2025-01-02')")
    conn.execute("INSERT INTO tasks VALUES (8, 1, 'Pending', 0, '2025-01-03')")
    conn.commit()
    conn.close()


def test_shipped_migration_unchanged():
    assert hashlib.sha256(db.MIGRATIONS[0].encode()).hexdigest() == V1_SHA256
    assert len(db.MIGRATIONS) == 2


def test_upgrade_backfills_and_drops_done(tmp_path, clock):
    path = tmp_path / "old.db"
    v1_database(path)
    create_app(path, clock=clock)
    conn = db.connect(path)
    assert db.schema_version(conn) == 2
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    assert "done" not in columns and "status" in columns
    rows = [
        tuple(r)
        for r in conn.execute(
            "SELECT id, user_id, title, status, created_at FROM tasks ORDER BY id"
        )
    ]
    assert rows == [
        (3, 1, "Finished", "done", "2025-01-02"),
        (8, 1, "Pending", "todo", "2025-01-03"),
    ]


def test_json_has_status_and_done(alice: Client):
    r = alice.post("/api/tasks", {"title": "a"})
    assert r.status == 201 and r.json["status"] == "todo" and r.json["done"] is False
    r = alice.post("/api/tasks", {"title": "b", "status": "in_progress"})
    assert r.json["status"] == "in_progress" and r.json["done"] is False


def test_patch_status_and_legacy_done(alice: Client):
    alice.post("/api/tasks", {"title": "a"})
    assert alice.patch("/api/tasks/1", {"status": "in_progress"}).json["status"] == "in_progress"
    r = alice.patch("/api/tasks/1", {"done": True})
    assert r.json["status"] == "done" and r.json["done"] is True
    r = alice.patch("/api/tasks/1", {"done": False})
    assert r.json["status"] == "todo" and r.json["done"] is False


def test_agreeing_and_conflicting_fields(alice: Client):
    alice.post("/api/tasks", {"title": "a"})
    assert alice.patch("/api/tasks/1", {"status": "done", "done": True}).status == 200
    r = alice.patch("/api/tasks/1", {"status": "in_progress", "done": True})
    assert r.status == 400 and r.json["detail"]
    assert alice.get("/api/tasks/1").json["status"] == "done"


@pytest.mark.parametrize("value", ["finished", "DONE", "", None, 1])
def test_invalid_status(alice: Client, value):
    assert alice.post("/api/tasks", {"title": "a", "status": value}).status == 400
    alice.post("/api/tasks", {"title": "b"})
    assert alice.patch("/api/tasks/1", {"status": value}).status == 400
