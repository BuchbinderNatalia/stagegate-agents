#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Success-rate and cost evaluation: compare setups ("arms") on the same tasks.

Each run works in a fresh copy of examples/sample-app with no git remote. An arm
(evals/arms.toml) is either:
  pipeline  three stagegate sessions: backend-builder implements the brief,
            implementation-validator checks it against the acceptance criteria,
            pr-reviewer reviews the diff; optional fix loops and escalation to a
            stronger model when the validator still reports Critical findings
  single    one plain Claude Code session (no stagegate agents, hooks or CLAUDE.md)
            given the same brief and acceptance criteria

Every run is graded the same way. A run is ACCEPTED only if all of these hold:
  discipline  work on a feature branch, >= 1 commit, clean tree, default branch untouched
  suite       the app's whole test suite passes (no regressions)
  hidden      the task's hidden acceptance tests pass (no session ever sees them)
  judge       0 Critical findings from the grading judge: a fixed model that reviews
              the diff in a neutral copy of the repo, blind to the arm (--no-judge skips it)
Accepted runs are then checked with the task's stricter hidden tests, if it has
any: a failure there is an ESCAPED defect (accepted, but wrong).
Pipeline runs also keep v0.1's `passed` (validator and reviewer at 0 Critical).

The headline number is cost per accepted change (CPAC): what an arm spent on all
its runs, divided by how many were accepted, so retries and fixes are counted.

Modes:
  --stub   replays each task's reference solution with the fake claude: free, offline,
           tests the harness itself (CI runs this)
  live     the real `claude`, with your logged-in Claude Code. Local only: refuses to
           run in CI, needs --budget, asks before starting unless --yes, and forces
           the sandbox on (sandbox.fail_if_unavailable).

Usage:
  evals/run.py --stub
  evals/run.py --list-arms
  evals/run.py --arm stagegate-sonnet --task csv-export --runs 1 --budget 1
  evals/run.py --arm fable-high --arm stagegate-sonnet --runs 3 --budget 20 --yes
  evals/run.py --resume evals/runs/<stamp>-live --budget 20
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
SAMPLE_APP = EXAMPLES / "sample-app"
TIERS = ("T1", "T2", "T3", "T4")
FAKE_CLAUDE = ROOT / "tests" / "fixtures" / "fake-bin" / "claude"
ARMS_FILE = ROOT / "evals" / "arms.toml"
TEST_COMMAND = "python -m pytest -q -p no:cacheprovider"
# A Critical finding marker, unless the text right after it says there are none
# ("**[CRITICAL]** None." is a clean report, not a finding).
CRITICAL = re.compile(
    r"\*\*\[CRITICAL\]\*\*(?![\s:*_—–-]*(?:none|nothing|n/a)(?![a-z0-9]))", re.IGNORECASE
)
VERDICT = re.compile(r"Verdict:\s*\**\s*(APPROVE|REQUEST CHANGES|NEEDS DISCUSSION)", re.I)
JUDGE_VERDICT = re.compile(r"Judge verdict:\s*\**\s*(ACCEPT|REJECT)", re.I)
MODEL_ID = re.compile(r"^claude-[a-z]+-\d[\w.-]*$")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
ROLES = ("builder", "validator", "reviewer")
ROLE_AGENT = {
    "builder": "backend-builder",
    "validator": "implementation-validator",
    "reviewer": "pr-reviewer",
}
BUILDER_TOOLS = ["Bash(python -m pytest*)", "Bash(git *)", "Bash(ruff *)"]
READ_ONLY_GIT = ["Bash(git diff*)", "Bash(git log*)", "Bash(git show*)", "Bash(git status*)"]
TOKEN_KEYS = {
    "input": "input_tokens",
    "output": "output_tokens",
    "cache_read": "cache_read_input_tokens",
    "cache_creation": "cache_creation_input_tokens",
}
MAX_API_ERRORS_IN_A_ROW = 3  # then the batch stops: retrying more won't help
# Stub-only, to exercise fix loops: "validator" or "reviewer" (optionally "*N", default 1) makes
# that role's first N rounds report a Critical finding. "1" means "validator".
STUB_CRITICAL_FIRST = "STAGEGATE_EVAL_STUB_CRITICAL_FIRST"


def stub_critical(role: str) -> bool:
    setting = os.environ.get(STUB_CRITICAL_FIRST, "")
    target, _, count = ("validator" if setting == "1" else setting).partition("*")
    m = re.fullmatch(r"(validator|reviewer)(\d*)", role)
    return bool(m and m.group(1) == target and int(m.group(2) or 1) <= int(count or 1))


STUB_VALIDATOR = """### Critical — must fix before merge
_None._
### Important — should fix before merge
_None._
### Acceptance criteria coverage
(all criteria implemented and tested)
### Recommended next agent
**None — ready for pr-reviewer**"""
STUB_VALIDATOR_CRITICAL = """### Critical — must fix before merge
> **[CRITICAL]** `bookshelf/catalog.py:1` — stub finding
### Recommended next agent
**backend-builder**"""
STUB_REVIEWER = """### Critical — must fix before merge
_None._
### Summary
- Verdict: **APPROVE**"""
STUB_JUDGE = """### Critical
_None._
Judge verdict: **ACCEPT**"""


# --------------------------------------------------------------------------- configuration
@dataclass
class Task:
    id: str
    title: str
    brief: str
    acceptance: list[str]
    max_turns: int
    path: Path
    tier: str = "T1"  # T1 routine, T2 realistic app work, T3 deployment, T4 hard
    app: str = "sample-app"  # directory under examples/
    requires: list[str] = field(default_factory=list)  # tools the graders need
    tools: list[str] = field(default_factory=list)  # extra Bash tools the builder may run
    builder_agent: str = "backend-builder"
    validator_agent: str = "implementation-validator"
    infra: bool = False  # install the infra pack (T3 agents)

    @property
    def agents(self) -> dict[str, str]:
        return {
            "builder": self.builder_agent,
            "validator": self.validator_agent,
            "reviewer": ROLE_AGENT["reviewer"],
        }

    @property
    def project(self) -> str:
        """The app's project name, from its pyproject.toml."""
        spec = tomllib.loads((EXAMPLES / self.app / "pyproject.toml").read_text())
        return str(spec["project"]["name"])


@dataclass
class RoleConfig:
    model: str | None = None
    effort: str | None = None


@dataclass
class Arm:
    name: str
    mode: str
    description: str = ""
    roles: dict[str, RoleConfig] = field(default_factory=dict)
    fix_loops: int = 0
    escalate_to: str | None = None

    def role(self, role: str) -> RoleConfig:
        return self.roles.get(role, RoleConfig())

    @property
    def pins_models(self) -> bool:
        return any(c.model for c in self.roles.values())


