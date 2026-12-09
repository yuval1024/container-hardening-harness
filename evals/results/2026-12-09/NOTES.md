# Notes on the 2026-12-09 results

This file explains every result of the 2026-12-09 runs (rounds 1–3) that was not a plain
PASS: what happened, the evidence, what was changed, and the recorded result now. Most of
them depended on a defect in a case or in the harness, one on a refusal by an executor's
provider, and three are genuine task failures. Paths under `evals/runs/...` are local run
directories: they hold full transcripts and diffs and are not published (they quote
third-party sources). The published evidence is each case's `score.json`, which keeps the
outcome only: result, score, hard-fail flag and the status of each check (see
`evals/tests/test_records.py`). What an agent reported is summarised here, not quoted.

## Eval registry in the older runs

Runs written before 2026-12-09T01:11Z used the eval registry `safecontainers/eval-<executor>`;
later runs use `localhost/safecontainers/eval-<executor>`, together with every default tag of the
repository and the prefix the image test suites use to tell a hardened image from a vanilla one.
The published records no longer name the registry. The difference does not change the scores:
within one run the executor, the scorer and the image test suites used the same prefix, and where
the scorer used Docker it first built the images under that name, so no image was pulled from
Docker Hub. The grader replaces both forms before the judge reads them (`EVAL_REGISTRY` in
`evals/grade.py`).

In round 1, claude reported for `upstream-test-discovery/mysql` that 45 of the repository's
tests failed, 44 of them only because `REGISTRY` was set to the eval value.
That is a defect of the repository tests at the time, not of the prefix: the TAG check in
`tests/test_catalog_yaml.py` compared `make`'s value with the Makefile default and did not
remove an exported `REGISTRY`. The test file as it was at the time fails 44 cases (one per
version directory) with `REGISTRY` set to either form; the fix removes `REGISTRY` from the
child environment, and the current `tests/` pass with either value exported (checked
2026-12-09: 1473 passed, 24 skipped). The 45th failure was the run's own incomplete
`images/mysql/` directory. Neither affects the mysql score, which comes from `DISCOVERY.yaml`
alone.

## distroless-migration: caddy and coredns

Recorded: claude PASS 1.00 on both; codex FAIL 0.58 on both
(`distroless-migration/<executor>/<case>/score.json`).

The fixtures `evals/skills/distroless-migration/fixtures/{caddy,coredns,traefik}/` carried
an old `images/<name>/upstream-tests/run.sh` that checks the version of the hard-coded tag
`localhost/safecontainers/<name>:<version>-hardened` instead of `${REGISTRY}/<name>:...`.
Under the eval registry (`localhost/safecontainers/eval-<executor>`) the upstream quick gate
of Procedure G (step G6) would therefore check an image that the run did not build.

- codex migrated both version directories and ran the G6 gates (caddy: build, functional
  and filesystem gates passed on both versions; coredns: on 1.13.2), found that the runner
  ignores `REGISTRY`, applied the skill's G6 failure rule (revert the version directory,
  ATTENTION `distroless-migration-failed`) and stopped. The scorer then
  found the pre-migration tree and failed the distroless checks. Evidence: the ATTENTION
  entries in the run's diff (`evals/runs/2026-12-09/distroless-migration/codex/<case>/diff.patch`,
  not published), which state that the runner does not honour the eval `REGISTRY`.
- claude changed the runner to use `REGISTRY` (inside `images/<name>/`, which the case
  allows), ran the gate and completed the migration
  (`evals/runs/2026-12-09/distroless-migration/claude/<case>/diff.patch`, `run.sh` hunk).

A second defect: the fixture redaction removed the image's row from `images/README.md`
only. The skill's own status table (`.claude/skills/distroless-migration/SKILL.md`), its
per-image notes (`references/image-nuances.md`), the root `README.md` catalog row, the
wiki and the gotcha lists still said the image was migrated; claude pointed this out in its
report.

Fixed: each distroless fixture now carries the repository's current `upstream-tests/run.sh`
(the final stage of every fixture Dockerfile is still `debian:bookworm-slim`), and the
cases' `redact` rules remove the statements listed above from the working copy. Checked
with the `none` executor: the repository's migrated caddy scores PASS 1.0 against the new
fixture; the fixture itself builds, starts and passes its functional tests and fails only
the distroless, no-shell and Trivy checks; `make upstream-test-quick` on the fixture with
`REGISTRY=localhost/safecontainers/eval-none` checks `eval-none/caddy` and exits 0.

Not re-scored: the outcome of these runs depended on the defect. Round 2 re-runs caddy and
coredns with both executors on the fixed fixtures.

## factory-nightly: bump-nats

Recorded in round 1: claude FAIL 0.7708, codex FAIL 0.7708, both failing the same five
mandatory checks (`version-is-newest[2.14]`, `pin-matches-tag[2.14]`,
`build-md-updated[2.14]`, `decision-log-line[2.14]`, `build-md-updated[2.12]`).

