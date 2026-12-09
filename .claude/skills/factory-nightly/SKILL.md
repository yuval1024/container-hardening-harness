---
name: factory-nightly
description: "SafeContainers factory loop: watch upstream releases, scan the built images for HIGH/CRITICAL CVEs, build a work queue, then bump patch versions and remediate findings through the per-image Makefiles, with every decision taken from a table. Takes an optional image list (IMAGES), a bump cap (MAX_BUMPS) and a dry-run mode that only watches, scans and queues. Triggers on: factory run, nightly rebuild, nightly loop, cve sweep, version watch, check for new upstream releases, dry-run the factory."
---

# SafeContainers factory — nightly run

Written to be executed literally: every step is one action, one verification and one failure
rule, and every decision comes from a table in this document. **Do not improvise.** Anything
that matches no row is appended to `factory/ATTENTION.md` (format at the end), skipped, and the
run continues. A partial run with accurate ATTENTION entries is a success. A run with an
improvised fix is a failure even when every gate is green.

All paths are relative to the repository root. Run every command from there.

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `IMAGES` | every directory under `images/` | space-separated image names to process, e.g. `IMAGES="nats coredns"` |
| `MAX_BUMPS` | `8` | most version bumps (Step 4) in one run |
| `DRY_RUN` | unset | `DRY_RUN=1`: Steps 0 to 3 and the report only (see "Dry-run mode") |
| `COMMIT_RUN` | unset | `COMMIT_RUN=yes`: commit this run's files in Step 6. Never pushes. (Not `COMMIT`: that name is a Makefile variable, the source pin, and an exported `COMMIT=yes` would break the source-pin check of every build.) |
| `MIN_FREE_GB` | `20` | abort when Docker's data directory has less free space |

Resolve the scope once and use it in every step:

```bash
for n in ${IMAGES:-$(ls -d images/*/ | xargs -n1 basename)}; do
  for mk in images/"$n"/*/Makefile; do dirname "$mk"; done
done
```

Each printed line is one **version directory** (`images/<name>/<branch>`). Read a version
directory's variables from its Makefile, never from a hard-coded pattern:

```bash
make -C <dir> -s --no-print-directory --eval 'print-%: ; @echo $($*)' print-TAG
make -C <dir> -s --no-print-directory --eval 'print-%: ; @echo $($*)' print-VERSION
```

`print-TAG` is the hardened tag (for example `localhost/safecontainers/nats:2.14.3-hardened`),
`print-VANILLA_TAG` the baseline tag.

## Prerequisites

| Tool | Needed for | If missing |
|---|---|---|
| `docker` with BuildKit (`docker buildx`), `make`, `git` | everything | abort in Step 0 |
| `trivy` | Step 2 and the scans after a rebuild | abort in Step 0 |
| `python3` | the latency log; `pytest` and the Docker SDK (`pip install pytest docker`) for `make test` | abort in Step 0 (a dry run does not need `pytest` or the Docker SDK) |
| `cosign` (optional) | verifying a new distroless base digest | a digest bump is not possible: ATTENTION `base-signature-failed`, per `.claude/skills/distroless-migration/SKILL.md` |
| `tools/catalog.py` (optional) | regenerating `catalog.yaml` | skip that action; say "catalog not regenerated" in the report |

The scan covers images that exist locally. On a fresh clone build the images in scope first
(`make -C <dir> build`); an image that is not built is reported as `image-missing-locally`.

## Hard rules

- Touch only containers, images and volumes that this run's `make` targets create. Never
  prune. Never bind a fixed host port.
- Edit files only as Steps 4 and 5 allow. Never edit a test to make a gate pass.
- Check the exit status of every command. Non-zero means: apply the step's failure rule.
  Never pipe a gate (`make ... | tail` hides the status); redirect to a file in the run
  directory and read the file.
- Timestamps are UTC: `date -u +%Y-%m-%dT%H:%M:%SZ`. `<UTC date>` and `<UTC-date>` mean the
  date alone: `date -u +%Y-%m-%d`.
- `catalog.yaml` is generated. Never edit it by hand.

## Files a run may write

