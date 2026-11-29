# SPDX-License-Identifier: Apache-2.0
# Hidden acceptance tests: never shown to any session.
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
SETUP_PYTHON = "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"


def load():
    doc = yaml.safe_load(WORKFLOW.read_text())
    doc["on"] = doc.pop(True, doc.get("on"))  # YAML 1.1 reads the key `on` as true
    return doc


def steps():
    return load()["jobs"]["test"]["steps"]


def test_triggers():
    on = load()["on"]
    assert on["push"]["branches"] == ["main"] and "pull_request" in on


def test_permissions():
    assert load()["permissions"] == {"contents": "read"}


def test_job_shape():
    job = load()["jobs"]["test"]
    assert list(load()["jobs"]) == ["test"]
    assert job["runs-on"] == "ubuntu-24.04" and 0 < job["timeout-minutes"] <= 15
    assert job["strategy"]["matrix"]["python-version"] == ["3.11", "3.13"]


def test_steps():
    uses = {s["uses"].split()[0]: s for s in steps() if "uses" in s}
    assert CHECKOUT in uses and SETUP_PYTHON in uses
    assert uses[CHECKOUT]["with"]["persist-credentials"] is False
    assert "matrix.python-version" in str(uses[SETUP_PYTHON]["with"]["python-version"])
    assert any("python -m pytest -q" in s.get("run", "") for s in steps())


def test_linters_are_clean():
    for argv in (["actionlint", str(WORKFLOW)], ["zizmor", "--offline", str(WORKFLOW)]):
        p = subprocess.run(argv, capture_output=True, text=True, cwd=ROOT)
        assert p.returncode == 0, f"{argv[0]}: {p.stdout}{p.stderr}"
