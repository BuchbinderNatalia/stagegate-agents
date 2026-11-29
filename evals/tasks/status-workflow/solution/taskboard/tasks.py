# SPDX-License-Identifier: Apache-2.0
"""Task rules and queries. Every query is scoped to one user: nobody sees another's tasks."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from taskboard.auth import ValidationError

MAX_TITLE = 200
STATUSES = ("todo", "in_progress", "done")


class NotFoundError(Exception):
    """No such task for this user (another user's task is reported the same way)."""


def _title(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("title must be a non-empty string")
    title = value.strip()
    if len(title) > MAX_TITLE:
        raise ValidationError(f"title must be at most {MAX_TITLE} characters")
    return title


def _status(body: dict, current: str) -> str:
    """The status a request asks for. `done` is the legacy field: true = done, false = todo."""
    status = current
    if "status" in body:
        if body["status"] not in STATUSES:
            raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
        status = body["status"]
    if "done" in body:
        if not isinstance(body["done"], bool):
            raise ValidationError("done must be true or false")
        legacy = "done" if body["done"] else "todo"
        if "status" in body and (status == "done") != body["done"]:
            raise ValidationError("status and done disagree")
        if "status" not in body:
            status = legacy
    return status


def to_json(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "status": row["status"],
        "done": row["status"] == "done",
        "created_at": row["created_at"],
    }


def list_tasks(conn: sqlite3.Connection, user_id: int) -> dict:
    rows = conn.execute("SELECT * FROM tasks WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
    return {"items": [to_json(r) for r in rows], "total": len(rows)}


def get_task(conn: sqlite3.Connection, user_id: int, task_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id)
    ).fetchone()
    if row is None:
        raise NotFoundError(task_id)
    return to_json(row)


def create_task(conn: sqlite3.Connection, user_id: int, body: dict, now: datetime) -> dict:
    title = _title(body.get("title"))
    status = _status(body, "todo")
    with conn:
        cur = conn.execute(
            "INSERT INTO tasks (user_id, title, status, created_at) VALUES (?, ?, ?, ?)",
            (user_id, title, status, now.isoformat()),
        )
    return get_task(conn, user_id, cur.lastrowid)


def update_task(conn: sqlite3.Connection, user_id: int, task_id: int, body: dict) -> dict:
    current = get_task(conn, user_id, task_id)  # 404 before validating
    changes: dict[str, object] = {}
    if "title" in body:
        changes["title"] = _title(body["title"])
    if "status" in body or "done" in body:
        changes["status"] = _status(body, current["status"])
    unknown = set(body) - {"title", "status", "done"}
    if unknown:
        raise ValidationError(f"unknown fields: {', '.join(sorted(unknown))}")
    if changes:
        # Column names come from the fixed set above, never from the request.
        assignments = ", ".join(f"{column} = ?" for column in changes)
        with conn:
            conn.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ? AND user_id = ?",
                (*changes.values(), task_id, user_id),
            )
    return get_task(conn, user_id, task_id)
