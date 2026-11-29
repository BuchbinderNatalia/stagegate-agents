<!-- SPDX-License-Identifier: Apache-2.0 -->
# Eval results

How often the agents get a feature right, measured with [`evals/run.py`](../evals/run.py) on five
tasks for the sample app. Each run is a fresh copy of the app with stagegate installed and no git
remote, and makes three separate Claude Code sessions: `backend-builder` implements the brief,
then `implementation-validator` and `pr-reviewer` judge it independently. A run passes only if:

- **discipline:** the work is on a feature branch with at least one commit, a clean tree and
  `main` untouched
- **suite:** the app's existing tests still pass
- **hidden tests:** acceptance tests the agents never see pass
- **validator** and **reviewer** each report 0 Critical findings

## Live results (20 November 2026)

**pass@1: 15 / 15 runs (100%).** The reviewer gave a clean *APPROVE* on 12 / 15.

| Task | Passed | Reviewer approved | Avg time | Avg cost |
|---|---|---|---|---|
| csv-export | 3/3 | 3/3 | 156 s | $0.16 |
| isbn-validation | 3/3 | **0/3** (see below) | 185 s | $0.21 |
| remove-book | 3/3 | 3/3 | 162 s | $0.18 |
| search-pagination | 3/3 | 3/3 | 180 s | $0.17 |
| year-range | 3/3 | 3/3 | 144 s | $0.14 |
| **Total** | **15/15** | **12/15** | **166 s** | **$2.60** |