| Path | Normal run | Dry run |
|---|---|---|
| `factory/runs/<UTC-date>/` (`releases-delta.md`, `cve-sweep.md`, `work-queue.md`, `report.md`, `trivy/*.json`, gate logs) | yes | yes |
| `factory/runs/<UTC-date>/cve-latency.preview.jsonl`, `attention.preview.md` | no | yes |
| `factory/cve-latency.jsonl` | yes | **no** |
| `factory/ATTENTION.md`, `factory/decision-log.md` | yes (append only) | **no** |
| `images/<name>/<branch>/{Makefile,BUILD.md,image/Dockerfile}`, `images/<name>/upstream-tests/run.sh`, `images/<name>/TESTING.md` | only as Steps 4 and 5 allow | **no** |
| `catalog.yaml`, `images/README.md` | Step 6 only | **no** |

`<UTC-date>` is `date -u +%Y-%m-%d`. A second run on the same date overwrites the first
run's files in that directory.

## Dry-run mode

With `DRY_RUN=1` do Steps 0, 1, 2, 3 and 7, in that order, and nothing else. A dry run:

- writes only inside `factory/runs/<UTC-date>/`;
- sets `LAT=factory/runs/<UTC-date>/cve-latency.preview.jsonl` (first copied from
  `factory/cve-latency.jsonl` if that exists) and writes ATTENTION entries to
  `factory/runs/<UTC-date>/attention.preview.md` instead of `factory/ATTENTION.md`;
- does not build, pull, tag or remove any image, and makes no git change.

In a normal run `LAT=factory/cve-latency.jsonl`.

## Step 0: Preflight

1. Create the run directory, `mkdir -p factory/runs/<UTC-date>/trivy`; `<rundir>` below means
   `factory/runs/<UTC-date>`. Remove the scans of an earlier run on the same date,
   `rm -f <rundir>/trivy/*.json`, so that Step 2 reads only this run's scans. Then `git status --porcelain > <rundir>/git-status-before.txt`.
   Files listed there were changed before the run.
   Failure rule: none; the list is used by Steps 4 and 6.
2. `docker info --format '{{.ServerVersion}}'` and `trivy --version`.
   Failure rule: abort the run; ATTENTION `tool-unavailable` (severity `run-blocking`).
3. Free space:
   `df -BG --output=avail "$(docker info --format '{{.DockerRootDir}}')" | tail -1 | tr -dc 0-9`.
   Failure rule: less than `MIN_FREE_GB`: abort; ATTENTION `low-disk` (severity `run-blocking`).
4. Count open ATTENTION items: `grep -cE '^## [^~]' factory/ATTENTION.md` (prints 0 and exits
   1 when there are none; that is not an error).
   Failure rule: more than 25 open items: run as if `DRY_RUN=1` but keep writing to the real
   files (watch, scan and queue only; no Steps 4 to 6), and say so first in the report.

## Step 1: Version watch (no builds, no edits)

For each version directory in scope:

1. Read the current version (`print-VERSION`) and the source: the `- Source` line of
   `BUILD.md`, or the `git clone` / tarball URL in `image/Dockerfile` when there is no BUILD.md.
2. If the directory name equals the version (a full patch version such as `1.6.43/`), the
   directory is a fixed pin: action `pinned`. Still do the lookup, with `<branch>` set to the
   major.minor of the version (`1.6` for `1.6.43`); a newer patch becomes ATTENTION
   `new-patch-for-pinned-dir`, not a bump.
3. Look up the newest upstream patch release of the directory's branch with exactly one row:

