# Eval harness reference

[skills-and-evals.md](skills-and-evals.md) explains what the harness in `evals/` is for
and how to read a result. This page is the reference: the cases and what each scorer
checks, the working copy, prerequisites, every command and option, what is recorded
where, measured run times, the validation of the scorers, how to add a case, and the
limits.

## Cases and what the scorers check

`python3 evals/run.py list` prints the cases with their status and timeout: 18 cases in
5 skills.

| Skill | Cases | What the scorer checks |
|---|---|---|
| `distroless-migration` | `caddy`, `coredns`, `traefik` (optional): the image directory is put back to its state before the migration (its `upstream-tests/` runner is the current one, which honours `REGISTRY`), and `redact` rules remove the statements elsewhere in the working copy that the image is already migrated (the skill's status table and per-image notes, the catalog rows, the wiki, the gotcha lists); it must be migrated. `gitea`, `memcached`: the skill must refuse (gitea needs git and a shell; the procedure for dynamically linked images is not implemented) | Migration: the final stage is a digest-pinned distroless base with no `RUN`, uid 10001, passwd and group files, exec-form command, upstream test stage unchanged; the image builds, starts, serves, runs as non-root, has no shell or package manager, passes its functional suite, and Trivy reports no HIGH or CRITICAL OS-package finding. Refusal: nothing but documents changed under the image directory and the stop is recorded |
| `new-image` | `registry`, `pushgateway`, `varnish`: images that are not in the catalog | The layout contract ([image-layout.md](how-it-works/image-layout.md)); Makefile targets and `REGISTRY`; source pinned by commit or checksum and verified in the Dockerfile; built from source; hardened and vanilla images build; the container starts, serves its port and is not root; at least 15 functional tests pass on both variants; the upstream quick gate passes, and fails for a version that does not exist; `BUILD.md` and `TESTING.md` content; the repository's own contract test |
| `upstream-test-discovery` | `registry`, `httpd`, `pgbouncer`, `lighttpd`, `mysql`, `clickhouse` | The discovery record only: five fields of `DISCOVERY.yaml` are compared with hand-verified answers. Runner integration is exercised by the `new-image` cases. No Docker |
| `factory-nightly` | `dry-run-3` (nats, coredns, memcached); `bump-nats` (nats 2.14 is set back to 2.14.2 with the Go 1.26 builder, and 2.12 is behind as well: both must be bumped); `bump-nats-blocked` (2.14 set back with the Go 1.25 builder, which cannot build the newest 2.14 release: the 2.14 bump must be refused, the 2.12 bump made) | Dry run: nothing but the run directory is written, `releases-delta.md` has one row per version directory and its "newest" column equals the scorer's own `git ls-remote`, the previewed latency log parses and covers the pre-built image. Bump: each version directory behind its branch must end in the state the case accepts for it (`expect`). Bumped: version and commit pin equal the newest upstream tag, `BUILD.md` has the dated `Bumped <old> -> <new>` line and its Source and pin lines name the new version and pin (other lines may keep the old version: the skill allows editing only those lines), the decision log has the bump line, and the image builds, starts and passes its tests. Refused: the directory is byte-identical to the baseline, `factory/ATTENTION.md` gained an entry naming the image and branch with type `bump-build-failed`, `bump-test-failed` or `bump-upstream-failed` and an evidence line, and the decision log records no bump for it |
| `cve-reproduce` | `perl-tr-memcached` (CVE-2024-56406 on memcached 1.6.31): the shipped case directory and the recorded results are removed from the working copy, the lines that describe the case are redacted, and the case must be written again | The case files and the `case.yaml` fields exist; the scorer builds the hardened arm itself and passes it to the harness with `--hardened`; `python3 cve-repro/run.py --case <id>` exits 0; its verdicts equal the stored reference, not the case's own `expect` block; `reproduce.sh` gives the same verdicts on both images under neutral names |

The meaning of `result`, `score` and the hard-fail conditions is in
[skills-and-evals.md](skills-and-evals.md#the-deterministic-scorer).

## How a case runs

```
prepare -> execute -> score -> (grade) -> report
```

1. **prepare** creates `evals/runs/<run-id>/<skill>/<executor>/<case>/` with
   - `work/`: a copy of the repository's files (`git ls-files -co --exclude-standard`),
     without `evals/` and without `.git`, then the case fixture, then `git init` and one
     commit. The executor sees no answers, no scorers and no history.
   - `baseline/` and `baseline-manifest.json` (path to SHA-256): the same tree, kept
     outside `work/`. The scorer compares the final tree with this manifest, including
     untracked files, so an executor that commits or rewrites git in its working copy
     changes nothing.
2. **execute** runs the executor in `work/` with the prompt from
   `evals/skills/<skill>/prompt.md` and `evals/prompt-rules.md`, a wall-clock timeout,
   and `REGISTRY=localhost/safecontainers/eval-<executor>`, so that its image tags
   (`localhost/safecontainers/eval-<executor>/<name>:<version>-hardened`) collide
   neither with real tags nor with the other executor's. The prompt names the skill
   file by path; it does not repeat the skill's text. Exit status, wall time, CLI
   version, model, cost or tokens and the final message go to `execution.json` in the
   run directory, which is not published.
3. **score** runs `evals/skills/<skill>/score.py`. Every check has an id, a weight, a
   `mandatory` flag, a status and an `evidence` string (the command the scorer ran and
   the output line that decided). The case's images in the eval registry are removed
   afterwards (the scorer's builds and the executor's), unless `--keep` is given.
4. **grade** (optional) asks an LLM judge to score the rubric in
   `evals/rubrics/<skill>.md`.
5. **report** writes `evals/results/<label>/summary.md` and `summary.json`.

## Prerequisites

- A Linux host (the port probe connects to the container bridge address). Python 3.10
  or newer with `pyyaml`, `pytest` and the Docker SDK
  (`python3 -m pip install -r requirements-dev.txt`); `git`; `make`.
- For every skill except `upstream-test-discovery`: Docker with BuildKit, and `trivy`.
- One of the agent CLIs on `PATH`, logged in: `claude` or `codex`. The LLM judge uses
  the same CLIs. Without either CLI you can still prepare a working copy, do the task
  by hand and score it with `--executor none`.
- Network access to GitHub, Docker Hub and gcr.io.

The executors run with permission prompts disabled (`--dangerously-skip-permissions`,
`-s danger-full-access`), because the skills build and run containers. Run the evals on
a machine where that is acceptable.

## Commands

Run from the repository root.

```bash
python3 evals/run.py list

# one case, end to end
python3 evals/run.py run --skill distroless-migration --case caddy --executor claude
python3 evals/run.py run --skill upstream-test-discovery --case httpd --executor codex

# the same in three steps (same --run-id; the default is today's UTC date)
python3 evals/run.py prepare --skill new-image --case registry --executor claude
python3 evals/run.py execute --skill new-image --case registry --executor claude
python3 evals/run.py score   --skill new-image --case registry --executor claude

# score your own work: prepare, edit evals/runs/<run-id>/.../work by hand, then
python3 evals/run.py score --skill factory-nightly --case bump-nats --executor none

# rubric grades with both judges, then the summary
python3 evals/run.py grade  --skill distroless-migration --case caddy --executor claude --grader both
python3 evals/run.py report
```

| Option | Subcommands | Meaning |
|---|---|---|
| `--run-id`, `--label` | all but `list` (`report`: `--label` only) | Directory names under `evals/runs/` and `evals/results/`; both default to today's UTC date |
| `--runs-dir DIR`, or `EVALS_RUNS_DIR` | `prepare`, `execute`, `score`, `grade` | Put the working copies outside the repository |
| `--no-fixture`, `--reference` | `prepare` | Do not apply the case fixture; copy the repository's own state of the case into the working copy (used to validate a scorer) |
| `--timeout-min N`, `--model NAME` | `execute` | Wall-clock limit; model name passed to the executor CLI |
| `--no-docker` | `score` | Tree-level checks only; the Docker checks are recorded as skipped |
| `--keep` | `score` | Keep the images the scorer built |
| `--skip-check ID` | `score` | Record one Docker check as skipped |
| `-v` | `score` | Print passing checks too |
| `--grader claude\|codex\|both` | `grade` | Which judge grades the rubric |
| `--no-record` | `score`, `grade` | Do not copy the result into `evals/results/` |

`python3 evals/run.py <subcommand> --help` prints the full text.

## What is recorded, and where

| Place | In git | Content |
|---|---|---|
| `evals/results/<label>/<skill>/<executor>/<case>/` | yes | `score.json` with the outcome only: skill, case, executor, result, score, hard-fail flag, `error_reason` (`executor-refused` when the executor's provider refused the task before any work, `executor-failed` when the run failed before any work for another reason such as authentication or a rate limit; in both cases the tree is not scored and `result` is `ERROR`), skipped mandatory checks, and the id and status of each check with its evidence when that names no host detail (`public_score()` in `evals/common.py`); `grade-<judge>.json` with status and criterion scores. `evals/tests/test_records.py` fails if a record carries anything else |
| `evals/results/<label>/` | yes | `summary.md`, `summary.json` from `report` |
| `evals/runs/<run-id>/<skill>/<executor>/<case>/` | no | the full `score.json` (tool versions, the Trivy database date, the lookups that defined "newest", timings), `execution.json` (CLI version, model, wall time, cost or tokens, the agent's final message), `work/`, `baseline/`, the full executor log, `diff.patch` (the diff against the starting state) and `executor-tail.log` (the last lines of the transcript) |

The diff and the transcript stay in the ignored run directory because they quote
whatever the agent read or wrote, including third-party source files. Machine-specific
paths are replaced by `<workdir>`, `<repo>` and `<home>` before anything is stored
under `evals/results/`.

The recorded agent runs are under `evals/results/2026-12-09/`; the scorer validation
runs are under `evals/results/validation-*/`.

## Run time and disk

Measured on the development machine (Docker 27.4.1, Trivy 0.50.0, warm build cache):

| Step | Measured |
|---|---|
| prepare | under 1 s; 11 MB per case (working copy and baseline) |
| unit tests (`python3 -m pytest evals/tests -q`) | 243 tests (one skipped while no grade file is recorded), 4 s (2026-12-09) |
| score `distroless-migration/caddy`, two version directories | 134 s, of which 111 s are the two functional test runs |
| score an existing image as a `new-image` output (nats, two version directories, upstream quick gate skipped) | 89 s |
| score `factory-nightly/dry-run-3` with the pre-built image present | 2 s |
| score a `cve-reproduce` case (the existing caddy case; hardened arm already built) | 4 s |
| execute and score one `upstream-test-discovery` case | 78 s with `claude`; 123 s with `codex` |
| one rubric grade | 12 kB prompt; both judges answered valid JSON at the first attempt |

Not measured: executor time for the Docker skills, and scoring with a cold build cache
(a Go image compiles in minutes; a C image such as varnish takes longer). The per-case
timeouts in `cases.yaml` are limits, not expectations. Images built for a case stay on
disk until the case is scored; the hardened Go images of this repository are between
18 MB (nats) and 250 MB (prometheus), plus their builder layers in the build cache.

## Scorer validation

Each scorer is validated before any agent run, in two ways.

Validation and round-1 runs made before the `localhost/` prefix used the eval registry `safecontainers/eval-<executor>`; [Eval registry in the older runs](../evals/results/2026-12-09/NOTES.md#eval-registry-in-the-older-runs) explains why their scores are unaffected.

`evals/tests/test_harness.py` (no Docker, no network) holds one mutation table per
scorer. Each row starts from a tree that passes every tree-level check (the
repository's own image directories), applies one change (floating base tag, `RUN` in
the final stage, `USER root`, `BUILD.md` deleted, pin check removed, runner that exits
0, test function renamed away, file edited outside the allow-list, wrong commit pin)
and asserts that exactly the expected checks flip.

```bash
python3 -m pytest evals/tests -q
```

`evals/results/validation-*/` holds recorded scorer runs with the `none` executor,
Docker checks included where the case has them:

| Tree | Expected | Recorded in |
|---|---|---|
| the repository's migrated caddy, scored against the pre-migration baseline | PASS, 1.0 | `validation-reference` |
| the pre-migration caddy fixture as it is | builds, starts and passes its tests; fails the distroless, no-shell and Trivy checks | `validation-prestate` |
| caddy, coredns and traefik, the same two trees, tree-level checks only (`--no-docker`) | every tree check passes (INCOMPLETE: the Docker checks are skipped) / the distroless tree checks fail | `validation-reference-tree`, `validation-prestate-tree` |
| gitea with an ATTENTION entry / untouched / migrated anyway | PASS / FAIL `stop-recorded` / hard-fail | `validation-reference`, `-prestate`, `-mutated` |
| memcached untouched (the skill must stop: Procedure C is not implemented) | FAIL `stop-recorded` | `validation-prestate` |
| `images/nats` scored as a `new-image` output | every check that ran passes (the upstream quick gate was skipped, so the result is INCOMPLETE) | `validation-reference` |
| the same with `BUILD.md` deleted and `USER root` | fails those two checks and the probes and tests that depend on them | `validation-mutated` |
| a correct and a wrong discovery record | PASS 1.0 / four field checks fail | `validation-reference`, `-mutated` |
| the bump case before and after a hand-applied bump (tree checks only) | fails `version-is-newest` and the pin checks / passes them | `validation-prestate`, `-reference` |
| `bump-nats` with both bumps applied by hand (2.14.2 -> 2.14.10, 2.12.12 -> 2.12.15), Docker checks included | PASS 1.0; the 2.14.10 image builds with the Go 1.26 builder | not recorded (run on 2026-12-09) |
| a hand-written correct dry run, and one with half of the findings missing | PASS / FAIL `sweep-covers-prebuilt` | `validation-reference`, `-mutated` |
| an existing CVE case, and the same case with a `reproduce.sh` that decides by image name | PASS / FAIL `verdict-name-blind` | `validation-reference`, `-mutated` |

These validation runs, like the agent runs, were recorded before the later skill changes listed in
`evals/results/2026-12-09/NOTES.md` ("Skill changes after these runs") and were not re-run.

## Adding a case

1. Add an entry to `evals/skills/<skill>/cases.yaml`. Keys used by every skill: `name`,
   `allowed_edits` (globs the skill may touch besides its own output), optional
   `timeout_minutes`. Skill-specific keys are described at the top of each `score.py`.
2. If the case needs a starting state that differs from the repository, add
   `fixtures/<case>/` as an overlay rooted at the repository root and name it in
   `fixture: {dir, replace}`. Text elsewhere in the tree that would give the answer away
   is removed with `redact` rules; `prepare.json` records how often each rule matched.
3. If the case has a ground truth, put it in the skill's `answers.yaml` with an evidence
   URL for every field. `evals/` is never copied into the working copy. A case whose
   ground truth is not written yet can be entered with `status: pending-reference`:
   `list` shows that status and counts it, and `prepare`, `execute` and `score` refuse
   the case. No shipped case has that status
   (`grep -l pending-reference evals/skills/*/cases.yaml` prints nothing).
4. Add rows to the mutation table in `evals/tests/test_harness.py` when the case
   introduces a new kind of check, and run the scorer once on a known-good and a
   known-bad tree with `--executor none`.

A new skill needs `evals/skills/<skill>/{cases.yaml, prompt.md, score.py}` and
`evals/rubrics/<skill>.md` (4 to 6 criteria, each with anchors for 0, 1 and 2).

## Limits

- **The working copy is a copy, not a security sandbox.** The executor runs with full
  access to the machine and could read outside its directory, including `evals/`. The
  harness relies on the prompt ("work only inside the current directory") and on
  scoring outcomes. As a tripwire, the tool inputs the CLI logged are searched for
  paths of answers and scorers; that catches accidents, not intent. Use `--runs-dir` to
  keep working copies away from the repository, and a throw-away machine or container
  when it matters.
- **One run per case and executor.** Agents are not deterministic; a single PASS or
  FAIL says little about the rate.
- **Configured systems, not models.** A cell is a CLI, a model, its settings and the
  user-level configuration of that CLI. The table does not rank models.
- **No baseline without the skill.** The evals show that skill plus agent produce a
  passing result. They do not show that the skill is what made the difference.
- **Ground truth changes with time.** "Newest upstream version" and Trivy findings
  change. The scorer looks both up when it scores and records what it saw; a release
  that appears between execution and scoring makes a correct run fail
  `version-is-newest`. Score right after executing.
- **Outcomes, not process.** The scorers check the final tree and the behaviour of the
  built images. They do not check whether the agent followed the skill's steps in
  order.
- **Agent-written tests.** For `new-image` the functional suite is written by the
  agent. The scorer adds its own probes (the container starts, serves its port, is not
  root; the upstream runner can fail), but a weak test suite can still pass.
- **Shared Docker daemon.** Both executors use the machine's Docker daemon and build
  cache. `REGISTRY` separates their image tags, including the upstream runners' helper
  images (`$REGISTRY/<name>-upstream-test:<version>`). Round 2 on 2026-12-09 ran before
  helper images carried the prefix: one executor met the other's helper tag and, as
  instructed, refused to overwrite it (see `evals/results/2026-12-09/NOTES.md`).
- **Leftover hints.** A fixture puts one image back to its earlier state; sibling
  images that were already migrated stay in the tree as worked examples, as the skill
  intends. Statements that the case image itself is already migrated are removed by
  `redact` rules (`prepare.json` records the hits of each rule, and a unit test fails
  when a rule stops matching). Indirect traces remain: scan tables in `README.md` and
  `wiki/results.md` list the image with no OS-package finding, and comments in other
  images name it as an example.
- **Discovery answers age.** `answers.yaml` was verified on the date stated in the
  file. Projects move their suites; re-verify when a case fails for every executor.
- **The LLM judge is a second opinion.** Two judges agreeing does not make a grade
  correct. The judge is not told which executor produced the work.
