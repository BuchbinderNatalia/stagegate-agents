# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import sqlite3

from tests.conftest import Client

PW = "correct horse"


def test_logout_revokes_only_that_token(alice: Client):
    other = alice.post("/api/login", {"username": "alice", "password": PW}).json["token"]
    assert alice.post("/api/logout").status == 204
    assert alice.get("/api/me", token=other).status == 200


def test_failed_password_changes_keep_sessions(alice: Client):
    alice.post("/api/password", {"current_password": "wrong one", "new_password": "x" * 10})
    alice.post("/api/password", {"current_password": PW, "new_password": "short"})
    assert alice.get("/api/me").status == 200


def test_new_password_of_exactly_8_characters(alice: Client):
    r = alice.post("/api/password", {"current_password": PW, "new_password": "12345678"})
    assert r.status == 204


def test_login_after_expiry_works(alice: Client, clock):
    clock.advance(hours=12)
    assert alice.get("/api/me").status == 401
    token = alice.post("/api/login", {"username": "alice", "password": PW}).json["token"]
    assert alice.get("/api/me", token=token).status == 200


def test_each_session_expires_on_its_own_clock(alice: Client, clock):
    clock.advance(hours=6)
    later = alice.post("/api/login", {"username": "alice", "password": PW}).json["token"]
    clock.advance(hours=6)
    assert alice.get("/api/me").status == 401
    assert alice.get("/api/me", token=later).status == 200


def test_no_raw_tokens_after_any_flow(alice: Client, db_path):
    second = alice.post("/api/login", {"username": "alice", "password": PW}).json["token"]
    alice.post("/api/logout")
    dump = "\n".join(sqlite3.connect(db_path).iterdump())
    assert alice.token not in dump and second not in dump and PW not in dump


def test_password_change_with_an_expired_token_is_refused(alice: Client, clock):
    clock.advance(hours=12)
    r = alice.post("/api/password", {"current_password": PW, "new_password": "new password 1"})
    assert r.status == 401
