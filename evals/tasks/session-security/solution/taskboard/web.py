# SPDX-License-Identifier: Apache-2.0
"""The WSGI application: routing, JSON in and out, authentication and error mapping.

Routes:
  GET   /health               {"status": "ok", "version": ...}
  GET   /                     the web page (static/index.html)
  POST  /api/register         {"username", "password"} -> 201 {"id", "username"}
  POST  /api/login            {"username", "password"} -> 200 {"token"}
  GET   /api/me               -> {"id", "username"}                       (auth)
  GET   /api/tasks            -> {"items": [task, ...], "total": N}       (auth)
  POST  /api/tasks            {"title"} -> 201 task                        (auth)
  GET   /api/tasks/<id>       -> task                                      (auth)
  PATCH /api/tasks/<id>       {"title"?, "done"?} -> task                  (auth)
Auth is `Authorization: Bearer <token>`. Every error is {"detail": "..."} with a matching status.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from taskboard import auth, db, tasks

MAX_BODY = 64 * 1024
STATIC = Path(__file__).parent / "static"
Clock = Callable[[], datetime]


class HttpError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    raw_body: bytes
    params: dict[str, str] = field(default_factory=dict)
    user: dict | None = None
    token: str | None = None

    def json(self) -> dict:
        if not self.raw_body:
            return {}
        try:
            body = json.loads(self.raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HttpError(400, "request body must be valid JSON") from exc
        if not isinstance(body, dict):
            raise HttpError(400, "request body must be a JSON object")
        return body

    def arg(self, name: str) -> str | None:
        """The last value of a query parameter, or None."""
        values = self.query.get(name)
        return values[-1] if values else None


Response = tuple[int, Any]  # (status, JSON-serialisable body or None)
Handler = Callable[["App", Request, Any], Response]


class App:
    def __init__(
        self,
        db_path: str | Path,
        clock: Clock | None = None,
        session_ttl: timedelta = auth.SESSION_TTL,
    ) -> None:
        self.db_path = str(db_path)
        self.clock: Clock = clock or (lambda: datetime.now(UTC))
        self.session_ttl = session_ttl
        with closing(db.connect(self.db_path)) as conn:
            db.migrate(conn)
        self.routes: list[tuple[str, re.Pattern[str], Handler, bool]] = []
        for method, pattern, handler, needs_auth in ROUTES:
            self.routes.append((method, re.compile(f"^{pattern}$"), handler, needs_auth))

    # ------------------------------------------------------------------ WSGI entry point
    def __call__(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        path = environ.get("PATH_INFO") or "/"
        if environ["REQUEST_METHOD"] == "GET" and path == "/":
            page = (STATIC / "index.html").read_bytes()
            start_response(
                "200 OK",
                [("Content-Type", "text/html; charset=utf-8"), *_security_headers()],
            )
            return [page]
        try:
            status, body = self.handle(environ, path)
        except HttpError as exc:
            status, body = exc.status, {"detail": exc.detail}
        payload = b"" if body is None else json.dumps(body).encode()
        headers = [*_security_headers(), ("Cache-Control", "no-store")]
        if body is not None:
            headers.append(("Content-Type", "application/json"))
        start_response(f"{status} {HTTPStatus(status).phrase}", headers)
        return [payload]

    def handle(self, environ: dict, path: str) -> Response:
        method = environ["REQUEST_METHOD"]
        matched_path = False
        for route_method, pattern, handler, needs_auth in self.routes:
            match = pattern.match(path)
            if not match:
                continue
            matched_path = True
            if route_method != method:
                continue
            request = Request(
                method,
                path,
                parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True),
                _headers(environ),
                _read_body(environ),
                match.groupdict(),
            )
            with closing(db.connect(self.db_path)) as conn:
                if needs_auth:
                    request.user = self._authenticate(conn, request)
                try:
                    return handler(self, request, conn)
                except auth.ValidationError as exc:
                    raise HttpError(400, str(exc)) from exc
                except tasks.NotFoundError as exc:
                    raise HttpError(404, "task not found") from exc
                except auth.ConflictError as exc:
                    raise HttpError(409, str(exc)) from exc
                except auth.ForbiddenError as exc:
                    raise HttpError(403, str(exc)) from exc
                except auth.AuthError as exc:
                    raise HttpError(401, str(exc)) from exc
        if matched_path:
            raise HttpError(405, "method not allowed")
        raise HttpError(404, "not found")

    def _authenticate(self, conn: Any, request: Request) -> dict:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HttpError(401, "missing bearer token")
        request.token = token.strip()
        try:
            return auth.user_for_token(conn, request.token, self.clock(), self.session_ttl)
        except auth.AuthError as exc:
            raise HttpError(401, str(exc)) from exc


def _security_headers() -> list[tuple[str, str]]:
    return [("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY")]


def _headers(environ: dict) -> dict[str, str]:
    headers = {
        key[5:].replace("_", "-").lower(): value
        for key, value in environ.items()
        if key.startswith("HTTP_")
    }
    if environ.get("CONTENT_TYPE"):
        headers["content-type"] = environ["CONTENT_TYPE"]
    return headers


def _read_body(environ: dict) -> bytes:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError as exc:
        raise HttpError(400, "invalid Content-Length") from exc
    if length > MAX_BODY:
        raise HttpError(413, "request body too large")
    return environ["wsgi.input"].read(length) if length > 0 else b""


def _task_id(request: Request) -> int:
    return int(request.params["task_id"])


# ---------------------------------------------------------------------- handlers
def health(app: App, request: Request, conn: Any) -> Response:
    from taskboard import __version__

    return 200, {"status": "ok", "version": __version__}


def register(app: App, request: Request, conn: Any) -> Response:
    body = request.json()
    return 201, auth.create_user(conn, body.get("username"), body.get("password"), app.clock())


def login(app: App, request: Request, conn: Any) -> Response:
    body = request.json()
    token = auth.login(conn, body.get("username"), body.get("password"), app.clock())
    return 200, {"token": token}


def logout(app: App, request: Request, conn: Any) -> Response:
    auth.logout(conn, request.token)
    return 204, None


def change_password(app: App, request: Request, conn: Any) -> Response:
    body = request.json()
    auth.change_password(
        conn, request.user["id"], body.get("current_password"), body.get("new_password")
    )
    return 204, None


def me(app: App, request: Request, conn: Any) -> Response:
    return 200, request.user


def list_tasks(app: App, request: Request, conn: Any) -> Response:
    return 200, tasks.list_tasks(conn, request.user["id"])


def create_task(app: App, request: Request, conn: Any) -> Response:
    return 201, tasks.create_task(conn, request.user["id"], request.json(), app.clock())


def get_task(app: App, request: Request, conn: Any) -> Response:
    return 200, tasks.get_task(conn, request.user["id"], _task_id(request))


def update_task(app: App, request: Request, conn: Any) -> Response:
    return 200, tasks.update_task(conn, request.user["id"], _task_id(request), request.json())


ROUTES: list[tuple[str, str, Handler, bool]] = [
    ("GET", "/health", health, False),
    ("POST", "/api/register", register, False),
    ("POST", "/api/login", login, False),
    ("POST", "/api/logout", logout, True),
    ("POST", "/api/password", change_password, True),
    ("GET", "/api/me", me, True),
    ("GET", "/api/tasks", list_tasks, True),
    ("POST", "/api/tasks", create_task, True),
    ("GET", r"/api/tasks/(?P<task_id>[0-9]{1,18})", get_task, True),
    ("PATCH", r"/api/tasks/(?P<task_id>[0-9]{1,18})", update_task, True),
]


def create_app(
    db_path: str | Path,
    *,
    clock: Clock | None = None,
    session_ttl: timedelta = auth.SESSION_TTL,
) -> App:
    """Build the app; the database is created and migrated if needed."""
    return App(db_path, clock, session_ttl)
