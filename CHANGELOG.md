<!-- SPDX-License-Identifier: Apache-2.0 -->
# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Evals compare setups ("arms", `evals/arms.toml`): stagegate pipelines with a model and effort
  per role, fix loops and escalation to a stronger model, and single plain Claude Code sessions.
- A blind grading judge, stricter hidden tests that count escaped defects, and a report with cost
  per accepted change, 95% confidence intervals, cost by model and model-mismatch warnings.
- Live evals need `--budget` and stop starting runs when it's reached; `--seed` interleaves runs
  in a recorded order; `--resume` continues an interrupted run.
- Eval setups with Opus 5.5 as the top reference (`opus-high`, `opus-medium`) and escalation to
  Opus (`stagegate-escalate-opus`).
- `examples/taskboard`: a small, real web app (standard library only) with a JSON API, SQLite
  migrations, login with hashed passwords and session tokens, and its own test suite.
- Six new eval tasks in tiers T2 (realistic features), T3 (Kubernetes manifests, a CI workflow
  graded with actionlint and zizmor) and T4 (a data-model change with backfill, session
  security). Tasks declare their tier, app, agents and the tools their graders need; `--tier`
  selects a tier and the report adds a per-tier table.

### Fixed
- Evals: a report line `**[CRITICAL]** None.` was counted as a Critical finding, which rejected
  a clean run in the pilot. A marker followed by "none", "nothing" or "n/a" is no longer a
  finding. New `--regrade DIR` recomputes a run folder's verdicts from its saved reports, with
  no model calls, so finished results can be corrected.
- Evals: an API error (no usage credits, rate limit, overload) no longer counts as a failed task.
  The run is marked not scored, excluded from the report and retried by `--resume` (the refused
  attempt is kept), and three in a row stop the batch. Live batches first check that every model
  they need can be used.
- Evals: every session is told the brief is approved and nobody will answer, so agents finish
  instead of pausing for a human. Progress is printed as each run ends.
- Evals record the decisions agents made without asking: each building session ends with a
  `Decisions made:` section, the report counts them per setup and flags sessions that left it
  out, and `decisions.md` lists every one by task for a human to judge.

### Changed
- An eval run is now **accepted** only if the grading judge also reports 0 Critical findings
  (`--no-judge` skips it). Pipeline runs still record the v0.1 `passed` result.
- Pipeline eval setups get 2 fix rounds (`fix_loops = 2`); escalation setups use the stronger
  model for one more round after those.

## [0.1.0] - 2026-11-20

First public release, extracted from the delivery pipeline of
[StarPulse](https://starpulse.dev) ([case study](docs/CASE_STUDY.md)).

### Added
- 10 core agents and 2 skills (`/feature-factory` with three human approval gates,
  `/build-with-tests`), rendered from templates with values from `stagegate.toml`.
- Optional infra pack: 9 agents (Terraform, Kubernetes, CI/CD, ArgoCD, monitoring), 3 skills
  and a hardened 3-stage deploy workflow: the plan is published to the run summary *before*
  the approval and apply refuses to run if it changed since; a read-only OIDC role for plans and
  a deploy role trusted only inside the production environment (no stored secrets at all);
  SHA-pinned actions; image-scan gate; GitOps wait on the exact revision. Infra agents run
  offline checks only, inside the sandbox.
- Guard hooks sharing one shell-command parser: commit guard (secrets, `:latest`, forbidden
  patterns, commits/pushes to the default branch, files added in the same command), merge gate
  (green CI only), load-test guard (local hosts only). Fail closed; block with exit 2.
- Claude Code sandbox on by default: credential stores unreadable, network allow-list.
- Stack profiles: `python`, `python-fastapi`, `react-ts`.
- One-command installer (pinned release, optional checksum), uninstaller and doctor.
- Opt-in pytest network guard template.
- 260+ offline tests with a fake `claude` and fake `gh`, a local-only live suite, and a
  success-rate eval with hidden acceptance tests. Live result: 15/15 runs passed (5 tasks x 3),
  clean reviewer approval on 12/15. The other 3 flagged a real flaw in one task's brief
  ([eval results](docs/EVAL_RESULTS.md)).
- CI: tests on Python 3.11 and 3.14, gitleaks, trufflehog, CodeQL, OpenSSF Scorecard,
  dependency review, actionlint, zizmor, release with build provenance.

### Fixed before release
- The guard hooks wrote `__pycache__/` into users' repositories, and the installed hook code
  failed stricter ruff configurations. Found by the first live eval run.

### Fixed (compared with the original StarPulse pipeline)
- The commit guard exited 1, which Claude Code treats as non-blocking, so it never blocked.
- Files `git add`-ed in the same command slipped past the commit guard.
- Builder agents told the agent to push to `main` after every file.
- The deploy pipeline used an unpinned action, long-lived cloud keys and an unverified CLI
  download; a GitOps wait could pass on the previous revision.

[0.1.0]: https://github.com/BuchbinderNatalia/stagegate-agents/releases/tag/v0.1.0
