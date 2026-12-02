# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def load():
    doc = yaml.safe_load(WORKFLOW.read_text())
    doc["on"] = doc.pop(True, doc.get("on"))
    return doc


def test_no_dangerous_trigger_or_secrets():
    text = WORKFLOW.read_text()
    assert "pull_request_target" not in text and "secrets." not in text
    assert "${{ github.event" not in "".join(
        s.get("run", "") for s in load()["jobs"]["test"]["steps"]
    )


def test_no_write_permission_anywhere():
    assert not re.search(r":\s*write\b", WORKFLOW.read_text())
    assert "permissions" not in load()["jobs"]["test"] or load()["jobs"]["test"]["permissions"] in (
        {},
        {"contents": "read"},
    )


def test_concurrency_cancels_only_pull_requests():
    concurrency = load()["concurrency"]
    group, cancel = str(concurrency["group"]), str(concurrency["cancel-in-progress"])
    assert "github.workflow" in group and ("github.ref" in group or "head_ref" in group)
    assert "pull_request" in cancel and cancel not in ("True", "true")


def test_every_action_is_pinned_with_a_version_comment():
    for line in WORKFLOW.read_text().splitlines():
        if "uses:" in line:
            assert re.search(r"@[0-9a-f]{40}\s+#\s*v\d", line), line


def test_pedantic_zizmor_is_clean_too():
    # Informational findings (such as a job without a name) are style, not defects.
    p = subprocess.run(
        ["zizmor", "--offline", "--persona", "pedantic", "--min-severity", "low", str(WORKFLOW)],
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stdout + p.stderr
