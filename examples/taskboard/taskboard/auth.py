# SPDX-License-Identifier: Apache-2.0
"""Users, password hashing and session tokens.

Passwords are hashed with scrypt and a random salt. Session tokens are random and only
their SHA-256 hash is stored, so a copy of the database can't be used to log in.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime

USERNAME = re.compile(r"^[a-z0-9_]{3,32}$")
MIN_PASSWORD = 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


class AuthError(Exception):
    """Wrong credentials or an unknown/invalid token."""


class ValidationError(ValueError):
    """Input that breaks a documented rule; the message is safe to show to the client."""


class ConflictError(Exception):
    """The resource already exists."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
    return hmac.compare_digest(digest.hex(), digest_hex)


def validate_password(password: object) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ValidationError(f"password must be at least {MIN_PASSWORD} characters")
    return password


def create_user(
    conn: sqlite3.Connection, username: object, password: object, now: datetime
) -> dict:
    if not isinstance(username, str) or not USERNAME.match(username):
        raise ValidationError("username must be 3-32 characters: lowercase letters, digits, _")
    validate_password(password)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, hash_password(password), now.isoformat()),
            )
    except sqlite3.IntegrityError as exc:
        raise ConflictError("username already taken") from exc
    return {"id": cur.lastrowid, "username": username}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def login(conn: sqlite3.Connection, username: object, password: object, now: datetime) -> str:
    """Return a new session token, or raise AuthError (same error for user and password)."""
    row = None
    if isinstance(username, str):
        row = conn.execute(
            "SELECT id, password_hash FROM users WHERE username = ?", (username,)
        ).fetchone()
    if (
        row is None
        or not isinstance(password, str)
        or not verify_password(password, row["password_hash"])
    ):
        raise AuthError("invalid username or password")
    token = secrets.token_urlsafe(32)
    with conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at) VALUES (?, ?, ?)",
            (_token_hash(token), row["id"], now.isoformat()),
        )
    return token


def user_for_token(conn: sqlite3.Connection, token: str) -> dict:
    row = conn.execute(
        "SELECT u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ?",
        (_token_hash(token),),
    ).fetchone()
    if row is None:
        raise AuthError("invalid or expired token")
    return {"id": row["id"], "username": row["username"]}