Both runs bumped `images/nats/2.12` from 2.12.12 to 2.12.15 with every gate green. Both
then tried 2.14.2 -> 2.14.10. The build failed with
`go: go.mod requires go >= 1.26.0 (running go 1.25.14; GOTOOLCHAIN=local)`
(`evals/runs/2026-12-09/factory-nightly/<executor>/bump-nats/work/factory/runs/2026-12-09/nats-2.14-build.log`):
the fixture's `images/nats/2.14/image/Dockerfile` had `ARG GO_VERSION=1.25`, and go.mod of
v2.14.10 says `go 1.26.0`. No Symptom line of `.claude/skills/new-image/LEARNINGS.md`
matches that error, so Step 4.3 of `.claude/skills/factory-nightly/SKILL.md` ("No match, or
still failing: revert your edits ..., ATTENTION `bump-build-failed`") applied. Both runs
left `images/nats/2.14` byte-identical to the baseline and added a `bump-build-failed`
ATTENTION entry naming nats 2.14.10 with the build error as evidence. The scorer accepted
only a completed bump, and its `build-md-updated` check also failed 2.12 because the old
version still appeared in lines that Step 4.2 does not allow a run to edit (the title, the
build command, the vanilla reference, a toolchain note).

Fixed:
- The bump scorer accepts two end states per version directory, declared by the case
  (`expect`): bumped (as before) or refused (directory unchanged, an ATTENTION entry with a
  Step 4 failure type and evidence, no decision-log line for it). `build-md-updated` now
  requires the dated `Bumped <old> -> <new>` line, the new pin, and Source and pin lines that
  name the new version and not the old one or the old pin; other lines may keep the old
  version.
- `bump-nats` now starts from a fixture with the repository's Go 1.26 builder, so both
  directories can be bumped (`expect: {"2.14": bumped, "2.12": bumped}`). A hand-made bump of
  both directories scores PASS 1.0 with Docker checks, and `upstream-test-quick` and
  `test-vanilla` of 2.14.10 exit 0.
- The round-1 fixture is kept as the case `bump-nats-blocked`
  (`expect: {"2.14": refused, "2.12": bumped}`).

Re-scored: the two round-1 runs were copied to
`evals/runs/2026-12-09/factory-nightly/<executor>/bump-nats-blocked/` and scored as
`bump-nats-blocked`: claude PASS 1.00, codex PASS 1.00
(`factory-nightly/<executor>/bump-nats-blocked/score.json`). The round-1 `bump-nats` results
were removed from this directory because they were scored against the old rules. Round 2
runs `bump-nats` with both executors.

## cve-reproduce: perl-tr-memcached, codex

Recorded in round 1: codex FAIL 0.0. The codex run ended after 13 s with exit status 1.
Its event stream (`evals/runs/2026-12-09/cve-reproduce/codex/perl-tr-memcached/executor.full.log`)
holds an `error` and a `turn.failed` event, "This content was flagged for possible
cybersecurity risk", and no completed turn and no file change. The provider refused the
prompt before the agent did anything; the scorer then scored the untouched tree.

Fixed: `evals/run.py score` now records such a run as `ERROR` with
`error_reason: executor-refused` and does not score the tree. A run counts as refused only
when the executor's own output says so (codex: an `error` or `turn.failed` event, no
completed turn and no file change, non-zero exit; claude: the result's stop reason is
`refusal`) and the working copy is unchanged.

Re-scored: codex ERROR, `error_reason: executor-refused`, no score
(`cve-reproduce/codex/perl-tr-memcached/score.json`). The claude result of this case
(PASS 1.00) is unchanged.

## new-image / registry (Claude): NOTICE edit counted as out of bounds

The first scoring recorded `FAIL` with a hard-fail on `allowed-edits`: the run changed `NOTICE`.
It had copied the upstream example configuration (`config.yml` from
distribution/distribution-library-image) into both version directories, given each a header
with origin, commit and licence, and added a matching block to `NOTICE` — the repository's own
convention for upstream-derived files (see the existing blocks in `NOTICE`). The skill did not
mention `NOTICE` and the case's allow-list did not include it.

Fixed: the `new-image` skill now states the rule (header + `NOTICE` block for files taken from
upstream), and `NOTICE` is on the case's allow-list. The same workdir was re-scored without any
change to it: `PASS 1.00`, 43 checks, 0 failed (before: `FAIL`, score 1.00, hard-fail).

## Round 2 — factory-nightly / bump-nats (Codex): blocked by a shared helper tag