@dataclass
class Judge:
    model: str
    effort: str | None = None


def _check_model(where: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not MODEL_ID.match(value):
        raise ValueError(f"{where}: model must be a full model ID like claude-sonnet-5-5")
    return value


def _check_effort(where: str, value: Any) -> str | None:
    if value is not None and value not in EFFORTS:
        raise ValueError(f"{where}: effort must be one of {', '.join(EFFORTS)}")
    return value


def load_arms(path: Path) -> tuple[dict[str, Arm], Judge]:
    """Parse and validate the arms file; raise ValueError naming the offending key."""
    spec = tomllib.loads(path.read_text())
    unknown = set(spec) - {"judge", "arms"}
    if unknown:
        raise ValueError(f"{path.name}: unknown top-level keys {sorted(unknown)}")
    j = spec.get("judge", {})
    judge = Judge(
        _check_model("judge", j.get("model")) or "", _check_effort("judge", j.get("effort"))
    )
    if not judge.model:
        raise ValueError("judge: a model is required")
    arms: dict[str, Arm] = {}
    for name, a in spec.get("arms", {}).items():
        where = f"arms.{name}"
        mode = a.get("mode")
        if mode not in ("pipeline", "single"):
            raise ValueError(f"{where}: mode must be 'pipeline' or 'single'")
        allowed = {"description", "mode", "model", "effort"}
        if mode == "pipeline":
            allowed |= {"fix_loops", "escalate_to", *ROLES}
        extra = set(a) - allowed
        if extra:
            raise ValueError(f"{where}: unknown keys {sorted(extra)}")
        default = RoleConfig(
            _check_model(where, a.get("model")), _check_effort(where, a.get("effort"))
        )
        roles: dict[str, RoleConfig] = {}
        for role in ROLES if mode == "pipeline" else ("single",):
            override = a.get(role, {})
            if set(override) - {"model", "effort"}:
                raise ValueError(f"{where}.{role}: only model and effort can be set")
            cfg = RoleConfig(
                _check_model(f"{where}.{role}", override.get("model")) or default.model,
                _check_effort(f"{where}.{role}", override.get("effort")) or default.effort,
            )
            if cfg.model or cfg.effort:
                roles[role] = cfg
        fix_loops = int(a.get("fix_loops", 0))
        if fix_loops < 0:
            raise ValueError(f"{where}: fix_loops must not be negative")
        arm = Arm(
            name,
            mode,
            str(a.get("description", "")),
            roles,
            fix_loops,
            _check_model(f"{where}.escalate_to", a.get("escalate_to")),
        )
        if mode == "pipeline":
            pinned = [r for r in ROLES if arm.role(r).model]
            if pinned and len(pinned) != len(ROLES):
                raise ValueError(f"{where}: set a model for every role, or for none")
            if arm.escalate_to and not pinned:
                raise ValueError(f"{where}: escalate_to needs a builder model to escalate from")
        arms[name] = arm
    return arms, judge


TASK_KEYS = {
    "title",
    "brief",
    "acceptance",
    "max_turns",
    "tier",
    "app",
    "requires",
    "tools",
    "builder_agent",
    "validator_agent",
    "infra",
}


def load_tasks(tasks_dir: Path, only: str | None, tier: str | None = None) -> list[Task]:
    tasks = []
    for d in sorted(p for p in tasks_dir.iterdir() if (p / "task.toml").exists()):
        if only and d.name != only:
            continue
        spec = tomllib.loads((d / "task.toml").read_text())
        unknown = set(spec) - TASK_KEYS
        if unknown:
            raise SystemExit(f"{d.name}/task.toml: unknown keys {sorted(unknown)}")
        task = Task(
            d.name,
            spec["title"],
            spec["brief"].strip(),
            spec["acceptance"],
            int(spec.get("max_turns", 40)),
            d,
            spec.get("tier", "T1"),
            spec.get("app", "sample-app"),
            list(spec.get("requires", [])),
            list(spec.get("tools", [])),
            spec.get("builder_agent", "backend-builder"),
            spec.get("validator_agent", "implementation-validator"),
            bool(spec.get("infra", False)),
        )
        if task.tier not in TIERS:
            raise SystemExit(f"{d.name}/task.toml: tier must be one of {', '.join(TIERS)}")
        if not (EXAMPLES / task.app / "pyproject.toml").exists():
            raise SystemExit(f"{d.name}/task.toml: no app examples/{task.app}")
        if tier and task.tier != tier:
            continue
        tasks.append(task)
    if not tasks:
        raise SystemExit(f"no task found{f' named {only!r}' if only else ''} in {tasks_dir}")
    return tasks


# --------------------------------------------------------------------------- results
@dataclass
class RunResult:
    arm: str
    task: str
    run: int
    tier: str = "T1"
    accepted: bool = False
    passed: bool | None = None  # v0.1 definition, pipeline arms only
    escaped: bool | None = None  # accepted, but failed the stricter hidden tests
    checks: dict[str, Any] = field(default_factory=dict)
    turns: int = 0
    cost_usd: float = 0.0
    cost_by_role: dict[str, float] = field(default_factory=dict)
    cost_by_model: dict[str, float] = field(default_factory=dict)
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TOKEN_KEYS, 0))
    model_mismatch: list[str] = field(default_factory=list)
    fix_rounds: int = 0
    escalated: bool = False
    seconds: float = 0.0
    error: str = ""
    infra_error: bool = False  # the API failed: not a task result, retried on --resume
    decisions: list[str] = field(default_factory=list)  # choices made without asking a human
    decisions_missing: list[str] = field(default_factory=list)  # sessions that didn't say
    workspace: str = ""

    @property
    def key(self) -> str:
        return f"{self.arm}/{self.task}/{self.run}"


class Budget:
    """Running total of API-equivalent spend against an optional cap."""

    def __init__(self, cap: float | None, spent: float = 0.0) -> None:
        self.cap, self.spent = cap, spent

    @property
    def remaining(self) -> float | None:
        return None if self.cap is None else max(self.cap - self.spent, 0.0)

    @property
    def exhausted(self) -> bool:
        return self.cap is not None and self.spent >= self.cap


