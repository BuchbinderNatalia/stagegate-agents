# SPDX-License-Identifier: Apache-2.0
from taskboard import __version__


def test_health(client) -> None:
    r = client.get("/health")
    assert r.status == 200 and r.json == {"status": "ok", "version": __version__}
    assert r.headers["content-type"] == "application/json"


def test_page(client) -> None:
    r = client.get("/")
    assert r.status == 200 and b"<title>taskboard</title>" in r.body
    assert r.headers["x-content-type-options"] == "nosniff"


def test_errors_are_json(client) -> None:
    assert client.get("/nope").json == {"detail": "not found"}
    r = client.request("DELETE", "/api/tasks")
    assert r.status == 405 and r.json == {"detail": "method not allowed"}


def test_body_size_limit(client) -> None:
    r = client.request("POST", "/api/register", raw=b"x" * (64 * 1024 + 1))
    assert r.status == 413
