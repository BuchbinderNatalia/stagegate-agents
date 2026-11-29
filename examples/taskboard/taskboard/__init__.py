# SPDX-License-Identifier: Apache-2.0
"""taskboard: a small task board (JSON API, SQLite, login) used to evaluate stagegate-agents."""

from taskboard.web import create_app

__version__ = "0.1.0"
__all__ = ["__version__", "create_app"]
