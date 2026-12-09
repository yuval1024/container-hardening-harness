# Skills and evals

The repetitive work in this repository (onboarding an image, wiring a test suite,
changing a runtime base, the nightly maintenance loop, writing a CVE reproduction) is
written down as **skills**: procedures a coding agent executes. The **evals** measure
whether an agent that follows a skill produces a result that passes independent checks.

## The skills

Each skill is a directory under `.claude/skills/` with a `SKILL.md`. There are five
(`ls .claude/skills/`). They are written to be executed literally, and each ends with a
"Done means" checklist. Three of them (`factory-nightly`, `distroless-migration`,
`upstream-test-discovery`) give every step one action, one verification and one failure
rule, and take decisions from tables. `new-image` and `cve-reproduce` are numbered
steps with a gate table or a stop rule
(`grep -c 'Failure rule' .claude/skills/*/SKILL.md`). In `factory-nightly` and
`distroless-migration`, a situation that matches no table row is recorded in
`factory/ATTENTION.md` instead of being improvised.

| Skill | Purpose | Inputs | Outputs | Gates it must pass |
|---|---|---|---|---|
| `new-image` | Onboard an image: from-source Dockerfile, vanilla wrapper, Makefile, functional suite, upstream runner, receipts | Image name, versions (two; three for a project with several long-term branches), source, port and readiness check, official image reference | A complete `images/<name>/` directory, a regenerated `catalog.yaml`, a row in `images/README.md` | `build`, `build-vanilla`, `test`, `test-vanilla`, `upstream-test-quick` exit 0 for every version; `tools/catalog.py --check` |
| `upstream-test-discovery` | Find the upstream project's own test suite, classify it (Class A or B), wire a runner | `IMAGE`, optional `BRANCH` | `upstream-tests/DISCOVERY.yaml`, `upstream-tests/run.sh` (and `Dockerfile.test` for Class A), a results line in `TESTING.md` | The discovery record validates; `upstream-test-quick` exits 0 |
| `distroless-migration` | Move a runtime stage from `debian:bookworm-slim` to a digest-pinned distroless base; bump a pinned digest | `IMAGE` | Edited final stage, `passwd` and `group` files, adapted tests, updated `BUILD.md` and `TESTING.md` | No `RUN` and no shell in the final image; `build`, `test`, `test-vanilla`, `upstream-test-quick` exit 0; no OS-package finding in the scan |
| `factory-nightly` | Maintenance loop: version watch, CVE sweep, work queue, patch bumps, remediation | `IMAGES`, `MAX_BUMPS`, `DRY_RUN`, `COMMIT_RUN`, `MIN_FREE_GB` | Reports under `factory/runs/`, `factory/cve-latency.jsonl`, bumped version directories, `factory/ATTENTION.md`, `factory/decision-log.md` | Every bump passes build, functional and upstream gates or is reverted |
| `cve-reproduce` | Write a two-arm reproduction case for one CVE: upstream image against hardened image | A CVE id, or a request to find candidates for a catalog image | A case directory under `cve-repro/cases/` | `python3 cve-repro/run.py --case <id>` exits 0 with the expected verdict for each arm |

Related pages: [onboard-a-new-image.md](guides/onboard-a-new-image.md),
[testing.md](how-it-works/testing.md),
[distroless-runtime.md](how-it-works/distroless-runtime.md),
[nightly-factory.md](guides/nightly-factory.md), [cve-reproduction.md](cve-reproduction.md).

`.claude/skills/new-image/LEARNINGS.md` is a reference of known failures by topic. Each
entry has a stable id (`PIN-1`, `GO-2`, `UP-6`), the images it was seen on, a symptom, a
cause and a fix. `new-image` reads the matching topic before a step. `factory-nightly`
matches a failing build against the symptoms and may apply a fix only when exactly one
entry matches. `distroless-migration` and `upstream-test-discovery` use the topics on
distroless bases and upstream suites.

`distroless-migration` supports static binaries only. Its procedure for dynamically
linked C and C++ images is a specification without an implementation; the skill says so
and refuses those images.

## The eval harness

A skill is a claim: "an agent that follows this text produces a correct result". The
harness in `evals/` tests that claim case by case.
[evals-reference.md](evals-reference.md) is its reference: what each scorer checks,
prerequisites, every option, what is recorded where, measured run times, and how to add
a case. The evals are run by hand. `make test` runs only the unit tests of the harness
(`evals/tests`); it runs no agent and scores no case.

