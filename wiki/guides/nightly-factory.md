# The nightly factory

A catalog of from-source images goes stale every day: upstream releases patches, and the
vulnerability database learns about new findings in what is already built. The
`factory-nightly` skill is the maintenance loop for that. It is a written procedure,
`.claude/skills/factory-nightly/SKILL.md`, executed by a coding agent. Every decision in
it comes from a table; a situation that matches no table row is written to a log for a
person and skipped. Nothing runs it on a schedule: the name says how often it is meant to
be run, and an agent runs it when asked. No run of it is recorded in this repository.

This page describes what one run does. The skill is the authority for the exact
commands.

## What a run does

| Step | Action | Builds or edits? |
|---|---|---|
| 0 | Preflight: Docker and Trivy present, free disk space (`MIN_FREE_GB`), count of open ATTENTION entries | no |
| 1 | **Version watch**: for every version directory, look up the newest upstream patch release of its branch | no |
| 2 | **CVE sweep**: scan every hardened image that exists locally for HIGH and CRITICAL findings, update the latency log | no |
| 3 | **Work queue**: turn the results of steps 1 and 2 into an ordered, capped list | no |
| 4 | **Version bump** for each queued patch release | yes |
| 5 | **CVE remediation** for each queued finding | yes |
| 6 | Publish state: regenerate `catalog.yaml`, regenerate the table in `images/README.md`, list the files the run changed, commit them when `COMMIT_RUN=yes` | yes |
| 7 | Report | no |

### Version watch

The lookup is per branch: `images/nats/2.14/` is compared with the newest `2.14.x` tag
only. A git source is looked up with `git ls-remote`, a docker-library tarball in that
project's `versions.json`, and anything else with the command on the `Version lookup`
line of the directory's `BUILD.md`. The result is `releases-delta.md` with one row per
version directory and one of these actions: `up-to-date`, `patch-bump`, `pinned` for a
directory named by a full version such as `images/memcached/1.6.43/`, or `unknown` when
no lookup applies or the lookup failed. A newer patch for a pinned directory and a new upstream branch are
never bumps; they are reported as `new-patch-for-pinned-dir` and `new-branch-available`
([versioning.md](../how-it-works/versioning.md)).

### CVE sweep and the latency log

Each finding gets a key, `<image>|<version>|<CVE>|<package>`. The log
`factory/cve-latency.jsonl` records when a key was first seen and when it stopped
appearing. It is append-only; the last line for a key wins. A finding is closed only
when its image and version were scanned in the run and the finding is gone. The purpose
of the log is to measure how long findings stay open, by class. The file is created by
the first normal run; it does not exist in the repository yet.

### Work queue

| Priority | Condition | Work | Cap per run |
|---|---|---|---|
| 1 | CRITICAL finding, open and unclassified for more than 48 hours | classify and remediate | none |
| 2 | `patch-bump` available | version bump | `MAX_BUMPS` (default 8) |
| 3 | HIGH finding, open and unclassified for more than 48 hours | classify and remediate | 10 findings |
| 4 | version directory not refreshed for more than 30 days | base refresh | 4 directories |

Items beyond a cap are listed as overflow and wait for the next run.

### The bump procedure

For one version directory: resolve the pin of the new tag (commit or checksum), edit
`VERSION` in the Makefile, the version and pin arguments in the Dockerfile, the source
lines of `BUILD.md`, and the per-version pin table of `upstream-tests/run.sh` where the
runner has one. Then run the gates in order: build, functional suite, functional suite
on vanilla, quick upstream suite, scan. If the build, a functional run or the upstream
suite fails, the edits are reverted and the failure is logged. A failed scan is logged
and the bump stands. A successful bump appends one line to `factory/decision-log.md`.

A directory with uncommitted changes from before the run is skipped
(`dirty-before-run`): a revert would destroy someone else's work.

The run never edits a test to make a gate pass. A build failure may be fixed only when
its output matches exactly one known symptom in `.claude/skills/new-image/LEARNINGS.md`,
and then only with that entry's fix.

### Remediation classes

| Class | The finding is | Action |
|---|---|---|
| a, version bump | in the application or its bundled dependencies, and a patch release exists | bump (procedure above) |
| b, base refresh | in an OS package, and a fixed package version exists | rebuild on the refreshed base; for a distroless image, move the pinned digest forward |
| c, backport | in the application, with an upstream fix commit but no release | not attempted; logged as `backport-candidate` for a person |
| d, accepted | in an OS package the distribution marks `will_not_fix` or `fix_deferred` | recorded with a justification in the image's `TESTING.md`; it stays open in the latency log (it is not remediated) and is not queued again |

Anything else is logged as `unclassified-cve`.

### The ATTENTION log

`factory/ATTENTION.md` is the queue of things the run could not decide: a failed
lookup, a failed bump, a new branch, a backport candidate, a missing tool. Each entry
has a timestamp, a severity (`run-blocking`, `needs-human`, `info`), the image, a type
and up to five lines of evidence. Entries are never deleted; a person who resolves one
strikes it through and adds a resolution line. With more than 25 open entries, a run
only watches, scans and queues, and its report names the mode `backlog-gated`:
rebuilding on top of an unresolved backlog makes it worse.

Both `factory/ATTENTION.md` and `factory/decision-log.md` hold only their format
description: no factory run has been recorded in the repository.

## Running it

The run needs Docker with BuildKit, `make`, `git`, Trivy and Python 3. The CVE sweep
only covers images that exist locally, so build the images in scope first.

Inputs:

| Input | Default | Meaning |
|---|---|---|
| `IMAGES` | all images | space-separated names: the scope of the run |
| `MAX_BUMPS` | 8 | most version bumps in one run |
| `DRY_RUN` | unset | `1`: steps 0 to 3 and the report only |
| `COMMIT_RUN` | unset | `yes`: commit the files of the run; it never pushes. It is not called `COMMIT` because that is the Makefile variable of the source pin |
| `MIN_FREE_GB` | 20 | abort when Docker's data directory has less free space |

A dry run scoped to two images, with Claude Code from the repository root:

```bash
make build IMG=nats
make build IMG=coredns
claude -p 'Run the skill .claude/skills/factory-nightly/SKILL.md with these inputs: IMAGES="nats coredns" DRY_RUN=1'
```

A dry run does not build, pull, tag or remove any image and makes no change that git
tracks. It writes only to `factory/runs/<UTC-date>/`, which git ignores:

```
releases-delta.md   cve-sweep.md   work-queue.md   report.md
cve-latency.preview.jsonl   attention.preview.md   trivy/*.json
git-status-before.txt
```

A normal run writes the same reports and its gate logs to that directory, and appends
to `factory/cve-latency.jsonl`, `factory/ATTENTION.md` and `factory/decision-log.md`. A
second run on the same date overwrites the files of the first in the run directory.

Read `releases-delta.md` and `work-queue.md` to see what a normal run would do. Remove
`DRY_RUN=1` to let it do the work. Review the diff and the report before committing;
without `COMMIT_RUN=yes` the run leaves its changes uncommitted.

## Limits

- The loop is a procedure for an agent, not a scheduled service. Nothing in this
  repository runs it on a timer.
- It does not onboard images, open new branches or write backports.
- Moving a distroless digest forward requires `cosign` to verify the new digest.
  Without it the run logs `base-signature-failed` and leaves the digest alone.
- How well an agent follows the procedure is measured separately; see
  [skills-and-evals.md](../skills-and-evals.md).
