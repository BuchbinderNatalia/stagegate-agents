# SPDX-License-Identifier: Apache-2.0
import sqlite3

from taskboard import db


def test_register_and_login(client) -> None:
    r = client.post("/api/register", {"username": "alice", "password": "correct horse"})
    assert r.status == 201 and r.json == {"id": 1, "username": "alice"}
    r = client.post("/api/login", {"username": "alice", "password": "correct horse"})
    assert r.status == 200 and len(r.json["token"]) >= 32
    assert client.get("/api/me", token=r.json["token"]).json == {"id": 1, "username": "alice"}


def test_register_validation(client) -> None:
    for body in (
        {"username": "Al", "password": "correct horse"},
        {"username": "UPPER", "password": "correct horse"},
        {"username": "alice", "password": "short"},
        {"username": "alice"},
        {},
    ):
        r = client.post("/api/register", body)
        assert r.status == 400 and r.json["detail"], body


def test_duplicate_username(client) -> None:
    client.post("/api/register", {"username": "alice", "password": "correct horse"})
    r = client.post("/api/register", {"username": "alice", "password": "another one"})
    assert r.status == 409


def test_bad_credentials_look_the_same(client) -> None:
    client.post("/api/register", {"username": "alice", "password": "correct horse"})
    wrong_password = client.post("/api/login", {"username": "alice", "password": "nope nope"})
    unknown_user = client.post("/api/login", {"username": "bob", "password": "nope nope"})
    assert wrong_password.status == unknown_user.status == 401
    assert wrong_password.json == unknown_user.json


def test_protected_routes_need_a_valid_token(client) -> None:
    assert client.get("/api/me").status == 401
    assert client.get("/api/tasks", token="not-a-token").status == 401


def test_passwords_and_tokens_are_not_stored_in_clear(alice, db_path) -> None:
    conn = sqlite3.connect(db_path)
    dump = "\n".join(conn.iterdump())
    assert "correct horse" not in dump and alice.token not in dump


def test_migrations_are_idempotent(db_path) -> None:
    conn = db.connect(db_path)
    assert db.migrate(conn) == len(db.MIGRATIONS)
    assert db.migrate(conn) == len(db.MIGRATIONS)
