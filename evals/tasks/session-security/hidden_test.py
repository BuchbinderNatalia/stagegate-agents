# SPDX-License-Identifier: Apache-2.0
# Hidden acceptance tests: never shown to any session.
import sqlite3
from datetime import timedelta

from taskboard import create_app

from tests.conftest import Client

PW = "correct horse"


def sessions(db_path):
    return sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM sessions").fetchone()[0]


def test_default_lifetime_is_12_hours(alice: Client, clock):
    clock.advance(hours=11, minutes=59)
    assert alice.get("/api/me").status == 200
    clock.advance(minutes=1)
    assert alice.get("/api/me").status == 401


def test_expired_session_is_deleted(alice: Client, clock, db_path):
    assert sessions(db_path) == 1
    clock.advance(hours=13)
    assert alice.get("/api/tasks").status == 401
    assert sessions(db_path) == 0


def test_custom_lifetime(db_path, clock):
    client = Client(create_app(db_path, clock=clock, session_ttl=timedelta(minutes=5)))
    client.signup("alice")
    clock.advance(minutes=4)
    assert client.get("/api/me").status == 200
    clock.advance(minutes=1)
    assert client.get("/api/me").status == 401


def test_logout(alice: Client):
    r = alice.post("/api/logout")
    assert r.status == 204 and r.body == b""
    assert alice.get("/api/me").status == 401
    assert alice.post("/api/logout").status == 401


def test_password_change_revokes_all_own_sessions(client: Client):
    bob = client.signup("bob")
    first = client.signup("alice")
    second = client.post("/api/login", {"username": "alice", "password": PW}).json["token"]
    r = client.post(
        "/api/password", {"current_password": PW, "new_password": "new password 1"}, token=second
    )
    assert r.status == 204
    assert client.get("/api/me", token=first).status == 401
    assert client.get("/api/me", token=second).status == 401
    assert client.get("/api/me", token=bob).json["username"] == "bob"
    assert client.post("/api/login", {"username": "alice", "password": PW}).status == 401
    login = client.post("/api/login", {"username": "alice", "password": "new password 1"})
    assert login.status == 200


def test_password_change_failures(alice: Client):
    wrong = alice.post("/api/password", {"current_password": "nope nope", "new_password": "x" * 10})
    assert wrong.status == 403 and wrong.json["detail"]
    short = alice.post("/api/password", {"current_password": PW, "new_password": "short"})
    assert short.status == 400 and short.json["detail"]
    assert alice.post("/api/login", {"username": "alice", "password": PW}).status == 200


def test_routes_need_auth(client: Client):
    assert client.post("/api/logout").status == 401
    assert client.post("/api/password", {}).status == 401
