# SPDX-License-Identifier: Apache-2.0
"""SQLite access and schema migrations.

The schema version lives in `PRAGMA user_version`. MIGRATIONS[i] moves the schema from
version i to version i + 1, so the current version is len(MIGRATIONS). Add a migration by
appending to the list; never edit one that has shipped.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

MIGRATIONS: list[str] = [
    # 0 -> 1: users, sessions, tasks
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL
    );
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX tasks_user ON tasks(user_id);
    """,
    # 1 -> 2: `status` replaces `done`. SQLite can't change a column's constraints in place,
    # so the table is rebuilt: copy with the backfill, drop the old one, rename, re-index.
    """
    CREATE TABLE tasks_v2 (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'todo'
            CHECK (status IN ('todo', 'in_progress', 'done')),
        created_at TEXT NOT NULL
    );
    INSERT INTO tasks_v2 (id, user_id, title, status, created_at)
        SELECT id, user_id, title, CASE done WHEN 1 THEN 'done' ELSE 'todo' END, created_at
        FROM tasks;
    DROP TABLE tasks;
    ALTER TABLE tasks_v2 RENAME TO tasks;
    CREATE INDEX tasks_user ON tasks(user_id);
    """,
]


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every pending migration, each in its own transaction. Returns the new version."""
    version = schema_version(conn)
    for target in range(version + 1, len(MIGRATIONS) + 1):
        conn.executescript(
            f"BEGIN;\n{MIGRATIONS[target - 1]}\nPRAGMA user_version = {target};\nCOMMIT;"
        )
    return schema_version(conn)
