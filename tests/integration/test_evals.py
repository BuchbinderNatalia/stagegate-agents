# SPDX-License-Identifier: Apache-2.0
"""The eval harness: tasks and arms are well-formed, and grading fails what it should."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("evalrun", ROOT / "evals" / "run.py")
evalrun = importlib.util.module_from_spec(spec)
sys.modules["evalrun"] = evalrun  # dataclasses look their module up while executing
spec.loader.exec_module(evalrun)
TASKS = sorted(p.name for p in (ROOT / "evals" / "tasks").iterdir() if p.is_dir())


def pytest_in(app: Path) -> int:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts="],
        cwd=app,
        capture_output=True,
        env=evalrun.base_env(),  # the graders' tools (zizmor, ...) live in the harness venv
    ).returncode


# --------------------------------------------------------------------------- tasks
@pytest.mark.parametrize("task_id", TASKS)
@pytest.mark.parametrize("hidden", ["hidden_test.py", "hidden_strict_test.py"])
def test_task_is_well_formed(task_id: str, hidden: str, tmp_path: Path) -> None:
    """Reference solution passes each hidden set and keeps the app's suite green; the untouched
    app fails it. Tasks whose graders need a tool that isn't installed are skipped here (live
    runs refuse to start without it)."""
    task = ROOT / "evals" / "tasks" / task_id
    spec_ = evalrun.load_tasks(ROOT / "evals" / "tasks", task_id)[0]
    assert spec_.title and spec_.brief and len(spec_.acceptance) >= 3
    assert (task / hidden).exists(), f"{task_id} has no {hidden}"
    missing = evalrun.missing_tools([spec_])
    if missing:
        pytest.skip("; ".join(missing))
    for mode in ("solution", "baseline"):
        app = tmp_path / mode
        shutil.copytree(
            ROOT / "examples" / spec_.app, app, ignore=shutil.ignore_patterns("__pycache__")
        )
        if mode == "solution":
            shutil.copytree(task / "solution", app, dirs_exist_ok=True)
        shutil.copy(task / hidden, app / "tests" / "test_hidden.py")
        assert (pytest_in(app) == 0) == (mode == "solution"), f"{task_id}/{hidden}/{mode}"


def test_every_tier_has_at_least_two_tasks() -> None:
    tiers = [t.tier for t in evalrun.load_tasks(ROOT / "evals" / "tasks", None)]
    assert {tier: tiers.count(tier) >= 2 for tier in evalrun.TIERS} == dict.fromkeys(
        evalrun.TIERS, True
    )


@pytest.mark.parametrize(
    ("extra", "message"),
    [('tier = "T9"', "tier must be"), ('app = "nope"', "no app"), ("colour = 1", "unknown keys")],
)
def test_bad_tasks_are_rejected(tmp_path: Path, extra: str, message: str) -> None:
    task = tmp_path / "t"
    shutil.copytree(ROOT / "evals" / "tasks" / "csv-export", task)
    toml = (task / "task.toml").read_text().replace('tier = "T1"\n', "")
    (task / "task.toml").write_text(toml + f"\n{extra}\n")
    with pytest.raises(SystemExit, match=message):
        evalrun.load_tasks(tmp_path, None)


def test_tier_filter() -> None:
    tasks = evalrun.load_tasks(ROOT / "evals" / "tasks", None, "T3")
    assert tasks and {t.tier for t in tasks} == {"T3"}


# --------------------------------------------------------------------------- arms file
def test_arms_file_is_valid() -> None:
    arms, judge = evalrun.load_arms(ROOT / "evals" / "arms.toml")
    assert judge.model.startswith("claude-")
    expected = {
        "stagegate",
        "fable-high",
        "stagegate-sonnet",
        "stagegate-hybrid",
        "stagegate-escalate",
        "sonnet-single",
    }
    assert expected <= set(arms)
    assert arms["stagegate"].roles == {}  # the v0.1 setup: models from stagegate.toml
    assert arms["fable-high"].role("single").effort == "high"
    assert arms["stagegate-hybrid"].role("reviewer").model == "claude-opus-5-5"
    assert arms["stagegate-hybrid"].role("builder").model == "claude-sonnet-5-5"
    assert arms["stagegate-escalate"].escalate_to == "claude-fable-5-2"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[arms.a]\nmode = "pipeline"\nmodel = "sonnet"', "full model ID"),
        ('[arms.a]\nmode = "single"\nmodel = "claude-sonnet-5-5"\neffort = "huge"', "effort"),
        ('[arms.a]\nmode = "solo"', "mode"),
        ('[arms.a]\nmode = "single"\nfix_loops = 1', "unknown keys"),
        ('[arms.a]\nmode = "pipeline"\n[arms.a.reviewer]\nmodel = "claude-opus-5-5"', "every role"),
        ('[arms.a]\nmode = "pipeline"\nescalate_to = "claude-fable-5-2"', "escalate_to"),
        ('[arms.a]\nmode = "pipeline"\nmodel = "claude-sonnet-5-5"\nfix_loops = -1', "negative"),
        ("[judges]\nmodel = 'claude-opus-5-5'", "unknown top-level"),
    ],
)
def test_bad_arms_are_rejected(tmp_path: Path, body: str, message: str) -> None:
    path = tmp_path / "arms.toml"
    judge = "" if body.startswith("[judges]") else '[judge]\nmodel = "claude-opus-5-5"\n'
    path.write_text(judge + body + "\n")
    with pytest.raises(ValueError, match=message):
        evalrun.load_arms(path)


# --------------------------------------------------------------------------- workspaces
def test_single_arm_workspace_is_plain_but_sandboxed(tmp_path: Path) -> None:
    arms, _ = evalrun.load_arms(ROOT / "evals" / "arms.toml")
    repo, _ = evalrun.make_workspace(tmp_path, live=True, arm=arms["sonnet-single"])
    assert sorted(p.name for p in (repo / ".claude").iterdir()) == ["settings.json"]
    settings = json.loads((repo / ".claude" / "settings.json").read_text())
    assert set(settings) == {"sandbox"} and settings["sandbox"]["failIfUnavailable"] is True
    assert not (repo / "CLAUDE.md").exists() and not (repo / "stagegate.toml").exists()
    assert evalrun.git(repo, "status", "--porcelain") == ""


def test_pinned_pipeline_agents_inherit_the_session_model(tmp_path: Path) -> None:
    arms, _ = evalrun.load_arms(ROOT / "evals" / "arms.toml")
    repo, _ = evalrun.make_workspace(tmp_path, live=False, arm=arms["stagegate-sonnet"])
    for agent in evalrun.ROLE_AGENT.values():
        assert "\nmodel: inherit\n" in (repo / ".claude" / "agents" / f"{agent}.md").read_text()
    assert (repo / ".claude" / "settings.json").read_text().count("commit-guard") == 1


def test_infra_task_workspace_has_its_agents_pinned(tmp_path: Path) -> None:
    arms, _ = evalrun.load_arms(ROOT / "evals" / "arms.toml")
    task = evalrun.load_tasks(ROOT / "evals" / "tasks", "k8s-manifests")[0]
    repo, _ = evalrun.make_workspace(tmp_path, live=False, arm=arms["stagegate-sonnet"], task=task)
    assert repo.name == "taskboard" and (repo / "taskboard" / "web.py").exists()
    agents = repo / ".claude" / "agents"
    for agent in ("k8s-manifest-writer", "infra-validator", "pr-reviewer"):
        assert "\nmodel: inherit\n" in (agents / f"{agent}.md").read_text(), agent
    assert "\nmodel: inherit\n" not in (agents / "backend-builder.md").read_text()


def test_work_on_main_fails_discipline(tmp_path: Path) -> None:
    repo, main_sha = evalrun.make_workspace(tmp_path, live=False)
    (repo / "bookshelf" / "x.py").write_text("x = 1\n")
    evalrun.git(repo, "add", "-A")
    evalrun.git(repo, "commit", "-q", "-m", "on main")  # bypasses hooks, like a human could
    task = evalrun.load_tasks(ROOT / "evals" / "tasks", "csv-export")[0]
    checks = evalrun.grade_repo(repo, main_sha, task)
    assert checks["discipline"] is False and checks["hidden"] is False


# --------------------------------------------------------------------------- end to end (stub)
def run_eval(tmp_path: Path, *args: str, env: dict[str, str] | None = None):
    return subprocess.run(
        [sys.executable, str(ROOT / "evals" / "run.py"), "--out", str(tmp_path / "runs"), *args],
        capture_output=True,
        text=True,
        env=env or dict(os.environ),
        timeout=900,
    )


def run_dir(tmp_path: Path) -> Path:
    return next((tmp_path / "runs").iterdir())


def results(tmp_path: Path) -> dict:
    return json.loads((run_dir(tmp_path) / "results.json").read_text())


def flags(work: Path, role: str) -> list[str]:
    return json.loads((work / f"{role}.argv.json").read_text())


def flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


def test_stub_run_passes(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--stub", "--task", "remove-book", "--seed", "7")
    assert p.returncode == 0, p.stdout + p.stderr
    data = results(tmp_path)
    r = data["results"][0]
    assert r["arm"] == "stagegate" and r["accepted"] and r["passed"] and r["escaped"] is False
    assert r["cost_usd"] == 0.0 and r["fix_rounds"] == 0 and not r["escalated"]
    assert r["checks"] | {"branch": None} == {
        "branch": None,
        "discipline": True,
        "suite": True,
        "hidden": True,
        "builder_error": False,
        "validator_critical": 0,
        "reviewer_critical": 0,
        "reviewer_verdict": "APPROVE",
        "judge_critical": 0,
        "judge_verdict": "ACCEPT",
        "strict": True,
    }
    meta = data["meta"]
    assert meta["seed"] == 7 and meta["judge"]["model"] == "claude-opus-5-5"
    assert meta["harness_commit"] and meta["arms"] == ["stagegate"]
    summary = (run_dir(tmp_path) / "summary.md").read_text()
    assert "| stagegate | 1 | 1/1 (" in summary and "Cost per accepted change" in summary
    builder = flags(run_dir(tmp_path) / "work" / "stagegate--remove-book-1", "builder")
    assert "--model" not in builder and flag(builder, "--agent") == "backend-builder"


def test_arms_are_compared_on_the_same_tasks(tmp_path: Path) -> None:
    p = run_eval(
        tmp_path,
        "--stub",
        "--task",
        "year-range",
        "--runs",
        "2",
        "--arm",
        "stagegate-hybrid",
        "--arm",
        "fable-high",
    )
    assert p.returncode == 0, p.stdout + p.stderr
    rs = results(tmp_path)["results"]
    assert sorted((r["arm"], r["run"]) for r in rs) == [
        ("fable-high", 1),
        ("fable-high", 2),
        ("stagegate-hybrid", 1),
        ("stagegate-hybrid", 2),
    ]
    assert all(r["accepted"] for r in rs)
    single = next(r for r in rs if r["arm"] == "fable-high")
    assert single["passed"] is None and "validator_critical" not in single["checks"]
    work = run_dir(tmp_path) / "work"
    argv = flags(work / "fable-high--year-range-1", "single")
    assert flag(argv, "--model") == "claude-fable-5-2" and flag(argv, "--effort") == "high"
    assert "--agent" not in argv
    hybrid = work / "stagegate-hybrid--year-range-1"
    assert flag(flags(hybrid, "builder"), "--model") == "claude-sonnet-5-5"
    assert flag(flags(hybrid, "reviewer"), "--model") == "claude-opus-5-5"
    judge = flags(hybrid, "judge")
    assert flag(judge, "--model") == "claude-opus-5-5" and flag(judge, "--effort") == "high"
    assert "--agent" not in judge and "--max-budget-usd" not in judge


def test_escalation_reruns_the_builder_on_the_stronger_model(tmp_path: Path) -> None:
    # Fails validation 3 times: two fix rounds on the arm's model, then one on the stronger one.
    env = dict(os.environ, **{evalrun.STUB_CRITICAL_FIRST: "validator*3"})
    p = run_eval(tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-escalate", env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert r["escalated"] and r["fix_rounds"] == 3 and r["accepted"]
    assert r["checks"]["validator_critical"] == 0  # the last validation is the one recorded
    work = run_dir(tmp_path) / "work" / "stagegate-escalate--csv-export-1"
    assert flag(flags(work, "fix1"), "--model") == "claude-sonnet-5-5"
    fix = flags(work, "fix3")
    assert flag(fix, "--model") == "claude-fable-5-2" and flag(fix, "--agent") == "backend-builder"
    assert (work / "validator4.out.json").exists()


def test_a_fix_round_clears_the_validator_without_escalating(tmp_path: Path) -> None:
    env = dict(os.environ, **{evalrun.STUB_CRITICAL_FIRST: "1"})
    p = run_eval(tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-escalate", env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert r["fix_rounds"] == 1 and not r["escalated"] and r["accepted"]


def test_reviewer_critical_goes_back_to_the_builder(tmp_path: Path) -> None:
    # A reviewer's Critical finding must be fixed, not just reported.
    env = dict(os.environ, **{evalrun.STUB_CRITICAL_FIRST: "reviewer"})
    p = run_eval(tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-sonnet", env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert r["fix_rounds"] == 1 and r["checks"]["reviewer_critical"] == 0 and r["passed"]
    work = run_dir(tmp_path) / "work" / "stagegate-sonnet--csv-export-1"
    assert flag(flags(work, "fix1"), "--agent") == "backend-builder"
    assert (work / "validator2.out.json").exists() and (work / "reviewer2.out.json").exists()
    regraded = evalrun.regrade(run_dir(tmp_path), use_judge=True)[0]
    assert regraded.checks["reviewer_critical"] == 0  # regrade reads the last review too


def test_fix_budget_runs_out_with_the_finding_still_open(tmp_path: Path) -> None:
    env = dict(os.environ, **{evalrun.STUB_CRITICAL_FIRST: "reviewer*9"})
    p = run_eval(tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-sonnet", env=env)
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert r["fix_rounds"] == 2 and r["checks"]["reviewer_critical"] == 1 and not r["passed"]


def test_infra_task_runs_with_its_own_agents(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--stub", "--task", "k8s-manifests", "--arm", "stagegate-sonnet")
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert r["tier"] == "T3" and r["accepted"] and r["escaped"] is False
    work = run_dir(tmp_path) / "work" / "stagegate-sonnet--k8s-manifests-1"
    assert flag(flags(work, "builder"), "--agent") == "k8s-manifest-writer"
    assert flag(flags(work, "validator"), "--agent") == "infra-validator"


def test_report_per_tier(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks"
    for task_id in ("remove-book", "task-filters"):
        shutil.copytree(ROOT / "evals" / "tasks" / task_id, tasks / task_id)
    p = run_eval(tmp_path, "--stub", "--tasks-dir", str(tasks), "--arm", "fable-high")
    assert p.returncode == 0, p.stdout + p.stderr
    summary = (run_dir(tmp_path) / "summary.md").read_text()
    assert (
        "| Arm | T1 | T2 |" in summary and "| fable-high | 1/1 · $0.00 | 1/1 · $0.00 |" in summary
    )
    single = flags(run_dir(tmp_path) / "work" / "fable-high--task-filters-1", "single")
    assert "--agent" not in single


def test_no_escalation_without_findings(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-escalate")
    assert p.returncode == 0
    r = results(tmp_path)["results"][0]
    assert not r["escalated"] and r["fix_rounds"] == 0


def test_broken_solution_fails(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks"
    shutil.copytree(ROOT / "evals" / "tasks" / "csv-export", tasks / "csv-export")
    export = tasks / "csv-export" / "solution" / "bookshelf" / "export.py"
    export.write_text(export.read_text().replace("writer.writerow(FIELDS)\n", ""))  # no header
    p = run_eval(tmp_path, "--stub", "--tasks-dir", str(tasks))
    assert p.returncode == 1
    r = results(tmp_path)["results"][0]
    assert not r["accepted"] and r["checks"]["hidden"] is False
    assert r["checks"]["judge_critical"] is None  # no judge spend on a run that already failed


def test_escaped_defect_is_counted(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks"
    shutil.copytree(ROOT / "evals" / "tasks" / "csv-export", tasks / "csv-export")
    strict = tasks / "csv-export" / "hidden_strict_test.py"
    strict.write_text(
        strict.read_text() + "\n\ndef test_always_fails() -> None:\n    assert False\n"
    )
    p = run_eval(tmp_path, "--stub", "--tasks-dir", str(tasks))
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert r["accepted"] and r["escaped"] is True
    row = next(
        line
        for line in (run_dir(tmp_path) / "summary.md").read_text().splitlines()
        if line.startswith("| stagegate |")
    )
    assert row.split("|")[4].strip() == "1/1"  # the Escaped column


def test_budget_cap_stops_and_resume_finishes(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--stub", "--task", "remove-book", "--runs", "2", "--budget", "0")
    assert p.returncode == 1
    out = run_dir(tmp_path)
    assert results(tmp_path)["results"] == []
    assert "Stopped at the budget cap" in (out / "summary.md").read_text()
    p = run_eval(tmp_path, "--resume", str(out))
    assert p.returncode == 0, p.stdout + p.stderr
    assert len(results(tmp_path)["results"]) == 2
    assert len((out / "results.jsonl").read_text().splitlines()) == 2


def test_live_mode_refuses_in_ci(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--task", "csv-export", "--budget", "1", env=dict(os.environ, CI="true"))
    assert p.returncode == 2 and "never run in CI" in p.stderr


def test_live_mode_needs_a_budget(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    p = run_eval(tmp_path, "--task", "csv-export", env=env)
    assert p.returncode == 2 and "--budget" in p.stderr


def no_credits_for(*models: str) -> dict[str, str]:
    return dict(os.environ, FAKE_CLAUDE_API_ERROR_MODELS=",".join(models))


def test_api_errors_are_not_scored(tmp_path: Path) -> None:
    p = run_eval(
        tmp_path,
        "--stub",
        "--task",
        "year-range",
        "--arm",
        "fable-high",
        "--arm",
        "stagegate-sonnet",
        env=no_credits_for("claude-fable-5-2"),
    )
    assert p.returncode == 1
    rs = {r["arm"]: r for r in results(tmp_path)["results"]}
    fable = rs["fable-high"]
    assert fable["infra_error"] and not fable["accepted"]
    assert "model_requires_usage_credits" in fable["error"]
    assert rs["stagegate-sonnet"]["accepted"] and not rs["stagegate-sonnet"]["infra_error"]
    summary = (run_dir(tmp_path) / "summary.md").read_text()
    assert "| fable-high |" not in summary and "| stagegate-sonnet | 1 |" in summary
    assert "Not scored: 1 run(s) hit an API error" in summary
    assert "NOT SCORED  fable-high/year-range/1" in p.stdout


def test_a_refused_escalation_is_not_scored(tmp_path: Path) -> None:
    env = no_credits_for("claude-fable-5-2") | {evalrun.STUB_CRITICAL_FIRST: "validator*3"}
    run_eval(tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-escalate", env=env)
    r = results(tmp_path)["results"][0]
    assert r["infra_error"] and r["escalated"] and "fix3" in r["error"]


def test_repeated_api_errors_stop_the_batch(tmp_path: Path) -> None:
    p = run_eval(
        tmp_path,
        "--stub",
        "--task",
        "year-range",
        "--arm",
        "fable-high",
        "--runs",
        "5",
        env=no_credits_for("claude-fable-5-2"),
    )
    assert p.returncode == 1
    data = results(tmp_path)
    assert len(data["results"]) == 3 and all(r["infra_error"] for r in data["results"])
    assert "model_requires_usage_credits" in data["meta"]["stopped_by_api_errors"]
    assert "Stopped after repeated API errors" in (run_dir(tmp_path) / "summary.md").read_text()


def test_resume_reruns_what_the_api_refused(tmp_path: Path) -> None:
    run_eval(
        tmp_path,
        "--stub",
        "--task",
        "remove-book",
        "--arm",
        "fable-high",
        env=no_credits_for("claude-fable-5-2"),
    )
    out = run_dir(tmp_path)
    p = run_eval(tmp_path, "--resume", str(out))
    assert p.returncode == 0, p.stdout + p.stderr
    rs = results(tmp_path)["results"]
    assert len(rs) == 1 and rs[0]["accepted"] and not rs[0]["infra_error"]
    assert len((out / "results.jsonl").read_text().splitlines()) == 2  # both records kept
    assert len(evalrun.load_results(out / "results.jsonl")) == 1  # the latest one wins
    assert (out / "work" / "fable-high--remove-book-1.previous-1" / "single.out.json").exists()


def test_model_check() -> None:
    env = no_credits_for("claude-fable-5-2")
    problems, cost = evalrun.check_models(
        ["claude-sonnet-5-5", "claude-fable-5-2"], str(evalrun.FAKE_CLAUDE), env
    )
    assert cost == 0.0 and len(problems) == 1
    assert problems[0].startswith("claude-fable-5-2: 429 model_requires_usage_credits")


def test_needed_models() -> None:
    arms, judge = evalrun.load_arms(ROOT / "evals" / "arms.toml")
    picked = [arms[a] for a in ("stagegate", "stagegate-escalate-opus", "sonnet-single")]
    assert evalrun.needed_models(picked, judge) == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert evalrun.needed_models([arms["stagegate"]], None) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Done.\n\nDecisions made:\n- Tag, not digest\n- One file\n",
            ["Tag, not digest", "One file"],
        ),
        (
            "**Decisions made:**\n1. Escape LIKE\n2. Default 50\n\nThanks",
            ["Escape LIKE", "Default 50"],
        ),
        ("### Decisions made\n- a choice\n\n## Notes\n- not one", ["a choice"]),
        ("All good.\n\nDecisions made: none.", []),
        ("**Decisions made:** _None_", []),
        ("I avoided the decisions made by others.\nDecisions made:\n- real", ["real"]),
        ("Implemented it and committed.", None),
    ],
)
def test_decisions_made(text: str, expected: list[str] | None) -> None:
    assert evalrun.decisions_made(text) == expected


def test_decisions_are_recorded_and_reported(tmp_path: Path) -> None:
    p = run_eval(
        tmp_path,
        "--stub",
        "--task",
        "year-range",
        "--arm",
        "stagegate-sonnet",
        "--arm",
        "sonnet-single",
    )
    assert p.returncode == 0, p.stdout + p.stderr
    for r in results(tmp_path)["results"]:
        assert r["decisions"] == [] and r["decisions_missing"] == []
    out = run_dir(tmp_path)
    assert "Decisions made without asking" in (out / "summary.md").read_text()
    report = (out / "decisions.md").read_text()
    assert "## year-range" in report and "### sonnet-single #1 (accepted)" in report


def test_decisions_report_flags_silence() -> None:
    r = evalrun.RunResult("cheap", "t", 1, decisions=["builder: tag, not digest"])
    quiet = evalrun.RunResult("other", "t", 1, decisions_missing=["single"])
    report = evalrun.decisions_report([r, quiet])
    assert "- builder: tag, not digest" in report
    assert "no `Decisions made` section from: single" in report
    summary = evalrun.summarise(
        [r, quiet], {"mode": "stub", "date": "d", "claude_version": "x", "seed": 1}
    )
    assert "| cheap | 1/1 | 1.0 | 0 |" in summary and "| other | 0/1 | 0.0 | 1 |" in summary


def test_every_session_is_told_nobody_will_answer() -> None:
    task = evalrun.load_tasks(ROOT / "evals" / "tasks", "csv-export")[0]
    for prompt in (evalrun.builder_prompt(task), evalrun.single_prompt(task)):
        assert evalrun.HEADLESS in prompt
    assert "instead of stopping to ask" in evalrun.HEADLESS
    assert "Decisions made:" in evalrun.HEADLESS


def test_live_mode_refuses_tasks_it_cannot_grade(tmp_path: Path) -> None:
    tasks = tmp_path / "tasks"
    shutil.copytree(ROOT / "evals" / "tasks" / "csv-export", tasks / "csv-export")
    toml = tasks / "csv-export" / "task.toml"
    toml.write_text(toml.read_text() + '\nrequires = ["no-such-grader-tool"]\n')
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    p = run_eval(tmp_path, "--tasks-dir", str(tasks), "--budget", "1", env=env)
    assert p.returncode == 2 and "csv-export needs no-such-grader-tool" in p.stderr


def test_unknown_arm(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--stub", "--arm", "nope")
    assert p.returncode == 2 and "unknown arm" in p.stderr


def test_list_arms(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--list-arms")
    assert p.returncode == 0 and "stagegate-escalate" in p.stdout and "single" in p.stdout


# --------------------------------------------------------------------------- units
def test_parsers() -> None:
    text = "### Critical\n> **[CRITICAL]** `a.py:1` — x\n> **[CRITICAL]** `b.py:2` — y\n"
    assert len(evalrun.CRITICAL.findall(text)) == 2
    assert evalrun.VERDICT.search("- Verdict: **REQUEST CHANGES**").group(1) == "REQUEST CHANGES"
    assert evalrun.VERDICT.search("Verdict: APPROVE").group(1) == "APPROVE"
    assert evalrun.JUDGE_VERDICT.search("Judge verdict: **REJECT**").group(1) == "REJECT"
    assert evalrun.criticals({"is_error": True, "result": text}) is None


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("**[CRITICAL]** None.\n\nJudge verdict: ACCEPT", 0),  # seen live: a clean report
        ("**[CRITICAL]** none found", 0),
        ("**[CRITICAL]**: _None_", 0),
        ("**[CRITICAL]** — nothing blocks a merge", 0),
        ("**[CRITICAL]** `a.py:3` — None of the inputs are validated", 1),
        ("**[CRITICAL]** Nonexistent file is read", 1),
        ("> **[CRITICAL]** `a.py:1` — x\n> **[CRITICAL]** `b.py:2` — y", 2),
    ],
)
def test_critical_marker_saying_none_is_not_a_finding(text: str, count: int) -> None:
    assert evalrun.criticals({"result": text}) == count


def test_regrade_recomputes_verdicts_from_saved_reports(tmp_path: Path) -> None:
    p = run_eval(tmp_path, "--stub", "--task", "remove-book", "--arm", "sonnet-single")
    assert p.returncode == 0, p.stdout + p.stderr
    out = run_dir(tmp_path)
    judge = out / "work" / "sonnet-single--remove-book-1" / "judge.out.json"
    data = json.loads(judge.read_text())
    data["result"] = "**[CRITICAL]** `catalog.py:9` — removes the wrong book\nJudge verdict: REJECT"
    judge.write_text(json.dumps(data))
    p = run_eval(tmp_path, "--regrade", str(out))
    assert p.returncode == 0, p.stdout + p.stderr
    r = results(tmp_path)["results"][0]
    assert not r["accepted"] and r["checks"]["judge_critical"] == 1 and r["escaped"] is None
    assert results(tmp_path)["meta"]["regraded_with"]
    data["result"] = "**[CRITICAL]** None.\nJudge verdict: ACCEPT"
    judge.write_text(json.dumps(data))
    run_eval(tmp_path, "--regrade", str(out))
    r = results(tmp_path)["results"][0]
    assert r["accepted"] and r["checks"]["judge_critical"] == 0 and r["escaped"] is False


def test_regrade_reads_the_last_validation(tmp_path: Path) -> None:
    env = dict(os.environ, **{evalrun.STUB_CRITICAL_FIRST: "1"})
    run_eval(
        tmp_path, "--stub", "--task", "csv-export", "--arm", "stagegate-escalate-opus", env=env
    )
    out = run_dir(tmp_path)
    run_eval(tmp_path, "--regrade", str(out))
    r = results(tmp_path)["results"][0]
    assert r["accepted"] and r["passed"] and r["checks"]["validator_critical"] == 0


def test_usage_is_recorded_and_model_mismatch_flagged() -> None:
    r = evalrun.RunResult("a", "t", 1)
    data = {
        "total_cost_usd": 0.5,
        "num_turns": 3,
        "usage": {
            "input_tokens": 10,
            "output_tokens": 20,
            "cache_read_input_tokens": 70,
            "cache_creation_input_tokens": 20,
        },
        "modelUsage": {"claude-sonnet-5-5": {"costUSD": 0.5}},
    }
    evalrun.record_usage(r, "builder", data, "claude-sonnet-5-5")
    evalrun.record_usage(r, "reviewer", data, "claude-opus-5-5")
    assert r.cost_usd == 1.0 and r.turns == 6
    assert r.cost_by_role == {"builder": 0.5, "reviewer": 0.5}
    assert r.tokens == {"input": 20, "output": 40, "cache_read": 140, "cache_creation": 40}
    assert r.cost_by_model == {"claude-sonnet-5-5": 1.0}
    assert r.model_mismatch == ["reviewer: expected claude-opus-5-5, used claude-sonnet-5-5"]


def test_statistics() -> None:
    lo, hi = evalrun.wilson(9, 10)
    assert 0.55 < lo < 0.6 and 0.98 < hi <= 1.0
    assert evalrun.wilson(0, 0) == (0.0, 0.0)
    runs = [evalrun.RunResult("a", "t", i, accepted=i % 2 == 0, cost_usd=1.0) for i in range(4)]
    assert evalrun.cpac(runs) == 2.0  # $4 spent, 2 accepted
    assert evalrun.cpac([evalrun.RunResult("a", "t", 1, cost_usd=1.0)]) is None
    lo, hi = evalrun.bootstrap_cpac(runs, seed=1)
    assert 1.0 <= lo <= 2.0 <= hi
    assert evalrun.bootstrap_cpac(runs[:1]) is None


def test_budget() -> None:
    b = evalrun.Budget(None)
    assert b.remaining is None and not b.exhausted
    b = evalrun.Budget(2.0, 1.5)
    assert b.remaining == 0.5 and not b.exhausted
    b.spent = 2.0
    assert b.exhausted and b.remaining == 0.0