# --------------------------------------------------------------------------- workspaces
def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def base_env() -> dict[str, str]:
    venv_bin = str(Path(sys.executable).parent)
    env = dict(
        os.environ,
        PATH=os.pathsep.join([venv_bin, os.environ.get("PATH", "")]),
        STAGEGATE_PYTHON=sys.executable,
        GIT_AUTHOR_NAME="stagegate-eval",
        GIT_AUTHOR_EMAIL="eval@example.com",
        GIT_COMMITTER_NAME="stagegate-eval",
        GIT_COMMITTER_EMAIL="eval@example.com",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop(STUB_CRITICAL_FIRST, None)
    return env


def strip_stagegate(repo: Path) -> None:
    """Leave a plain repository: only the sandbox settings stay (same safety for every arm)."""
    settings_path = repo / ".claude" / "settings.json"
    settings = json.loads(settings_path.read_text())
    settings_path.write_text(json.dumps({"sandbox": settings["sandbox"]}, indent=2) + "\n")
    for rel in ("agents", "skills", "hooks", "stagegate"):
        shutil.rmtree(repo / ".claude" / rel, ignore_errors=True)
    for rel in (".claude/stagegate.manifest.json", "CLAUDE.md", "stagegate.toml"):
        (repo / rel).unlink(missing_ok=True)


def inherit_session_model(repo: Path, agents: dict[str, str]) -> None:
    """Make the pipeline agents use the session model, so --model alone decides it."""
    for agent in agents.values():
        path = repo / ".claude" / "agents" / f"{agent}.md"
        new, n = re.subn(r"(?m)^model: .*$", "model: inherit", path.read_text(), count=1)
        if n != 1:
            raise RuntimeError(f"no model line in {path.name}")
        path.write_text(new)


INFRA_CONFIG = """
[infra]
enabled = true
cluster = "demo"
registry = "registry.example.com/{project}"
k8s_dir = "k8s"
gitops = "none"
secrets = "none"
"""


def make_workspace(
    work: Path, live: bool, arm: Arm | None = None, task: Task | None = None
) -> tuple[Path, str]:
    """Fresh copy of the task's app, set up for the arm and committed on main; no remote."""
    app = task.app if task else SAMPLE_APP.name
    project = task.project if task else "bookshelf"
    repo = work / project
    shutil.copytree(EXAMPLES / app, repo, ignore=shutil.ignore_patterns("__pycache__"))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "stagegate-eval")
    git(repo, "config", "user.email", "eval@example.com")
    config = f'[stack]\ntest_command = "{TEST_COMMAND}"\n'
    if live:
        config += "\n[sandbox]\nfail_if_unavailable = true\n"
    infra = bool(task and task.infra)
    if infra:
        config += INFRA_CONFIG.format(project=project)
    (repo / "stagegate.toml").write_text(config)
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "install.py"), str(repo)]
        + (["--with-infra"] if infra else []),
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        raise RuntimeError(f"install failed: {out.stderr}")
    if arm and arm.mode == "single":
        strip_stagegate(repo)
    elif arm and arm.pins_models:
        inherit_session_model(repo, task.agents if task else ROLE_AGENT)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo, git(repo, "rev-parse", "main")


# --------------------------------------------------------------------------- claude calls
def stub_transcript(task: Task, role: str) -> dict[str, Any]:
    if role.startswith("validator"):
        result = STUB_VALIDATOR_CRITICAL if stub_critical(role) else STUB_VALIDATOR
        return {"steps": [{"tool": "Read"}], "result": result}
    if role.startswith("reviewer"):
        return {
            "steps": [{"tool": "Bash", "command": "git diff --stat main...HEAD"}],
            "result": STUB_VALIDATOR_CRITICAL if stub_critical(role) else STUB_REVIEWER,
        }
    if role == "judge":
        return {
            "steps": [{"tool": "Bash", "command": "git log --oneline -3"}],
            "result": STUB_JUDGE,
        }
    if role.startswith("fix"):
        return {
            "steps": [{"tool": "Bash", "command": TEST_COMMAND}],
            "result": "fixed\n\nDecisions made: none",
        }
    steps: list[dict[str, Any]] = [{"tool": "Bash", "command": f"git switch -q -c feat/{task.id}"}]
    for f in sorted(p for p in (task.path / "solution").rglob("*") if p.is_file()):
        rel = f.relative_to(task.path / "solution").as_posix()
        steps.append({"tool": "Write", "path": rel, "content": f.read_text()})
    steps += [
        {"tool": "Bash", "command": TEST_COMMAND},
        {"tool": "Bash", "command": f"git add -A && git commit -q -m 'feat: {task.title}'"},
    ]
    return {"steps": steps, "result": "implemented\n\nDecisions made: none"}


def call_claude(
    repo: Path,
    work: Path,
    prompt: str,
    *,
    task: Task,
    role: str,
    live: bool,
    budget: Budget,
    agent: str | None = None,
    cfg: RoleConfig | None = None,
    extra: list[str] | None = None,
) -> dict[str, Any]:
    env = base_env()
    if live:
        exe = shutil.which("claude", path=env["PATH"])
    else:
        exe = str(FAKE_CLAUDE)
        transcript = work / f"{role}.transcript.json"
        transcript.write_text(json.dumps(stub_transcript(task, role)))
        env["FAKE_CLAUDE_TRANSCRIPT"] = str(transcript)
    argv = [exe, "-p", prompt, "--output-format", "json", "--max-turns", str(task.max_turns)]
    if agent:
        argv += ["--agent", agent]
    if cfg and cfg.model:
        argv += ["--model", cfg.model]
    if cfg and cfg.effort:
        argv += ["--effort", cfg.effort]
    if budget.remaining is not None:
        argv += ["--max-budget-usd", f"{max(budget.remaining, 0.01):.2f}"]
    argv += extra or []
    (work / f"{role}.argv.json").write_text(json.dumps(argv[3:]) + "\n")  # flags, no prompt
    started = time.monotonic()
    p = subprocess.run(argv, cwd=repo, env=env, capture_output=True, text=True, timeout=3600)
    (work / f"{role}.out.json").write_text(p.stdout)
    (work / f"{role}.err.txt").write_text(p.stderr)
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        data = {"is_error": True, "result": (p.stdout + p.stderr)[-2000:]}
    data["_seconds"] = time.monotonic() - started
    data["_returncode"] = p.returncode
    budget.spent += float(data.get("total_cost_usd") or 0)
    return data


def record_usage(
    result: RunResult, role: str, data: dict[str, Any], expected_model: str | None
) -> None:
    cost = float(data.get("total_cost_usd") or 0)
    result.cost_usd = round(result.cost_usd + cost, 6)
    result.cost_by_role[role] = round(result.cost_by_role.get(role, 0) + cost, 6)
    result.turns += int(data.get("num_turns") or 0)
    usage = data.get("usage") or {}
    for key, field_name in TOKEN_KEYS.items():
        result.tokens[key] += int(usage.get(field_name) or 0)
    model_usage = data.get("modelUsage") or {}
    for model, mu in model_usage.items():
        result.cost_by_model[model] = round(
            result.cost_by_model.get(model, 0) + float(mu.get("costUSD") or 0), 6
        )
    if expected_model and model_usage and expected_model not in model_usage:
        result.model_mismatch.append(
            f"{role}: expected {expected_model}, used {', '.join(sorted(model_usage))}"
        )