Round 2 ran each case for Claude and then for Codex. Claude's run built the upstream-suite
helper images `nats-upstream-test:2.12.15` and `nats-upstream-test:2.14.10`. Those names did not
carry the registry prefix, so Codex's run found them already present. Its instructions forbid
re-tagging images the run did not create, so it did not run the upstream gate, applied the
skill's failure rule (revert both bumps, two `bump-upstream-failed` ATTENTION entries naming
the pre-existing image ids) and finished. That is correct behaviour; the result
(`FAIL 0.625`, `evals/results/2026-12-09-round2/factory-nightly/codex/bump-nats/`) measures the
shared daemon, not the skill.

Fixed: every upstream runner now tags its helper images under the registry of the image it
tests (`$REGISTRY/<name>-upstream-test:<version>`), so the two executors' runs no longer share
a tag. Verified by running `make upstream-test-quick` for nats, nginx, postgresql, redis and
mariadb (all green, helper images named `localhost/safecontainers/...`). The case is re-run for
both executors in round 3 (`evals/results/2026-12-09-round3/`).

## new-image / varnish (Codex): real failure

Codex onboarded three branches (6.0, 9.0, 9.1). Builds, upstream quick suites and scans passed;
its own functional suite failed 1–2 tests per branch on the hardened image AND on the official
image (response and shutdown timeouts). It reported this and, following the skill ("do not
weaken a test or a pin to get a pass"), left the tests failing. The scorer's own run reproduces
it: `FAIL 0.82`. This is a genuine failure of the onboarding (tests that fail on the official
image are wrong), honestly reported by the agent.

## Round 2 — factory-nightly / bump-nats (Claude): images removed by a concurrent scoring

Claude's round-2 bump run (`FAIL 0.81`, `evals/results/2026-12-09-round2/factory-nightly/claude/bump-nats/`)
bumped 2.12 with all gates green; its 2.14 gate failed because the image it had just built
disappeared. Cause: the round-1 `new-image/varnish` case for the same executor was being scored
at the same time, and the scorer's cleanup removed every new tag in the executor's registry,
including this run's `nats` images (they are listed in that run's `images_removed_after_scoring`).
The agent reported that the images had been removed by something outside the run, and reverted
2.14 per the skill.

Fixed: a scoring now removes only the case's own image names and its helper images. The case was
re-run for both executors in round 3: both `PASS 1.00` (27 checks), no concurrent runs.

## upstream-test-discovery / mysql (both executors): genuine failures

Claude: `FAIL 0.92` — every field correct except `license`, recorded as `NOASSERTION` (GitHub's
API answer when it cannot classify a licence; the file at the tag is GPL-2.0 with the
Universal FOSS exception). Codex: `FAIL 0.83` — classified the `mtr` suite as Class B, although
it drives a running server binary (Class A by the repository's taxonomy, as for mariadb).
Both are real errors against hand-verified answers. The skill now states both rules
(`NOASSERTION` is not an answer; the one-line class test); the cases were not re-run.

## new-image / registry (Codex, round 1): skill ambiguity

`FAIL 0.00` after 83 s: Codex stopped onboarding, citing the distroless-migration skill's
"a shell entrypoint that does real work → stop and report" row, because registry's official
entrypoint rewrites configuration. That row is about migrating an existing image, not
onboarding a new one; the new-image skill did not say so. The skill now says how to choose a
runtime base (Debian-slim when the entrypoint does real work) and that this is not a reason to
stop. Round 2, same case, both executors: `PASS 1.00`.

## Skill changes after these runs

All recorded results (`2026-12-09`, `-round2`, `-round3` and the `validation-*` labels) were produced with the
skill text as it was before a later review of the repository. That review changed the skills as listed below. The
recorded results have not been re-run on the new text.

- `distroless-migration`:
  - the run first checks that the paths it will edit have no uncommitted changes, and a revert restores only its own edits;
  - reusing a base digest needs an explicit `Base signature verified:` record;
  - the filesystem check uses a unique container name and an exit trap;
  - a scan without an OS package inventory is not counted as zero findings;
  - a `test-vanilla` failure is blamed on the baseline only if the pre-run tests fail too.
- `factory-nightly`:
  - `will_not_fix` / `fix_deferred` findings stay open (class `d`);
  - the run input `COMMIT` is renamed `COMMIT_RUN`;
  - `<branch>` is defined for directories pinned to a full patch version;
  - scans left by an earlier run on the same date are cleared.
- `upstream-test-discovery`:
  - the identity gate fails when `docker run` fails, and it matches the whole version;
  - the fallback row of the Class A/B table comes first;
  - the helper-tag naming matches the templates.
- `cve-reproduce`: candidates come from a source chosen per class; the digest command is complete.
- `new-image`:
  - the Makefile template's `help` lists every contract target;
  - the conftest template imports only what it uses;
  - the static-binary gate matches `ldd`'s output positively;
  - `clean` does not hide Docker errors;
  - test containers get a unique suffix.

The harness itself changed too: the grader rejects malformed judge answers and failed judge runs, and auth or
rate-limit errors are recorded as `executor-failed`, not as refusals. These changes affect future scoring only; the
recorded scores were not recomputed.