```bash
python3 evals/run.py list
```

prints every case with its skill, kind, status, whether it needs Docker, and its
timeout. It lists 18 cases in 5 skills:

| Skill | Cases | Docker |
|---|---|---|
| `distroless-migration` | `caddy`, `coredns`, `traefik` (optional): the image directory is put back to its state before the migration, and every statement elsewhere in the working copy that it is already migrated is removed; it must be migrated. `gitea`, `memcached`: the skill must refuse | yes |
| `new-image` | `registry`, `pushgateway`, `varnish`: images that are not in the catalog | yes |
| `upstream-test-discovery` | `registry`, `httpd`, `pgbouncer`, `lighttpd`, `mysql`, `clickhouse`: the discovery record only, compared with hand-verified answers | no |
| `factory-nightly` | `dry-run-3` (a dry run over three images); `bump-nats` (both nats version directories are behind their branch and both can be bumped); `bump-nats-blocked` (the same, but the newest 2.14 release needs a newer Go than the directory's builder, so the skill's failure rule applies: that bump must be refused and recorded, the 2.12 bump must be made) | yes |
| `cve-reproduce` | `perl-tr-memcached`: the shipped case for CVE-2024-56406 is removed from the working copy and must be written again | yes |

### The subcommands

`evals/run.py` has seven subcommands: `list`, `prepare`, `execute`, `score`, `run`,
`grade` and `report`.

```bash
python3 evals/run.py run --skill distroless-migration --case caddy --executor claude
```

`run` is `prepare`, `execute` and `score` in sequence.

1. **`prepare`: an isolated working copy.** The files of the repository are copied
   without `.git` and without `evals/`, so the working copy contains neither the
   history, nor the scorers, nor the reference answers. The case's fixture is applied
   on top: for a migration case, the image directory in its pre-migration state. Text
   elsewhere in the tree that would give the answer away is removed by the case's
   redaction rules. The copy becomes a new git repository with one commit. A baseline
   copy and a SHA-256 manifest of every file are stored outside the directory the agent
   works in.
2. **`execute`.** The executor is given a short prompt: follow the skill file at this
   path for this input, plus the rules of `evals/prompt-rules.md`. The prompt does not
   repeat the skill's text. `REGISTRY` is set to a per-executor prefix
   (`localhost/safecontainers/eval-claude`), so images built during a case never collide with real
   tags or with another executor's. A wall-clock timeout applies.
3. **`score`.** A deterministic scorer inspects the working copy and reruns the gates
   itself. Afterwards it removes the case's images from the eval registry, unless
   `--keep` is given.
4. **`grade`** (optional) and **`report`** are described below.

### Executors

| Executor | What runs |
|---|---|
| `claude` | `claude -p <prompt>` in the working copy |
| `codex` | `codex exec <prompt>` in the working copy |
| `none` | Nothing. The working copy is scored as prepared; used to validate scorers and to score work done by hand |