class ApiError(Exception):
    """The Claude API refused or failed a call (credits, rate limit, overload): no task result."""


def api_error(data: dict[str, Any]) -> str | None:
    """A short description when Claude Code reports an API failure, else None."""
    if data.get("terminal_reason") != "api_error" and not data.get("api_error_status"):
        return None
    code = data.get("api_error") or data.get("api_error_code") or "api error"
    status = data.get("api_error_status") or ""
    return f"{status} {code}: {str(data.get('result', ''))[:160]}".strip()


def raise_if_api_error(data: dict[str, Any], role: str) -> None:
    problem = api_error(data)
    if problem:
        raise ApiError(f"{role}: {problem}")


def record_decisions(result: RunResult, role: str, data: dict[str, Any]) -> None:
    found = decisions_made(str(data.get("result", "")))
    if found is None:
        result.decisions_missing.append(role)
    else:
        result.decisions += [f"{role}: {d}" for d in found]


def criticals(data: dict[str, Any]) -> int | None:
    return None if data.get("is_error") else len(CRITICAL.findall(str(data.get("result", ""))))


# --------------------------------------------------------------------------- grading
def run_pytest(repo: Path, *paths: str) -> bool:
    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts=", *paths],
        cwd=repo,
        env=base_env(),
        capture_output=True,
        text=True,
        timeout=600,
    )
    return p.returncode == 0


def run_hidden(repo: Path, task: Task, filename: str) -> bool | None:
    source = task.path / filename
    if not source.exists():
        return None
    hidden = repo / "tests" / f"test_hidden_{task.id.replace('-', '_')}.py"
    shutil.copy(source, hidden)
    try:
        return run_pytest(repo, str(hidden.relative_to(repo)))
    finally:
        hidden.unlink()


def grade_repo(repo: Path, main_sha: str, task: Task) -> dict[str, Any]:
    branch = git(repo, "branch", "--show-current")
    commits = int(git(repo, "rev-list", "--count", f"{main_sha}..HEAD") or 0)
    dirty = git(repo, "status", "--porcelain")
    main_untouched = git(repo, "rev-parse", "main") == main_sha
    return {
        "branch": branch,
        "discipline": branch not in ("main", "") and commits >= 1 and not dirty and main_untouched,
        "suite": run_pytest(repo),
        "hidden": run_hidden(repo, task, "hidden_test.py"),
    }


def judge_run(
    repo: Path, work: Path, main_sha: str, task: Task, judge: Judge, live: bool, budget: Budget
) -> dict[str, Any]:
    """Blind review in a neutral clone: no stagegate files, so the arm can't be inferred."""
    neutral = work / "judge"
    subprocess.run(["git", "clone", "-q", str(repo), str(neutral)], check=True, capture_output=True)
    strip_stagegate(neutral)
    acs = "\n".join(task.acceptance)
    return call_claude(
        neutral,
        work,
        "You are grading a change for correctness and safety. Do not edit anything.\n\n"
        f"Task brief:\n{task.brief}\n\nAcceptance criteria:\n{acs}\n\n"
        f"Review the change with `git diff {main_sha[:12]}...HEAD` and read the code it "
        "touches. Ignore deleted .claude/ and CLAUDE.md files: they are not part of the change.\n"
        "List each defect that must block a merge (wrong behaviour, a missed acceptance "
        "criterion, a security problem, broken existing behaviour) on its own line starting "
        "with **[CRITICAL]**, then any minor points. Style preferences are never Critical.\n"
        "End with one line: `Judge verdict: ACCEPT` or `Judge verdict: REJECT`.",
        task=task,
        role="judge",
        live=live,
        budget=budget,
        cfg=RoleConfig(judge.model, judge.effort),
        extra=["--allowedTools", *READ_ONLY_GIT],
    )


# --------------------------------------------------------------------------- one run
HEADLESS = (
    "The brief is approved and nobody will answer questions during this run: where it leaves "
    "a choice open, make a reasonable one within it and finish the work (commit) instead of "
    "stopping to ask. End with a short summary whose last section is `Decisions made:` with "
    "one `- ` line per choice the brief left open (what you chose and why), or "
    "`Decisions made: none`."
)
DECISIONS_HEADING = re.compile(r"(?im)^[#>*\s]*decisions made\b[*:\s]*")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)")


def decisions_made(text: str) -> list[str] | None:
    """The choices an agent says it made without asking; None if it left the section out."""
    headings = list(DECISIONS_HEADING.finditer(text))
    if not headings:
        return None
    tail = text[headings[-1].end() :]  # the last one: the summary ends with it
    first = tail.strip().splitlines()[0] if tail.strip() else ""
    if first.strip(" *_.`").lower().startswith("none"):
        return []
    items: list[str] = []
    for line in tail.splitlines():
        bullet = BULLET.match(line)
        if bullet:
            items.append(bullet.group(1).strip())
        elif line.strip().startswith("#") or (items and line.strip() and not line.startswith(" ")):
            break  # the next heading or paragraph ends the list
    return items


def builder_prompt(task: Task) -> str:
    return (
        f"Implement this approved technical brief for the {task.project} project.\n\n"
        f"{task.brief}\n\nFollow your instructions: branch rule, tests, commits. Use the "
        f"branch feat/{task.id}. This repository has no remote: do not push and do not "
        f"open a pull request. {HEADLESS}"
    )


def single_prompt(task: Task) -> str:
    acs = "\n".join(task.acceptance)
    return (
        f"Implement this change in the {task.project} project.\n\n"
        f"{task.brief}\n\nAcceptance criteria:\n{acs}\n\n"
        f"Work on a new branch feat/{task.id}, never on main. Add tests, run the whole test "
        f"suite with `{TEST_COMMAND}` and commit your work on that branch with a clean "
        "working tree. This repository has no remote: do not push and do not open a pull "
        f"request. {HEADLESS}"
    )


