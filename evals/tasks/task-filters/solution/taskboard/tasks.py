# SPDX-License-Identifier: Apache-2.0
"""Task rules and queries. Every query is scoped to one user: nobody sees another's tasks."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from taskboard.auth import ValidationError

MAX_TITLE = 200


class NotFoundError(Exception):
    """No such task for this user (another user's task is reported the same way)."""


def _title(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("title must be a non-empty string")
    title = value.strip()
    if len(title) > MAX_TITLE:
        raise ValidationError(f"title must be at most {MAX_TITLE} characters")
    return title


def to_json(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "done": bool(row["done"]),
        "created_at": row["created_at"],
    }


STATUSES = {"all": None, "open": 0, "done": 1}
MAX_LIMIT = 100


def list_tasks(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    status: str = "all",
    q: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """One page of the user's tasks in id order, and how many match in total."""
    if status not in STATUSES:
        raise ValidationError("status must be all, open or done")
    if not 1 <= limit <= MAX_LIMIT:
        raise ValidationError(f"limit must be between 1 and {MAX_LIMIT}")
    if offset < 0:
        raise ValidationError("offset must not be negative")
    where, args = ["user_id = ?"], [user_id]
    if STATUSES[status] is not None:
        where.append("done = ?")
        args.append(STATUSES[status])
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("title LIKE ? ESCAPE '\\'")
        args.append(f"%{escaped}%")
    clause = " AND ".join(where)  # fixed fragments only; values are bound parameters
    total = conn.execute(f"SELECT COUNT(*) FROM tasks WHERE {clause}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM tasks WHERE {clause} ORDER BY id LIMIT ? OFFSET ?",
        [*args, limit, offset],
    ).fetchall()
    return {"items": [to_json(r) for r in rows], "total": total}


def get_task(conn: sqlite3.Connection, user_id: int, task_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id)
    ).fetchone()
    if row is None:
        raise NotFoundError(task_id)
    return to_json(row)


def create_task(conn: sqlite3.Connection, user_id: int, body: dict, now: datetime) -> dict:
    title = _title(body.get("title"))
    with conn:
        cur = conn.execute(
            "INSERT INTO tasks (user_id, title, done, created_at) VALUES (?, ?, 0, ?)",
            (user_id, title, now.isoformat()),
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
    unknown = set(body) - {"title", "done"}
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