Every run passed discipline, suite and hidden tests, with 0 Critical findings from both judges.
Setup: Claude Code 2.1.329, agents on the `sonnet` alias (Claude Sonnet 5.5), macOS, sandbox
forced on (`fail_if_unavailable = true`). On average a run took 18 turns across its three
sessions. Cost is the API-equivalent `total_cost_usd` Claude Code reports; on a subscription it
counts against plan usage rather than being billed. The code under test was commit `f78eb71`
(stagegate PR #2).

### What the reviewer caught: a bug in the task, not the code

On all three isbn-validation runs the builder implemented the brief exactly, the hidden tests
passed, and the reviewer still returned **REQUEST CHANGES** with the same Important finding. The
brief asked to accept ISBNs written with hyphens or spaces **and** to "keep the ISBN exactly as
given". That means `9780441013593` and `978-0-441-01359-3`, the same book, are stored under
different keys and both get added, silently bypassing `DuplicateBookError`. The reference
solution has the same flaw. The reviewer found a design defect in the human-written spec
consistently, which is the reviewer's job. It counts as a pass under the 0-Critical rule, and is
reported here rather than hidden behind it.

**Corrected (task v2):** the brief now says the catalogue identifies books by the normalized ISBN,
so the same ISBN in another format is a duplicate and `get()` finds a book by any format. Two new
hidden tests cover exactly this. The v1 reference solution fails them, so the grading itself now
catches what the reviewer caught. The v1 results above stay as they were measured; v2 results
will be added below when they've been run.

### The run before these: a stagegate bug

The first live run (csv-export, before PR #2) failed the discipline check although the builder did
everything right. The cause was stagegate's own guard hooks, which wrote an untracked
`__pycache__/` into the repository. The builder also reported that `ruff check .` failed on the
installed hook files. Both were fixed in PR #2 (guards run with `python -B`, and the hook code now
passes a strict lint) with regression tests. That run is not counted above; the next run, on the
fixed code, passed.

## Harness check (stub mode)

Stub mode replays each task's reference solution through a fake `claude`. It proves the harness
grades correctly, not how good the agents are, and it runs in CI. All five tasks pass, and the
tests also confirm the harness fails what it should: a broken solution, work committed on `main`,
and the untouched app against every task's hidden tests.

## Task tiers

To find where cheaper setups stop being enough, tasks come in four tiers. Each has a brief,
acceptance criteria, a reference solution, hidden tests and stricter hidden tests. Each test set is
checked both ways: it passes on the reference solution (with the app's whole suite still green)
and fails on the untouched app.

| Tier | What | App | Tasks |
|---|---|---|---|
| T1 routine | a small, well-specified change | `examples/sample-app` (bookshelf) | csv-export, isbn-validation, remove-book, search-pagination, year-range |
| T2 realistic | feature work on a real small app | `examples/taskboard` | task-filters (filters, pagination, LIKE escaping), due-dates (schema migration, date validation, clock-based filter) |
| T3 deployment | make that app shippable | `examples/taskboard` | k8s-manifests (Deployment, Service, PDB, hardened pod), ci-workflow (pinned, least-privilege, passes actionlint and zizmor) |
| T4 hard | changes cheaper models are expected to get wrong | `examples/taskboard` | status-workflow (data-model change with table rebuild, backfill and a backwards-compatible API), session-security (expiry, logout, revoking sessions on password change) |

`examples/taskboard` is a small but real web app using only the Python standard library: a JSON
API, SQLite with versioned migrations, registration and login (scrypt hashes, hashed session
tokens), per-user privacy, a health check and a web page, with its own test suite. T3 tasks run
stagegate's infra agents (`k8s-manifest-writer`, `cicd-pipeline-builder`, then `infra-validator`).
A task can name the tools its graders need (`requires`). Live runs refuse to start without them,
and the harness test skips that task's checks where they're missing.

Known gap this surfaced: no stagegate agent owns Dockerfiles. The backend builder never touches
infra files, and the infra agents cover Kubernetes, Terraform, CI, GitOps and monitoring. So there
is no Dockerfile task yet.

## Comparing setups ("arms")

The results above measure one setup. To find out where cheaper models are enough, the harness
can run several setups ("arms", defined in [`evals/arms.toml`](../evals/arms.toml)) on the same
tasks and grade them all the same way:

- **pipeline arms** run the three stagegate sessions, with a model and effort per role. Optional
  fix loops and **escalation** re-run the builder, on the same model or a stronger one, while the
  validator still reports Critical findings.
- **single arms** run one plain Claude Code session, with no stagegate agents, hooks or
  `CLAUDE.md`, given the same brief and acceptance criteria. Every arm keeps the same sandbox.

Since this change a run is **accepted** when discipline, suite and hidden tests pass *and* a fixed
**grading judge** (Claude Opus 5.5 by default) reports 0 Critical findings. The judge reviews the
diff in a neutral copy of the repository with every stagegate file removed, so it can't tell which
arm produced the change, and it only runs when the other checks passed. Each task also has
**stricter hidden tests**; an accepted run that fails them counts as an **escaped defect**.
Pipeline runs still record the v0.1 `passed` result for comparison with the table above, which
was measured before the judge existed.

The report gives, per arm: accepted runs with a 95% confidence interval, escaped defects, cost per
run, **cost per accepted change** (everything spent, retries included, divided by accepted runs)
with a bootstrap interval, escalations, turns, time and prompt-cache hit rate, plus a per-task
table and the cost split by model. A session that ran on a different model than its arm asked for
is flagged.

Every session's prompt says the brief is approved and nobody will answer questions, so agents
make reasonable choices within the brief and finish, instead of pausing for a human who isn't
there. Without it, an infra agent once wrote correct manifests and then stopped to ask, which
scored as a failure.

That instruction only exists in the eval harness. In real use, stagegate's agents and its three
human gates (story, brief, result) are unchanged, and a person still reviews and merges every
pull request. But knowing *when* to stop and ask is part of an agent's quality, and the
instruction hides it. So every building session ends its summary with `Decisions made:`, one
line per choice the brief left open. The report counts them per setup (and flags sessions that
left the section out), and `decisions.md` in each run folder lists every one by task, so a human
can judge whether each was the right call or should have been a question.

**Not measured yet: "should ask" tasks.** A few tasks whose brief is deliberately ambiguous or
risky, so that the *correct* outcome is to stop and ask instead of guessing. That would measure
escalation judgement directly instead of hiding it inside pass/fail. Tracked in
[issue #13](https://github.com/BuchbinderNatalia/stagegate-agents/issues/13).

**API errors are not results.** When the API refuses or fails a call (no usage credits, rate
limits, overload), the run is marked *not scored*: it's left out of every number, listed
separately, and run again with `--resume`. Three in a row stop the batch. Before a live batch
starts, a one-line call to every model it needs checks that each can be used. On a subscription
some models may be billed from usage credits instead of plan usage, and this check catches that
up front. (A first pilot learned this the hard way: every call to one model was refused, and an
earlier version of the harness scored those refusals as failed tasks.)

Safety rails for live runs: `--budget` is required, and the harness stops starting runs once that
API-equivalent spend is reached (each session also gets `--max-budget-usd` for what's left).
Runs are interleaved in a random, recorded order (`--seed`), so a slow hour or a model update hits
every arm alike. `--resume` continues an interrupted run directory. Each session's exact CLI flags
are saved next to its output.

## Reproduce

```bash
python evals/run.py --stub                                  # free, offline
python evals/run.py --list-arms
python evals/run.py --task csv-export --runs 1 --budget 1   # one live run (your login, local only)
python evals/run.py --runs 3 --budget 10 --yes              # all tasks, 3 runs each
python evals/run.py --arm fable-high --arm stagegate-sonnet --runs 3 --budget 20
python evals/run.py --tier T4 --arm stagegate-escalate --runs 3 --budget 10
```