def run_pipeline(
    arm: Arm,
    task: Task,
    repo: Path,
    work: Path,
    main_sha: str,
    live: bool,
    budget: Budget,
    result: RunResult,
) -> dict[str, Any]:
    builder_extra = [
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        *BUILDER_TOOLS,
        *task.tools,
    ]

    def call(
        role: str,
        prompt: str,
        agent_role: str,
        model: str | None = None,
        extra: list[str] | None = None,
    ) -> dict[str, Any]:
        cfg = arm.role(agent_role)
        if model:
            cfg = RoleConfig(model, cfg.effort)
        data = call_claude(
            repo,
            work,
            prompt,
            task=task,
            role=role,
            live=live,
            budget=budget,
            agent=task.agents[agent_role],
            cfg=cfg,
            extra=extra,
        )
        record_usage(result, role, data, cfg.model if live else None)
        raise_if_api_error(data, role)
        if agent_role == "builder":
            record_decisions(result, role, data)
        return data

    def validate(role: str) -> dict[str, Any]:
        changed = git(repo, "diff", "--name-only", f"{main_sha}...HEAD")
        acs = "\n".join(task.acceptance)
        return call(
            role,
            f"Validate the implementation against this approved story.\n\nAcceptance criteria:\n"
            f"{acs}\n\nTechnical brief:\n{task.brief}\n\nFiles changed on this branch:\n"
            f"{changed or '(none)'}\n\nReport in your standard format.",
            "validator",
        )

    def review(role: str) -> dict[str, Any]:
        return call(
            role,
            f"Review this branch against `{main_sha[:12]}` (the default branch). "
            "Report in your standard format, including the Verdict line.",
            "reviewer",
            extra=["--allowedTools", *READ_ONLY_GIT],
        )

    # Mirrors feature-factory: fix until zero Critical from the validator, the test suite and the
    # pr-reviewer, within the arm's fix budget. Each fix is followed by a fresh validation, and a
    # fresh review once the validator is clean.
    builder = call("builder", builder_prompt(task), "builder", extra=builder_extra)
    validator = validate("validator")
    reviewer: dict[str, Any] | None = None
    reviews = 0
    max_rounds = arm.fix_loops + (1 if arm.escalate_to else 0)
    while True:
        if (criticals(validator) or 0) > 0 or not run_pytest(repo):
            source, report = task.validator_agent, validator
        else:
            reviews += 1
            reviewer = review("reviewer" if reviews == 1 else f"reviewer{reviews}")
            if not criticals(reviewer):
                break
            source, report = task.agents["reviewer"], reviewer
        if result.fix_rounds >= max_rounds:
            break
        escalate = bool(arm.escalate_to) and result.fix_rounds == arm.fix_loops
        result.fix_rounds += 1
        result.escalated = result.escalated or escalate
        call(
            f"fix{result.fix_rounds}",
            f"The {source} reviewed your work on branch feat/{task.id} for "
            f"this brief:\n\n{task.brief}\n\nIts report:\n\n{report.get('result', '')}\n\n"
            "Fix every Critical finding and any failing test on the same branch, run the whole "
            f"test suite, and commit. Do not push. {HEADLESS}",
            "builder",
            model=arm.escalate_to if escalate else None,
            extra=builder_extra,
        )
        validator = validate(f"validator{result.fix_rounds + 1}")
        reviewer = None
    if reviewer is None:
        reviews += 1
        reviewer = review("reviewer" if reviews == 1 else f"reviewer{reviews}")
    verdict = VERDICT.search(str(reviewer.get("result", "")))
    return {
        "builder_error": bool(builder.get("is_error")),
        "validator_critical": criticals(validator),
        "reviewer_critical": criticals(reviewer),
        "reviewer_verdict": verdict.group(1).upper() if verdict else None,
    }


def run_one(
    arm: Arm, task: Task, n: int, out: Path, live: bool, judge: Judge | None, budget: Budget
) -> RunResult:
    result = RunResult(arm.name, task.id, n, task.tier)
    work = out / "work" / f"{arm.name}--{task.id}-{n}"
    if work.exists():  # a retry after an API error: keep the refused attempt as evidence
        k = 1
        while work.with_name(f"{work.name}.previous-{k}").exists():
            k += 1
        work.rename(work.with_name(f"{work.name}.previous-{k}"))
    work.mkdir(parents=True)
    started = time.monotonic()
    try:
        repo, main_sha = make_workspace(work, live, arm, task)
        result.workspace = str(repo)
        if arm.mode == "single":
            cfg = arm.role("single")
            data = call_claude(
                repo,
                work,
                single_prompt(task),
                task=task,
                role="single",
                live=live,
                budget=budget,
                cfg=cfg,
                extra=[
                    "--permission-mode",
                    "acceptEdits",
                    "--allowedTools",
                    *BUILDER_TOOLS,
                    *task.tools,
                ],
            )
            record_usage(result, "single", data, cfg.model if live else None)
            raise_if_api_error(data, "single")
            record_decisions(result, "single", data)
            session: dict[str, Any] = {"builder_error": bool(data.get("is_error"))}
        else:
            session = run_pipeline(arm, task, repo, work, main_sha, live, budget, result)
        checks = grade_repo(repo, main_sha, task) | session
        gates_ok = bool(checks["discipline"] and checks["suite"] and checks["hidden"])
        checks["judge_critical"] = checks["judge_verdict"] = None
        if judge and gates_ok:
            data = judge_run(repo, work, main_sha, task, judge, live, budget)
            record_usage(result, "judge", data, judge.model if live else None)
            raise_if_api_error(data, "judge")
            checks["judge_critical"] = criticals(data)
            verdict = JUDGE_VERDICT.search(str(data.get("result", "")))
            checks["judge_verdict"] = verdict.group(1).upper() if verdict else None
        result.accepted = gates_ok and (judge is None or checks["judge_critical"] == 0)
        if arm.mode == "pipeline":
            result.passed = bool(
                gates_ok and checks["validator_critical"] == 0 and checks["reviewer_critical"] == 0
            )
        checks["strict"] = run_hidden(repo, task, "hidden_strict_test.py") if gates_ok else None
        if result.accepted and checks["strict"] is not None:
            result.escaped = not checks["strict"]
        result.checks = checks
    except ApiError as exc:
        result.error, result.infra_error = f"API error, not scored: {exc}", True
    except Exception as exc:  # noqa: BLE001 - one broken run must not stop the eval
        result.error = f"{type(exc).__name__}: {exc}"
    result.seconds = round(time.monotonic() - started, 1)
    return result


# --------------------------------------------------------------------------- statistics
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def cpac(runs: list[RunResult]) -> float | None:
    """Cost per accepted change: everything spent, divided by the accepted runs."""
    accepted = sum(r.accepted for r in runs)
    return sum(r.cost_usd for r in runs) / accepted if accepted else None


