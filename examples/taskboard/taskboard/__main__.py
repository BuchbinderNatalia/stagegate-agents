# SPDX-License-Identifier: Apache-2.0
"""Run the development server: python -m taskboard

Settings (environment): HOST (default 127.0.0.1), PORT (default 8000),
TASKBOARD_DB (default taskboard.db).
"""

from __future__ import annotations

import os
from wsgiref.simple_server import make_server

from taskboard import create_app


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    app = create_app(os.environ.get("TASKBOARD_DB", "taskboard.db"))
    with make_server(host, port, app) as server:
        print(f"taskboard on http://{host}:{port}")
        server.serve_forever()


if __name__ == "__main__":
    main()
