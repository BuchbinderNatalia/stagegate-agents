<!-- SPDX-License-Identifier: Apache-2.0 -->
# taskboard — sample app for stagegate-agents evals

A small but realistic web app, Python standard library only, used by the harder eval tasks
(`evals/tasks/*` with `app = "taskboard"`). It has a JSON API, SQLite with versioned migrations,
registration and login (scrypt password hashes, hashed session tokens), per-user task privacy,
a health check and a small web page. See the route list at the top of `taskboard/web.py`.

```bash
python -m pytest            # the app's test suite (in-process, no server, no network)
python -m taskboard         # dev server on http://127.0.0.1:8000 (HOST, PORT, TASKBOARD_DB)
```

Rules the code follows: business rules live in `auth.py` and `tasks.py`, `web.py` only routes
and maps errors; every query is scoped to the logged-in user; every error is `{"detail": ...}`;
schema changes are new entries in `db.MIGRATIONS`, never edits to shipped ones.