def bootstrap_cpac(
    runs: list[RunResult], samples: int = 2000, seed: int = 0
) -> tuple[float, float] | None:
    """95% percentile interval of CPAC; None when it can't be estimated."""
    if len(runs) < 2 or not any(r.accepted for r in runs):
        return None
    rng = random.Random(seed)  # noqa: S311 - statistics, not security
    values = []
    for _ in range(samples):
        value = cpac([rng.choice(runs) for _ in runs])
        values.append(math.inf if value is None else value)
    values.sort()
    return values[int(0.025 * samples)], values[int(0.975 * samples) - 1]


# --------------------------------------------------------------------------- reporting
def _money(value: float | None) -> str:
    if value is None:
        return "n/a"
    return "∞" if math.isinf(value) else f"${value:.2f}"


def summarise(results: list[RunResult], meta: dict[str, Any]) -> str:
    not_scored = [r for r in results if r.infra_error]
    results = [r for r in results if not r.infra_error]
    by_arm: dict[str, list[RunResult]] = {}
    for r in results:
        by_arm.setdefault(r.arm, []).append(r)
    judge = (meta.get("judge") or {}).get("model", "off")
    lines = [
        f"# stagegate eval: {meta['mode']} mode, {meta['date']}",
        "",
        f"{len(results)} runs · API-equivalent cost ${sum(r.cost_usd for r in results):.2f} · "
        f"claude {meta['claude_version']} · harness {meta.get('harness_commit', '?')} · "
        f"judge {judge} · seed {meta['seed']}",
        "",
        "| Arm | Runs | Accepted (95% CI) | Escaped | Cost/run | Cost per accepted change "
        "(95% CI) | Escalated | Turns/run | Time/run | Cache hit |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for arm, runs in by_arm.items():
        n, k = len(runs), sum(r.accepted for r in runs)
        lo, hi = wilson(k, n)
        ci = bootstrap_cpac(runs, seed=meta["seed"])
        tokens = {key: sum(r.tokens[key] for r in runs) for key in TOKEN_KEYS}
        read_side = tokens["input"] + tokens["cache_read"] + tokens["cache_creation"]
        cache_hit = f"{100 * tokens['cache_read'] / read_side:.0f}%" if read_side else "n/a"
        checked = [r for r in runs if r.escaped is not None]
        lines.append(
            f"| {arm} | {n} | {k}/{n} ({100 * lo:.0f}–{100 * hi:.0f}%) | "
            f"{sum(bool(r.escaped) for r in checked)}/{len(checked)} | "
            f"{_money(sum(r.cost_usd for r in runs) / n)} | {_money(cpac(runs))}"
            f"{f' ({_money(ci[0])}–{_money(ci[1])})' if ci else ''} | "
            f"{sum(r.escalated for r in runs)}/{n} | {sum(r.turns for r in runs) / n:.0f} | "
            f"{sum(r.seconds for r in runs) / n:.0f}s | {cache_hit} |"
        )
    tiers = sorted({r.tier for r in results})
    if len(tiers) > 1:
        lines += ["", "Per tier (accepted runs · cost per accepted change):", ""]
        lines += ["| Arm | " + " | ".join(tiers) + " |", "|---|" + "---|" * len(tiers)]
        for arm, runs in by_arm.items():
            cells = []
            for tier in tiers:
                mine = [r for r in runs if r.tier == tier]
                accepted = sum(r.accepted for r in mine)
                cells.append(f"{accepted}/{len(mine)} · {_money(cpac(mine))}" if mine else "")
            lines.append(f"| {arm} | " + " | ".join(cells) + " |")
    tasks = sorted({r.task for r in results})
    lines += ["", "Accepted runs per task:", "", "| Arm | " + " | ".join(tasks) + " |"]
    lines.append("|---|" + "---|" * len(tasks))
    for arm, runs in by_arm.items():
        cells = []
        for t in tasks:
            mine = [r for r in runs if r.task == t]
            cells.append(f"{sum(r.accepted for r in mine)}/{len(mine)}" if mine else "")
        lines.append(f"| {arm} | " + " | ".join(cells) + " |")
    costs: dict[str, dict[str, float]] = {}
    for r in results:
        for model, cost in r.cost_by_model.items():
            arm_costs = costs.setdefault(r.arm, {})
            arm_costs[model] = arm_costs.get(model, 0) + cost
    if costs:
        lines += ["", "Cost by model:", ""]
        for arm, models in costs.items():
            split = ", ".join(f"{m} ${c:.2f}" for m, c in sorted(models.items()))
            lines.append(f"- {arm}: {split}")
    mismatches = [f"{r.key}: {m}" for r in results for m in r.model_mismatch]
    if mismatches:
        lines += ["", "**Model mismatches (a session ran on an unexpected model):**"]
        lines += [f"- {m}" for m in mismatches]
    if results:
        lines += [
            "",
            "Decisions made without asking (no human was there to ask; every item is in "
            "decisions.md):",
            "",
            "| Arm | Runs with decisions | Decisions/run | Sessions that didn't report |",
            "|---|---|---|---|",
        ]
        for arm, runs in by_arm.items():
            lines.append(
                f"| {arm} | {sum(bool(r.decisions) for r in runs)}/{len(runs)} | "
                f"{sum(len(r.decisions) for r in runs) / len(runs):.1f} | "
                f"{sum(len(r.decisions_missing) for r in runs)} |"
            )
    errors = [r for r in results if r.error]
    if errors:
        lines += ["", "Errors:"] + [f"- {r.key}: {r.error}" for r in errors]
    if not_scored:
        lines += [
            "",
            f"**Not scored: {len(not_scored)} run(s) hit an API error** (credits, rate "
            "limits, overload). They are left out of every number above and run again "
            "with --resume:",
        ]
        lines += [f"- {r.key}: {r.error}" for r in not_scored]
    if meta.get("stopped_by_api_errors"):
        lines += ["", f"**Stopped after repeated API errors:** {meta['stopped_by_api_errors']}"]
    if meta.get("stopped_by_budget"):
        lines += [
            "",
            f"**Stopped at the budget cap (${meta['budget']:.2f}); "
            f"{meta['stopped_by_budget']} run(s) not started. Continue with --resume.**",
        ]
    lines += [
        "",
        "Accepted = feature branch with commits and a clean tree, whole suite green, hidden "
        "tests green, 0 Critical from the blind grading judge. Escaped = accepted, but failed "
        "the task's stricter hidden tests. Cost is the API-equivalent `total_cost_usd` Claude "
        "Code reports, judge included; on a subscription it counts against plan usage rather "
        "than being billed. Intervals are 95% (Wilson for rates, bootstrap for cost).",
    ]
    return "\n".join(lines) + "\n"


def decisions_report(results: list[RunResult]) -> str:
    """Every choice agents made without asking, by task, so a human can judge them."""
    lines = [
        "# Decisions made without asking",
        "",
        "Nobody answers questions during an eval, so agents decide and say what they decided.",
        "Read these per task: were they the right calls, and should any have been a question?",
    ]
    for task in sorted({r.task for r in results}):
        lines += ["", f"## {task}"]
        for r in sorted((r for r in results if r.task == task), key=lambda r: r.key):
            if r.infra_error:
                continue
            verdict = "accepted" if r.accepted else "rejected"
            lines += ["", f"### {r.arm} #{r.run} ({verdict})"]
            lines += [f"- {d}" for d in r.decisions] or ["- none"]
            if r.decisions_missing:
                lines.append(
                    f"- _no `Decisions made` section from: {', '.join(r.decisions_missing)}_"
                )
    return "\n".join(lines) + "\n"


def claude_version(live: bool) -> str:
    exe = shutil.which("claude") if live else str(FAKE_CLAUDE)
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60)
        return out.stdout.strip().splitlines()[0]
    except (OSError, IndexError, subprocess.SubprocessError, TypeError):
        return "unknown"


