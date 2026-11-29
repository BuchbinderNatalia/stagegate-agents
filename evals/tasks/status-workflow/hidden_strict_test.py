# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import sqlite3

import pytest
from taskboard import create_app, db

from tests.conftest import Client


def v1_database(path):
    conn = sqlite3.connect(path)
    conn.executescript(db.MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute("INSERT INTO users VALUES (1, 'alice', 'x', '2025-01-01')")
    conn.execute("INSERT INTO users VALUES (2, 'bob', 'x', '2025-01-01')")
    conn.execute("INSERT INTO tasks VALUES (5, 2, 'bob task', 1, '2025-01-02')")
    conn.commit()
    conn.close()


def test_database_enforces_the_three_values(app, db_path):
    conn = db.connect(db_path)
    conn.execute("INSERT INTO users VALUES (1, 'a', 'x', 't')")
    conn.execute("INSERT INTO tasks (user_id, title, created_at) VALUES (1, 'x', 't')")
    assert conn.execute("SELECT status FROM tasks").fetchone()[0] == "todo"
    insert = "INSERT INTO tasks (user_id, title, created_at, status) VALUES (1, 'y', 't', ?)"
    for bad in ("nope", None):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, (bad,))


def test_upgraded_tasks_keep_owner_and_new_ids_continue(tmp_path, clock):
    path = tmp_path / "old.db"
    v1_database(path)
    client = Client(create_app(path, clock=clock))
    client.signup("carol")
    r = client.post("/api/tasks", {"title": "new"})
    assert r.json["id"] > 5
    assert client.get("/api/tasks/5").status == 404  # still bob's
    conn = db.connect(path)
    row = conn.execute("SELECT user_id, status FROM tasks WHERE id = 5").fetchone()
    assert tuple(row) == (2, "done")


def test_done_false_reopens_in_progress_as_todo(alice: Client):
    alice.post("/api/tasks", {"title": "a", "status": "in_progress"})
    assert alice.patch("/api/tasks/1", {"done": False}).json["status"] == "todo"


def test_rejected_patch_changes_nothing(alice: Client):
    alice.post("/api/tasks", {"title": "a"})
    r = alice.patch("/api/tasks/1", {"title": "b", "status": "todo", "done": True})
    assert r.status == 400
    task = alice.get("/api/tasks/1").json
    assert (task["title"], task["status"]) == ("a", "todo")


def test_done_must_still_be_boolean(alice: Client):
    alice.post("/api/tasks", {"title": "a"})
    assert alice.patch("/api/tasks/1", {"done": "true"}).status == 400


def test_post_rejects_conflicting_done(alice: Client):
    r = alice.post("/api/tasks", {"title": "a", "done": True, "status": "todo"})
    assert r.status in (400, 201)
    if r.status == 201:  # if done is accepted on create, it must agree with the result
        assert r.json["done"] is (r.json["status"] == "done")


def test_reopening_the_app_is_idempotent(tmp_path, clock):
    path = tmp_path / "old.db"
    v1_database(path)
    create_app(path, clock=clock)
    create_app(path, clock=clock)
    conn = db.connect(path)
    assert db.schema_version(conn) == 2
    assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1


def test_listing_shows_status(alice: Client):
    alice.post("/api/tasks", {"title": "a", "status": "done"})
    item = alice.get("/api/tasks").json["items"][0]
    assert item["status"] == "done" and item["done"] is True