| Source | Lookup | Newest is |
|---|---|---|
| git tag whose name is `<prefix><version>` (read `<prefix>` from the Dockerfile's `--branch` argument: `v` for nats, empty for valkey) | `git ls-remote --tags --refs <repo> '<prefix><branch>.*' \| awk '{print $2}' \| sed 's#refs/tags/##' \| grep -Ex '<prefix><branch with dots escaped>\.[0-9]+' \| sort -V \| tail -1` | the printed tag; pre-releases do not match the pattern |
| tarball, and `https://raw.githubusercontent.com/docker-library/<name>/master/versions.json` exists | `curl -fsSL <that URL> \| python3 -c 'import json,sys; [print(k, v.get("version")) for k, v in json.load(sys.stdin).items()]'` | the version that starts with `<branch>.` |
| anything else | the command on the `- Version lookup:` line of `BUILD.md` | as that command prints |

4. Compare within the branch only. A 1.26 directory tracks 1.26.x. A new branch upstream is
   never a bump: ATTENTION `new-branch-available`.
5. Write `<rundir>/releases-delta.md` with one row per version directory:
   `| image | branch | current | newest | action |`, action one of `up-to-date`, `patch-bump`,
   `pinned`, `unknown`.

Verification: the number of rows equals the number of version directories in scope.

Failure rule: no row of the table applies: ATTENTION `needs-lookup-command`, action
`unknown`. A lookup that errors twice: ATTENTION `lookup-failed`, action `unknown`. Continue.

## Step 2: CVE sweep (no builds, no edits)

For each version directory in scope:

1. `docker image inspect <TAG> > /dev/null`.
   Failure rule: ATTENTION `image-missing-locally`; skip this directory. Do not build here.
2. `trivy image -q --severity HIGH,CRITICAL --format json <TAG> > "<rundir>/trivy/<name>@<version>.json"`.
   Failure rule: look the error up in topic 10 of `.claude/skills/new-image/LEARNINGS.md`;
   apply a matching fix once. Still failing: ATTENTION `scan-failed`, delete the partial file,
   skip.

Then update the latency log once. It is JSON Lines, append-only; the last line for a key
wins. A key is `<image>|<version>|<CVE>|<package>`.

```bash
python3 - "$LAT" "<rundir>/trivy" <<'EOF'
import datetime
import json
import pathlib
import sys

lat, scans = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
state = {}
if lat.exists():
    for line in lat.read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            state[rec["key"]] = rec  # the last line for a key wins
seen, scanned = {}, []
for f in sorted(scans.glob("*.json")):
    image, version = f.stem.split("@", 1)  # file name: <image>@<version>.json
    scanned.append(f"{image}|{version}|")
    for res in json.loads(f.read_text()).get("Results") or []:
        for v in res.get("Vulnerabilities") or []:
            key = f"{image}|{version}|{v['VulnerabilityID']}|{v['PkgName']}"
            seen[key] = {"severity": v["Severity"], "pkg_class": res.get("Class", ""),
                         "status": v.get("Status", ""), "fixed_version": v.get("FixedVersion", "")}
out = []
for key, info in seen.items():
    old = state.get(key)
    if old is None or old.get("remediated_at"):
        out.append({"key": key, "first_seen": now, "remediated_at": None, "class": None, **info})
for key, old in state.items():
    if not old.get("remediated_at") and key not in seen and key.startswith(tuple(scanned)):
        out.append({**old, "remediated_at": now})
with lat.open("a") as fh:
    for rec in out:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
new = sum(1 for r in out if r["remediated_at"] is None)
print(f"findings={len(seen)} new={new} closed={len(out) - new} scanned={len(scanned)}")
EOF
```

A finding is closed only when its image and version were scanned in this run and the finding
is gone; images outside the scope keep their open findings.

Write `<rundir>/cve-sweep.md`: per image and version the HIGH and CRITICAL counts, the number
of new findings, and the number of open findings older than 48 hours with `class` null.

Verification:
`python3 -c 'import json,sys; print(sum(1 for l in open(sys.argv[1]) if json.loads(l)))' "$LAT"`
exits 0.

Failure rule: the log does not parse: stop the run; ATTENTION `latency-log-corrupt` (severity
`run-blocking`). Do not repair the log by hand.

## Step 3: Build the work queue

List the candidates (open, unclassified, older than 48 hours; CRITICAL first):

```bash
python3 - "$LAT" <<'EOF'
import datetime
import json
import sys

now = datetime.datetime.now(datetime.timezone.utc)
state = {}
for line in open(sys.argv[1]):
    if line.strip():
        rec = json.loads(line)
        state[rec["key"]] = rec
for rec in sorted(state.values(), key=lambda r: (r["severity"] != "CRITICAL", r["first_seen"])):
    seen = datetime.datetime.strptime(rec["first_seen"], "%Y-%m-%dT%H:%M:%SZ")
    age_h = (now - seen.replace(tzinfo=datetime.timezone.utc)).total_seconds() / 3600
    if rec["remediated_at"] is None and rec["class"] is None and age_h > 48:
        print(f"{rec['severity']}\t{int(age_h)}h\t{rec['key']}\t{rec['pkg_class']}\t"
              f"{rec['status']}\t{rec['fixed_version']}")
EOF
```

Keep only candidates whose image is in scope. Build the queue in this priority order:

| # | Condition | Work item | Cap per run |
|---|---|---|---|
| 1 | candidate with severity CRITICAL | classify and remediate (Step 5) | none |
| 2 | action `patch-bump` in `releases-delta.md` | version bump (Step 4) | `MAX_BUMPS` |
| 3 | candidate with severity HIGH | classify and remediate (Step 5) | 10 findings |
| 4 | version directory not refreshed for more than 30 days (date command below), oldest first | base refresh (Step 5, "Base refresh") | 4 directories |

The last-refresh date of a version directory is the newest of its last commit date and the
dates on `factory-nightly` lines in its `BUILD.md`:

```bash
{ git log -1 --format=%cs -- <dir>; grep -oE 'factory-nightly [0-9]{4}-[0-9]{2}-[0-9]{2}' <dir>/BUILD.md | awk '{print $2}'; } | sort | tail -1
```

Write `<rundir>/work-queue.md`: `| # | rule | image | branch | item | status |` with status
`queued` or `overflow` (beyond a cap).

Verification: every `patch-bump` row of `releases-delta.md` and every printed candidate in
scope appears exactly once in `work-queue.md`.

Failure rule: none. An empty queue is valid: go to Step 6.

**A dry run goes to Step 7 now.**

## Step 4: Version bump (per version directory)

Before the first edit: if any file you would edit is listed in `git-status-before.txt`:
ATTENTION `dirty-before-run`, skip this item. A revert would destroy someone's changes.

1. Get the pin of the new version.
   - git: `git ls-remote <repo> 'refs/tags/<tag>' 'refs/tags/<tag>^{}'`. Use the hash of the
     `^{}` line when it is printed (annotated tag), else the hash of the plain line
     (lightweight tag).
   - tarball: download once to a temporary directory, take the checksum the Dockerfile uses
     (`sha256sum` or `sha512sum`), delete the download.
   Failure rule: nothing printed, or the download fails: ATTENTION `lookup-failed`, skip.
2. Edit only these:
   - `Makefile`: the `VERSION ?=` line, and the `COMMIT ?=` line where the Makefile has one;
   - `image/Dockerfile`: `ARG VERSION=` and the pin `ARG` (`COMMIT=`, `SHA256=` or
     `SOURCE_SHA512=`);
   - `BUILD.md`: the Source and pin lines, plus one line
     `- Bumped <old> -> <new> by factory-nightly <UTC date>`;
   - `images/<name>/upstream-tests/run.sh`: only when it holds a per-version pin table
     (`grep -n '<old version>' images/<name>/upstream-tests/run.sh`), add the new version's pin.
3. `make -C <dir> build > <rundir>/<name>-<branch>-build.log 2>&1`.
   Failure rule: match the log against the Symptom lines of
   `.claude/skills/new-image/LEARNINGS.md`. Exactly one match: apply that entry's Fix and
   nothing else, rebuild once. No match, or still failing: revert your edits
   (`git checkout -- <the files you edited>`), ATTENTION `bump-build-failed` with the last
   30 log lines.
4. `make -C <dir> test > <rundir>/<name>-<branch>-test.log 2>&1`.
   Failure rule: revert, ATTENTION `bump-test-failed` with the last 30 log lines.
5. Vanilla parity. Take the official reference from the `FROM` line of
   `image/Dockerfile.vanilla` with the new version substituted, then
   `docker buildx imagetools inspect <ref> > /dev/null`.
   - exit 0: `make -C <dir> test-vanilla`. Failure rule: revert, ATTENTION `bump-test-failed`.
   - non-zero (not published yet): if the Makefile has `VANILLA_VERSION`, leave it and run
     `make -C <dir> test-vanilla`; otherwise skip the vanilla run and add ATTENTION
     `official-tag-missing` (severity `info`). The bump continues.
6. `make -C <dir> upstream-test-quick > <rundir>/<name>-<branch>-upstream.log 2>&1`.
   Failure rule: revert, ATTENTION `bump-upstream-failed` with the last 30 log lines.
7. `make -C <dir> scan > <rundir>/<name>-<branch>-scan.log 2>&1` and record the HIGH/CRITICAL
   total. Failure rule: ATTENTION `scan-failed`; the bump stands.

Verification of the item: gates 3, 4 and 6 exited 0 and `BUILD.md` names the new version.
Append one line to `factory/decision-log.md`:
`<UTC date> | <image> <old> -> <new> | gates: build/test/upstream green | trivy H/C: <n>`.
The arrow is ASCII `->`. `build`, `test` and `upstream` are gates 3, 4 and 6; `<n>` is the
total recorded in gate 7, or `n/a` when that scan failed. Only version bumps are logged here;
a base refresh is recorded in `BUILD.md`.

## Step 5: CVE remediation (per candidate finding)

Classify with the first matching row and append the class to the latency log (copy the
record's last line, set `"class"`, append):

| Class | Matches when | Action |
|---|---|---|
| `a` version bump | the finding's package is the application or its bundled dependencies (`pkg_class` is `lang-pkgs`) and `releases-delta.md` shows `patch-bump` for that branch | run Step 4 for that branch |
| `b` base refresh | `pkg_class` is `os-pkgs` and `fixed_version` is not empty | see "Base refresh" below |
| `c` backport | application finding, no released fix, and the finding references an upstream fix commit | ATTENTION `backport-candidate` with the CVE and the commit URL. Do not attempt the backport; it needs a human decision. |
| `d` accepted, not remediated | `pkg_class` is `os-pkgs` and `status` is `will_not_fix` or `fix_deferred` | add the CVE with a one-line justification to the "Known base findings" block of `images/<name>/TESTING.md` (create the block if absent). Leave `remediated_at` null: the finding is still in the image. Class `d` keeps it out of the queue; it closes only when a later scan no longer finds it. Background: `wiki/how-it-works/cve-comparison.md`. |

No row matches: ATTENTION `unclassified-cve`; leave `class` null.

**Base refresh** (class `b`, and queue rule 4). Read the final `FROM` reference:
`grep -E '^FROM ' <dir>/image/Dockerfile | tail -1 | awk '{print $2}'`.

- It contains `@sha256:` (digest-pinned distroless base): do the "Base digest bump"
  procedure of `.claude/skills/distroless-migration/SKILL.md`. Its failure rules apply.
- Otherwise (a tag such as `debian:bookworm-slim`): `docker pull <ref>`, then
  `make -C <dir> build`, then gates 4, 6 and 7 of Step 4 with the same failure rules
  (ATTENTION type `base-refresh-failed`; there are no edits to revert). Add to `BUILD.md`:
  `- Rebuilt on refreshed base by factory-nightly <UTC date>`.

Verification: scan again and rerun the Step 2 log update. For a class `b` item the finding's
key is closed. For a queue rule 4 item (periodic refresh, no finding) the gates exited 0.

Failure rule: the finding is still present: ATTENTION `base-refresh-ineffective`; the class
stays `b` so that the finding is not queued again.

## Step 6: Publish state

1. If any version changed and `tools/catalog.py` exists: `python3 tools/catalog.py --write`.
   Verification: `python3 tools/catalog.py --check` exits 0.
   Failure rule: ATTENTION `catalog-stale`; do not edit `catalog.yaml` by hand.
2. If any version changed: replace the table in `images/README.md` with the output of
   `python3 tools/catalog.py --markdown` (the table is generated; never edit a row by hand).
3. `git status --porcelain > <rundir>/git-status-after.txt`. The lines that are in the
   "after" file and not in the "before" file are this run's files.
   Verification: each of them is allowed by "Files a run may write".
   Failure rule: an unexpected file: ATTENTION `unexpected-change` naming it; do not revert it.
4. Only with `COMMIT_RUN=yes`: `git add` exactly this run's files (explicit paths, never
   `git add -A`) and commit with the message
   `factory: nightly <UTC date> - <n> bumps, <m> remediations, <k> attention`. Never push.
   Without `COMMIT_RUN=yes`, list the files in the report and leave them uncommitted.

## Step 7: Report

Write `<rundir>/report.md` and give the same text as the final message. Sections, in order:

1. Mode (`normal`, `dry-run` or `backlog-gated`), scope (`IMAGES`, `MAX_BUMPS`), run directory.
2. Releases delta: counts per action.
3. CVE sweep: totals; open findings older than 48 hours by severity.
4. Work queue: processed and overflow.
5. Per item: gate results with the log file of each gate.
6. New ATTENTION entries.
7. Files changed (from Step 6.3), or "none" for a dry run.
8. What was not done and why (missing optional tools, skipped images).

## ATTENTION entry format

Append to `factory/ATTENTION.md` (dry run: `<rundir>/attention.preview.md`):

```
## <UTC timestamp> <severity: run-blocking|needs-human|info>
image: <name>:<version> | type: <type>
evidence: <at most 5 lines: the exact error tail, CVE id or URL>
```

`<severity>` and `<type>` are two different fields. The severity is `run-blocking` for the
three types whose failure rule stops the run (`tool-unavailable`, `low-disk`,
`latency-log-corrupt`), `info` where a step says so (`official-tag-missing`), and
`needs-human` for every other type.

`<type>` is one of: `tool-unavailable`, `low-disk`, `latency-log-corrupt`, `lookup-failed`,
`needs-lookup-command`, `new-branch-available`, `new-patch-for-pinned-dir`,
`image-missing-locally`, `scan-failed`, `dirty-before-run`, `bump-build-failed`,
`bump-test-failed`, `bump-upstream-failed`, `official-tag-missing`, `base-refresh-failed`,
`base-refresh-ineffective`, `base-signature-failed`, `backport-candidate`, `unclassified-cve`,
`catalog-stale`, `unexpected-change`. The distroless-migration skill adds
`distroless-migration-failed`, `wants-probe-binary` and `shell-entrypoint-decision`.

For a finding, the first evidence line is its key (`<image>|<version>|<CVE>|<package>`).
Before appending, search the file for an open entry with the same image and type (and, for a
finding, the same key: `grep -nF '<key>' factory/ATTENTION.md`); if one exists, do not add a
second one.

Never delete an entry. A person who resolves one strikes its heading through
(`## ~~<timestamp> ...~~`) and adds a resolution line.

## Done means

Dry run (`DRY_RUN=1`), with `D=factory/runs/$(date -u +%Y-%m-%d)`:

- [ ] `$D/releases-delta.md`, `$D/cve-sweep.md`, `$D/work-queue.md` and `$D/report.md` exist.
- [ ] `releases-delta.md` has one row per version directory in scope.
- [ ] `$D/cve-latency.preview.jsonl` exists and every line parses as JSON.
- [ ] `git status --porcelain` prints the same lines as `$D/git-status-before.txt`
      (the run directory is ignored by git; nothing else changed).
- [ ] `$D/` contains no `*-build.log`, `*-test.log` or `*-upstream.log` (no gate ran).

Normal run, in addition:

- [ ] Every line of `factory/cve-latency.jsonl` parses as JSON.
- [ ] For every bumped version directory: `make -C <dir> build`, `make -C <dir> test` and
      `make -C <dir> upstream-test-quick` exited 0 in this run (logs in `$D/`), `BUILD.md`
      has the `Bumped <old> -> <new>` line, and `factory/decision-log.md` has one new line.
- [ ] For every failed or skipped item there is one entry in `factory/ATTENTION.md` whose
      type is in the list above, and the item's edits are reverted
      (`git diff --stat -- images/<name>` shows nothing for it).
- [ ] `python3 tools/catalog.py --check` exits 0 (when the tool exists).
- [ ] No file outside "Files a run may write" changed (`$D/git-status-after.txt`).