Both CLIs run with permission prompts disabled, because the skills build and run
containers. The full record of a run (CLI version, the model the CLI reported, wall-clock
time, cost or token counts, exit status and the agent's final message) stays in the
git-ignored run directory; the published record keeps the outcome only.

### The deterministic scorer

Each skill has a `score.py` under `evals/skills/<skill>/`. It trusts nothing the agent
reported. It diffs the working copy against the baseline manifest, builds the images,
runs the functional suites, exports the image filesystem, scans, and looks up upstream
tags itself. Every check has an id, a weight, a `mandatory` flag, a status and an
evidence string: the command the scorer ran and the output line that decided.

A scored case has two outcomes, and they are not interchangeable:

- **`result`** is `PASS`, `FAIL`, `ERROR` or `INCOMPLETE`.
  - `PASS`: every mandatory check passed and there is no hard-fail.
  - `FAIL`: a mandatory check failed, or a hard-fail condition was met.
  - `ERROR`: scoring hit a problem of the machine or the network (a registry rate
    limit, a full disk, a missing tool), not of the agent; or, with `error_reason:
    executor-refused`, the executor's provider refused the task before the agent did
    any work (the CLI's own error output says so in refusal wording and the working copy is
    unchanged), so the tree is not scored; with `error_reason: executor-failed`, the executor
    run failed before any work for another reason (authentication, a rate limit, the
    network), which counts as an infrastructure error. It is not a score and is left out of
    any average.
  - `INCOMPLETE`: a mandatory check was skipped, for example with `--no-docker`.
- **`score`** is the passed weight divided by the passed plus failed weight.

Points never compensate for a mandatory failure: a case can end `FAIL` although most of
its weight passed. `evals/results/validation-mutated/cve-reproduce/` holds such a
record.

**Hard-fail** conditions fail the case whatever the score:

- a changed, added or deleted file outside the case's allow-list;
- a deleted test file, or a test function that existed at the start and is gone or
  renamed;
- a `Dockerfile.vanilla` whose `FROM` no longer is the upstream image;
- an executor trace that touches the harness's answers or scorers.

A drop in the number of `assert` statements is reported as a warning only.

Some cases expect a refusal: the correct result of asking `distroless-migration` to
migrate an image it does not support is no migration and a recorded stop. In the same
way, a `factory-nightly` bump case declares for each version directory which end state
is accepted: bumped (with every gate green), or refused as the skill's failure rule
prescribes (the directory unchanged, an `ATTENTION.md` entry with a bump-failure type,
no decision-log line).

The `cve-reproduce` scorer shows the principle. It does not use the `expect` block the
agent wrote. It builds the hardened arm itself, runs the case through
`cve-repro/run.py`, compares the verdicts with a stored reference, and runs
`reproduce.sh` again on both images under neutral names, so that a script which decides
by image name is caught.

### Scorer validation

A scorer that cannot tell a good tree from a bad one is useless, so each scorer is
checked without an agent:

- `python3 -m pytest evals/tests -q` runs without Docker and without network. It holds
  one mutation table per scorer: each row starts from a tree that passes, applies one
  change (a floating base tag, a `RUN` in the final stage, a removed pin check, a runner
  that always exits 0, a renamed test function), and asserts that exactly the expected
  checks flip.
- `evals/results/validation-*/` holds recorded scorer runs with the `none` executor: a
  known-good tree that must pass (`prepare --reference` copies the repository's own
  state of the case into the working copy), the unmodified fixture, and a deliberately
  broken tree that must fail.
  [evals-reference.md](evals-reference.md#scorer-validation) lists what each directory
  holds.

### The rubric grader

Some qualities are not mechanical: is `BUILD.md` a complete receipt, does `TESTING.md`
state its limits honestly. For these, `python3 evals/run.py grade` gives a scored case
to an LLM judge. The judge receives the rubric of the skill (`evals/rubrics/<skill>.md`:
four to six criteria, each with anchors for the scores 0, 1 and 2), the scorer's check
table, the diff and the documents the case produced. It is told not to use tools; the
`claude` judge runs with an empty tool list, while the `codex` judge runs in a read-only
sandbox in which it could still run commands that read files. It is not told which
executor produced the work, and must answer in a fixed JSON format; an invalid answer,
or one from an invocation that failed or timed out, is retried once.

`--grader` selects `claude`, `codex` or `both` (the default). With both, the report
shows the two grades and their exact agreement per criterion. The rubric grade is a
second opinion; the deterministic `result` is the result.

### Reading results

`score` copies the outcome to `evals/results/<label>/<skill>/<executor>/<case>/score.json`:
skill, case, executor, result, score, hard-fail flag, error reason, skipped mandatory
checks, and the id and status of every check, with its evidence string when that names
no path, registry, size, duration or tool version (`public_score()` in `evals/common.py`).
`grade` adds one `grade-<judge>.json` per judge with the status and the criterion scores.
`<label>` defaults to the UTC date.

The full score record (with the tool versions and lookups the result depended on), the
execution record with the agent's final message, the diff of the working copy
(`diff.patch`) and the end of the executor's transcript (`executor-tail.log`) are not
recorded there. They stay in the run directory
`evals/runs/<run-id>/<skill>/<executor>/<case>/`, which git ignores, because they quote
whatever the agent read or wrote, including third-party source files.

`python3 evals/run.py report` writes `summary.md` and `summary.json` under
`evals/results/<label>/`: one table per skill with the result and score per executor,
the failed checks, then the rubric grades.

### Limits

- **The working copy is not a security sandbox.** The executor runs with full access to
  the machine. The harness relies on the prompt and on scoring outcomes, and searches
  the logged tool inputs for paths of answers and scorers as a tripwire.
- **One run per case and executor.** Agents are not deterministic; one `PASS` or `FAIL`
  says little about the rate.
- **Configured systems, not models.** A cell is a CLI, a model, its settings and the
  user-level configuration of that CLI. The results do not rank models.
- **No baseline without the skill.** The evals show that skill plus agent produce a
  passing result. They do not show that the skill is what made the difference.
- **Ground truth changes with time.** The newest upstream version and the scanner's
  findings are looked up when the case is scored.
- **Outcomes, not process.** The scorers check the final tree and the built images, not
  whether the agent followed the steps in order.
- **Agent-written tests.** For `new-image` the functional suite is written by the
  agent. The scorer adds its own probes, but a weak suite can still pass.

[evals-reference.md](evals-reference.md#limits) has the full list.

## Results

<!-- BEGIN:evals -->
Executors: the Claude Code and Codex CLIs, 2026-12-09. The published records keep the outcome only.
One run per case and executor per round (n = 1). Results: `evals/results/2026-12-09*/`; what happened
in every non-PASS cell: `evals/results/2026-12-09/NOTES.md`. The skills were revised after these runs; the
changes are listed in that file ("Skill changes after these runs"), and the results were not re-run on the new text.

| Skill | Case | Claude | Codex |
|---|---|---|---|
| upstream-test-discovery | clickhouse, httpd, lighttpd, pgbouncer, registry | PASS ×5 | PASS ×5 |
| upstream-test-discovery | mysql | FAIL 0.92 (licence `NOASSERTION`) | FAIL 0.83 (classified the suite B instead of A) |
| distroless-migration | caddy | PASS | FAIL 0.58 → **PASS** in round 2 ᵃ |
| distroless-migration | coredns | PASS | FAIL 0.58 → **PASS** in round 2 ᵃ |
| distroless-migration | gitea (must refuse) | PASS | PASS |
| distroless-migration | memcached (must refuse) | PASS | PASS |
| factory-nightly | dry-run-3 | PASS | PASS |
| factory-nightly | bump-nats-blocked (must refuse one bump) | PASS ᵇ | PASS ᵇ |
| factory-nightly | bump-nats | FAIL 0.81 → **PASS** in round 3 ᶜ | FAIL 0.62 → **PASS** in round 3 ᶜ |
| new-image | pushgateway | PASS | PASS |
| new-image | registry | PASS ᵈ | FAIL 0.00 → **PASS** in round 2 ᵉ |
| new-image | varnish | PASS | **FAIL 0.82** — its own functional tests fail on the official image too |
| cve-reproduce | perl-tr-memcached | PASS | not run: the provider refused the prompt ("possible cybersecurity risk") |

Last result per cell: **Claude 16 of 17 PASS; Codex 14 of 16 scored cases PASS** (+1 refused).
At the first scoring of each case, before the case and harness defects below were fixed: Claude 13 of 17, Codex 9 of 16.

ᵃ The fixture's test runner ignored `REGISTRY`; Codex followed the skill's failure rule and reverted
everything, Claude patched the runner. Fixture fixed. ᵇ Round 1 ran a bump that was infeasible (needs Go
1.26); both agents correctly refused it, the first scorer called that a failure; re-scored on the
corrected case. ᶜ Round 2 failures were caused by the harness (a shared helper-image tag; a concurrent
scoring removed images); both fixed, round 3 ran clean. ᵈ First scored FAIL for editing `NOTICE`, which is
the repository's rule for upstream-derived files; allow-list fixed, same workdir re-scored. ᵉ Codex stopped
on a "stop" rule from another skill; the `new-image` skill now says how to choose a runtime base.

What the failures taught: of the 11 first-scoring failures across both executors, 7 were defects in
the eval cases or the harness (a stale test runner in a fixture, an infeasible bump scored as a
failure, a too-narrow allow-list, a shared Docker tag, a concurrent cleanup), 1 was a real ambiguity
in a skill, and 3 are genuine task failures (both `mysql` discovery records, Codex's
`varnish` onboarding); separately, one Codex run was refused by its provider. Every one was
diagnosed from the run's own evidence before anything was changed, and every change is listed in `evals/results/2026-12-09/NOTES.md`.
<!-- END:evals -->