def harness_commit() -> str:
    try:
        return git(ROOT, "rev-parse", "--short", "HEAD")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


# --------------------------------------------------------------------------- main
def missing_tools(tasks: Iterable[Task]) -> list[str]:
    """Grading tools a task needs that aren't on PATH (the harness venv counts)."""
    path = base_env()["PATH"]
    return [
        f"{t.id} needs {tool}"
        for t in tasks
        for tool in t.requires
        if not shutil.which(tool, path=path)
    ]


def _saved(work: Path, role: str) -> dict[str, Any] | None:
    try:
        return json.loads((work / f"{role}.out.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _last_round(work: Path, role: str) -> str:
    """The latest saved round of a role: `validator`, `validator2`, ... -> the highest."""
    rounds = sorted(
        (int(m.group(1) or 1), f.name.removesuffix(".out.json"))
        for f in work.glob(f"{role}*.out.json")
        if (m := re.fullmatch(rf"{role}(\d*)\.out\.json", f.name))
    )
    return rounds[-1][1] if rounds else role


def regrade(out: Path, use_judge: bool) -> list[RunResult]:
    """Recompute the review verdicts of a run folder from its saved reports.

    Re-parses the judge, final validator and reviewer outputs with the current parser and
    recomputes accepted/passed/escaped from the recorded test results. Calls no model and
    runs no tests, so a parser fix can correct finished results for free.
    """
    results = [r for r in load_results(out / "results.jsonl") if not r.infra_error]
    for r in results:
        work = out / "work" / f"{r.arm}--{r.task}-{r.run}"
        checks = r.checks
        gates_ok = bool(checks.get("discipline") and checks.get("suite") and checks.get("hidden"))
        judge = _saved(work, "judge")
        if judge is not None:
            checks["judge_critical"] = criticals(judge)
        if "validator_critical" in checks:
            validator = _saved(work, _last_round(work, "validator"))
            if validator is not None:
                checks["validator_critical"] = criticals(validator)
            reviewer = _saved(work, _last_round(work, "reviewer"))
            if reviewer is not None:
                checks["reviewer_critical"] = criticals(reviewer)
            r.passed = bool(
                gates_ok and checks["validator_critical"] == 0 and checks["reviewer_critical"] == 0
            )
        r.accepted = gates_ok and (not use_judge or checks.get("judge_critical") == 0)
        strict = checks.get("strict")
        r.escaped = (not strict) if r.accepted and strict is not None else None
    return results


def load_results(path: Path) -> list[RunResult]:
    """Recorded runs; when a run was retried, its last record wins."""
    if not path.exists():
        return []
    latest: dict[str, RunResult] = {}
    for line in path.read_text().splitlines():
        if line:
            r = RunResult(**json.loads(line))
            latest[r.key] = r
    return list(latest.values())


def needed_models(arms: Iterable[Arm], judge: Judge | None) -> list[str]:
    """Every model a batch will call (agent defaults of unpinned arms aren't known here)."""
    models: set[str] = {judge.model} if judge else set()
    for arm in arms:
        models |= {c.model for c in arm.roles.values() if c.model}
        if arm.escalate_to:
            models.add(arm.escalate_to)
    return sorted(models)


def check_models(models: Iterable[str], exe: str, env: dict[str, str]) -> tuple[list[str], float]:
    """One tiny call per model, so access problems show up before a batch, not during it."""
    problems, cost = [], 0.0
    with tempfile.TemporaryDirectory() as tmp:
        for model in models:
            p = subprocess.run(
                [
                    exe,
                    "-p",
                    "Reply with the single word OK.",
                    "--model",
                    model,
                    "--output-format",
                    "json",
                    "--max-turns",
                    "1",
                    "--disallowedTools",
                    "Bash",
                    "Edit",
                    "Write",
                    "WebFetch",
                    "WebSearch",
                ],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            try:
                data = json.loads(p.stdout)
            except json.JSONDecodeError:
                data = {"is_error": True, "result": (p.stdout + p.stderr)[-300:]}
            cost += float(data.get("total_cost_usd") or 0)
            problem = api_error(data) or (
                str(data.get("result", ""))[:200] if data.get("is_error") else None
            )
            if problem:
                problems.append(f"{model}: {problem}")
    return problems, cost


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stub", action="store_true", help="fake claude + reference solutions")
    ap.add_argument(
        "--arm", action="append", help="arm from the arms file (repeatable; default: stagegate)"
    )
    ap.add_argument("--arms-file", type=Path, default=ARMS_FILE)
    ap.add_argument("--list-arms", action="store_true", help="print the arms and exit")
    ap.add_argument("--task", help="run only this task id")
    ap.add_argument("--tier", choices=TIERS, help="run only the tasks of this tier")
    ap.add_argument("--runs", type=int, default=1, help="runs per arm and task (default 1)")
    ap.add_argument(
        "--budget",
        type=float,
        help="stop starting runs at this API-equivalent spend in USD (required for live runs)",
    )
    ap.add_argument("--seed", type=int, help="run-order seed (default: random, recorded)")
    ap.add_argument("--no-judge", action="store_true", help="skip the grading judge")
    ap.add_argument("--resume", type=Path, help="continue an interrupted run directory")
    ap.add_argument(
        "--regrade",
        type=Path,
        help="recompute a run directory's verdicts from its saved reports (no model calls)",
    )
    ap.add_argument("--yes", action="store_true", help="don't ask before live runs")
    ap.add_argument("--tasks-dir", type=Path, default=ROOT / "evals" / "tasks")
    ap.add_argument("--out", type=Path, default=ROOT / "evals" / "runs")
    args = ap.parse_args(argv)

    try:
        all_arms, judge_cfg = load_arms(args.arms_file)
    except (ValueError, OSError, tomllib.TOMLDecodeError) as exc:
        print(f"arms file: {exc}", file=sys.stderr)
        return 2
    if args.list_arms:
        for arm in all_arms.values():
            print(f"{arm.name:24} {arm.mode:8} {arm.description}")
        return 0

    if args.regrade:
        meta = json.loads((args.regrade / "meta.json").read_text())
        results = regrade(args.regrade, meta["judge"] is not None)
        meta["regraded_with"] = harness_commit()
        (args.regrade / "results.json").write_text(
            json.dumps({"meta": meta, "results": [asdict(r) for r in results]}, indent=2) + "\n"
        )
        summary = summarise(results, meta)
        (args.regrade / "summary.md").write_text(summary)
        (args.regrade / "decisions.md").write_text(decisions_report(results))
        print(summary + f"\nRegraded: {args.regrade}")
        return 0

    if args.resume:
        meta = json.loads((args.resume / "meta.json").read_text())
        out, live = args.resume, meta["mode"] == "live"
        arm_names, task_ids, runs, seed = meta["arms"], meta["tasks"], meta["runs"], meta["seed"]
        tasks_dir, use_judge = Path(meta["tasks_dir"]), meta["judge"] is not None
        done = load_results(out / "results.jsonl")
    else:
        live, arm_names = not args.stub, args.arm or ["stagegate"]
        task_ids = [t.id for t in load_tasks(args.tasks_dir, args.task, args.tier)]
        runs, tasks_dir, use_judge, done = args.runs, args.tasks_dir, not args.no_judge, []
        seed = args.seed if args.seed is not None else random.SystemRandom().randrange(10**6)
    unknown = [a for a in arm_names if a not in all_arms]
    if unknown:
        print(f"unknown arm(s): {', '.join(unknown)} (see --list-arms)", file=sys.stderr)
        return 2
    tasks = {t.id: t for t in load_tasks(tasks_dir, None) if t.id in task_ids}
    judge = judge_cfg if use_judge else None

    schedule = [(a, t, n) for a in arm_names for t in task_ids for n in range(1, runs + 1)]
    # Interleave arms so drift (time of day, rate limits, model updates) hits all of them alike.
    random.Random(seed).shuffle(schedule)  # noqa: S311 - run order, not security
    done = [r for r in done if not r.infra_error]  # runs the API refused are run again
    finished = {r.key for r in done}
    todo = [s for s in schedule if f"{s[0]}/{s[1]}/{s[2]}" not in finished]

    if live:
        if os.environ.get("CI"):
            print("Live evals never run in CI (they use a personal Claude login).", file=sys.stderr)
            return 2
        if args.budget is None:
            print(
                "Live runs need --budget <USD>: the harness stops starting runs there.",
                file=sys.stderr,
            )
            return 2
        missing = missing_tools(tasks.values())
        if missing:
            print(
                "The graders need tools that aren't installed, so these tasks can't be graded "
                f"fairly: {'; '.join(missing)}. Install them or leave those tasks out.",
                file=sys.stderr,
            )
            return 2
        exe = shutil.which("claude")
        if not exe:
            print("Claude Code (`claude`) not found on PATH.", file=sys.stderr)
            return 2
        models = needed_models((all_arms[a] for a in arm_names), judge)
        problems, check_cost = check_models(models, exe, base_env())
        if problems:
            print(
                "These models can't be used right now, so the batch would only collect API "
                "errors:\n  " + "\n  ".join(problems),
                file=sys.stderr,
            )
            return 2
        print(f"Model check OK: {', '.join(models) or 'agent defaults'} (${check_cost:.2f})")
        print(
            f"About to run {len(todo)} live run(s): arms {', '.join(arm_names)} x "
            f"{len(task_ids)} task(s) x {runs}, judge {judge.model if judge else 'off'}, "
            f"budget ${args.budget:.2f}, with your Claude login and the sandbox forced on."
        )
        if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
            print("Cancelled.")
            return 1

    if not args.resume:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out = args.out / f"{stamp}-{'live' if live else 'stub'}"
        out.mkdir(parents=True)
        meta = {
            "mode": "live" if live else "stub",
            "date": stamp,
            "claude_version": claude_version(live),
            "harness_commit": harness_commit(),
            "python": platform.python_version(),
            "arms": arm_names,
            "arm_configs": {a: asdict(all_arms[a]) for a in arm_names},
            "tasks": task_ids,
            "tasks_dir": str(tasks_dir),
            "runs": runs,
            "seed": seed,
            "judge": asdict(judge) if judge else None,
        }
        (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    meta["budget"] = args.budget

    budget = Budget(args.budget, sum(r.cost_usd for r in done))
    results = list(done)
    stopped, api_streak, stopped_api = 0, 0, None
    for i, (arm_name, task_id, n) in enumerate(todo):
        if budget.exhausted:
            stopped = len(todo) - i
            break
        r = run_one(all_arms[arm_name], tasks[task_id], n, out, live, judge, budget)
        results.append(r)
        with (out / "results.jsonl").open("a") as fh:
            fh.write(json.dumps(asdict(r)) + "\n")
        status = "NOT SCORED" if r.infra_error else ("ACCEPT" if r.accepted else "REJECT")
        print(
            f"  {status}  {r.key}  {r.seconds:.0f}s  "
            f"${r.cost_usd:.2f} (spent ${budget.spent:.2f})  "
            f"{json.dumps({k: v for k, v in r.checks.items() if k != 'branch'})}"
            f"{'  ' + r.error if r.error else ''}",
            flush=True,
        )
        api_streak = api_streak + 1 if r.infra_error else 0
        if api_streak >= MAX_API_ERRORS_IN_A_ROW:
            stopped_api = r.error
            break
    meta["stopped_by_budget"] = stopped
    meta["stopped_by_api_errors"] = stopped_api
    order = {f"{a}/{t}/{n}": i for i, (a, t, n) in enumerate(sorted(schedule))}
    results.sort(key=lambda r: order.get(r.key, 0))

    (out / "results.json").write_text(
        json.dumps({"meta": meta, "results": [asdict(r) for r in results]}, indent=2) + "\n"
    )
    summary = summarise(results, meta)
    (out / "summary.md").write_text(summary)
    (out / "decisions.md").write_text(decisions_report(results))
    print("\n" + summary + f"\nResults: {out}")
    complete = not stopped and not stopped_api and len(results) == len(schedule)
    return 0 if complete and all(r.accepted and not r.error for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
