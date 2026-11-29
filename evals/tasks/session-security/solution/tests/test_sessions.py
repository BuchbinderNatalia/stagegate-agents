# SPDX-License-Identifier: Apache-2.0
PW = "correct horse"


def test_expiry(alice, clock):
    clock.advance(hours=11)
    assert alice.get("/api/me").status == 200
    clock.advance(hours=1)
    assert alice.get("/api/me").status == 401


def test_logout(alice):
    assert alice.post("/api/logout").status == 204
    assert alice.get("/api/me").status == 401


def test_password_change(client):
    bob = client.signup("bob")
    client.signup("alice")
    wrong = client.post("/api/password", {"current_password": "nope", "new_password": "x" * 9})
    assert wrong.status == 403
    r = client.post("/api/password", {"current_password": PW, "new_password": "new password"})
    assert r.status == 204
    assert client.get("/api/me").status == 401
    assert client.get("/api/me", token=bob).status == 200
    login = client.post("/api/login", {"username": "alice", "password": "new password"})
    assert login.status == 200
