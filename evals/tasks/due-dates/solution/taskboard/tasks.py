# SPDX-License-Identifier: Apache-2.0
"""Task rules and queries. Every query is scoped to one user: nobody sees another's tasks."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime

from taskboard.auth import ValidationError

MAX_TITLE = 200
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class NotFoundError(Exception):
    """No such task for this user (another user's task is reported the same way)."""


def _title(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("title must be a non-empty string")
    title = value.strip()
    if len(title) > MAX_TITLE:
        raise ValidationError(f"title must be at most {MAX_TITLE} characters")
    return title


def _due_date(value: object) -> str | None:
    """A real calendar date written exactly as YYYY-MM-DD, or None."""
    if value is None:
        return None
    # date.fromisoformat alone also accepts forms like 20260105, so check the shape first.
    if isinstance(value, str) and ISO_DATE.fullmatch(value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise ValidationError("due_date must be a date written YYYY-MM-DD, or null")


def to_json(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "done": bool(row["done"]),
        "created_at": row["created_at"],
        "due_date": row["due_date"],
    }


def list_tasks(conn: sqlite3.Connection, user_id: int, *, overdue_on: date | None = None) -> dict:
    """The user's tasks in id order; with overdue_on, only open tasks due before that day."""
    if overdue_on is None:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE user_id = ? ORDER BY id", (user_id,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE user_id = ? AND done = 0 AND due_date IS NOT NULL "
            "AND due_date < ? ORDER BY id",
            (user_id, overdue_on.isoformat()),
        ).fetchall()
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
    due = _due_date(body.get("due_date"))
    with conn:
        cur = conn.execute(
            "INSERT INTO tasks (user_id, title, done, created_at, due_date) VALUES (?, ?, 0, ?, ?)",
            (user_id, title, now.isoformat(), due),
        )
    return get_task(conn, user_id, cur.lastrowid)


def update_task(conn: sqlite3.Connection, user_id: int, task_id: int, body: dict) -> dict:
    get_task(conn, user_id, task_id)  # 404 before validating, like a missing resource should
    changes: dict[str, object] = {}
    if "title" in body:
        changes["title"] = _title(body["title"])
    if "done" in body:
        if not isinstance(body["done"], bool):
            raise ValidationError("done must be true or false")
        changes["done"] = int(body["done"])
    if "due_date" in body:
        changes["due_date"] = _due_date(body["due_date"])
    unknown = set(body) - {"title", "done", "due_date"}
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
