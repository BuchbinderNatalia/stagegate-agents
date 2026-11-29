# SPDX-License-Identifier: Apache-2.0
"""Test helpers: call the WSGI app in-process (no server, no network) with a fake clock."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from wsgiref.util import setup_testing_defaults

import pytest

from taskboard import create_app


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


@dataclass
class Result:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body) if self.body else None


class Client:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.token: str | None = None

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        token: str | None = None,
        raw: bytes | None = None,
    ) -> Result:
        path, _, query = path.partition("?")
        data = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
        environ: dict[str, Any] = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_LENGTH": str(len(data)),
            "CONTENT_TYPE": "application/json",
            "wsgi.input": io.BytesIO(data),
        }
        setup_testing_defaults(environ)
        bearer = token if token is not None else self.token
        if bearer:
            environ["HTTP_AUTHORIZATION"] = f"Bearer {bearer}"
        captured: dict[str, Any] = {}

        def start_response(status: str, headers: list[tuple[str, str]]) -> None:
            captured["status"] = int(status.split()[0])
            captured["headers"] = {k.lower(): v for k, v in headers}

        payload = b"".join(self.app(environ, start_response))
        return Result(captured["status"], captured["headers"], payload)

    def get(self, path: str, **kw: Any) -> Result:
        return self.request("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> Result:
        return self.request("POST", path, body, **kw)

    def patch(self, path: str, body: Any = None, **kw: Any) -> Result:
        return self.request("PATCH", path, body, **kw)

    def signup(self, username: str = "alice", password: str = "correct horse") -> str:
        """Register and log in; the client then sends this user's token."""
        assert (
            self.post("/api/register", {"username": username, "password": password}).status == 201
        )
        self.token = self.post("/api/login", {"username": username, "password": password}).json[
            "token"
        ]
        return self.token


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "taskboard.db"


@pytest.fixture
def app(db_path: Path, clock: FakeClock) -> Any:
    return create_app(db_path, clock=clock)


@pytest.fixture
def client(app: Any) -> Client:
    return Client(app)


@pytest.fixture
def alice(client: Client) -> Client:
    client.signup("alice")
    return client
