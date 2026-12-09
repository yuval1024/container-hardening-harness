---
name: upstream-test-discovery
description: "Find the official upstream test suite of a SafeContainers image, classify it (Class A: the suite drives the shipped binary; Class B: the suite runs in the Dockerfile's test stage), record the finding in images/<name>/upstream-tests/DISCOVERY.yaml, write the run.sh runner and log the result in TESTING.md. Triggers on: find tests for, upstream tests, add official tests, test discovery, which test suite does X have, validate image tests."
---

# Upstream test discovery

The project's own test suite is the strongest evidence that a from-source build is correct.
This skill finds that suite for one image, decides how it can be run against what the image
ships, and wires it into `make upstream-test` and `make upstream-test-quick`.

Written to be executed literally: each step has one action, one verification and one failure
rule. Background reading: `wiki/how-it-works/testing.md` (Class A and Class B) and topic 9
of `.claude/skills/new-image/LEARNINGS.md`. Gotcha IDs below (PIN-n, UP-n, ENV-n) are
entries in that `LEARNINGS.md`.

## Inputs

| Input | Required | Meaning |
|---|---|---|
| `IMAGE` | yes | directory name under `images/` (for example `nats`) |
| `BRANCH` | no | version directory to wire first; default: the one with the highest `VERSION` |

All paths in this document are relative to the repository root.

## Prerequisites

| Tool | Needed for | If missing |
|---|---|---|
| `git` | tag lookup, shallow clone of the upstream repository | stop: nothing can be verified |
| `docker` with BuildKit, `make` | building the runner, Steps 7 and 8 | finish Steps 1 to 6 (the discovery record), then stop and report that the runner was not run |
| `python3` with PyYAML | validating `DISCOVERY.yaml` | check the eight keys by eye and say so in the report |
| `gh` (optional) | GitHub API lookups | use the `curl https://api.github.com/...` form or a shallow clone; both are given below |
| web search (optional) | finding a suite kept outside the source repository | use the repository-based steps only; record "no web search available" in `evidence` |

No paid service is needed. Fetch at most a handful of pages per image.

## Output contract

1. `images/<IMAGE>/upstream-tests/DISCOVERY.yaml` — the discovery record (schema in Step 6).
   Required for newly onboarded images; the 21 existing images predate it and have none (their
   suites are in "Known official test suites" below). Running this skill for one of them
   writes its record.
2. `images/<IMAGE>/upstream-tests/run.sh` — `run.sh <version> <image-dir> [--quick]`, exit
   status 0 only when the suite passes. Class A also has `Dockerfile.test` and, when modes are
   needed inside the runner, `entrypoint.sh`.
3. One results line in `images/<IMAGE>/TESTING.md` (format in Step 8).

Suite files stay upstream. The runner fetches them at run time at the pinned version; never
commit a copy of an upstream suite into this repository.

## Step 1: Identify the upstream repository and the pinned tag

Action:

```bash
grep -m1 -iE '^- Source' images/<IMAGE>/<BRANCH>/BUILD.md
grep -nE 'git clone|https?://[^ "]+\.(tar|tgz|zip)' images/<IMAGE>/<BRANCH>/image/Dockerfile
make -C images/<IMAGE>/<BRANCH> -s --no-print-directory --eval 'print-%: ; @echo $($*)' print-VERSION
```

Verification: the tag exists upstream. One of the two lines must be printed:

```bash
git ls-remote <repo-url> 'refs/tags/<tag>' 'refs/tags/<tag>^{}'
```

Failure rule: no line printed means the tag lives elsewhere (gotcha PIN-3) or the name is
wrong. Stop and report; do not guess a tag.

## Step 2: Find the suite

Work through the sources in this order and stop at the first that yields a suite the
maintainers run themselves.

**2a. What upstream CI runs, at the tag.** With `gh`:

```bash
gh api 'repos/<owner>/<repo>/contents?ref=<tag>' --jq '.[] | "\(.type)\t\(.name)"'
gh api 'repos/<owner>/<repo>/contents/.github/workflows?ref=<tag>' --jq '.[].name'
```

Without `gh`, or when the repository is not on GitHub, use a shallow clone in a temporary
directory outside the repository and delete it afterwards:

```bash
T="$(mktemp -d)"
if git clone -q --depth 1 --branch <tag> <repo-url> "$T/src"; then
  (
    cd "$T/src" || exit 1
    ls -d test tests t spec reg-tests 2>/dev/null
    grep -nE '^(test|check|reg-tests|test-[a-z0-9-]+)[^=]*:' Makefile Makefile.am GNUmakefile 2>/dev/null
    grep -rnE 'go test|make (test|check)|ctest|prove |runtests|pytest|mvn .*(test|verify)|tclsh' .github/workflows 2>/dev/null
    ls LICENSE* COPYING* 2>/dev/null
  )
else
  echo "CLONE FAILED"
fi
rm -rf "$T"
```

The subshell keeps your working directory at the repository root. `CLONE FAILED` is the
Step 1 failure (the tag does not exist at that URL): stop and report.

Also read `CONTRIBUTING.md`, `HACKING.md` or `docs/` test instructions when the above is
ambiguous. The CI configuration is the most reliable statement of what the maintainers run.

**2b. A separate test repository.** Check whether CI clones another repository (grep the
workflows and `scripts/` for `git clone`), then search the organisation:

```bash
gh api -X GET search/repositories -f q='<project> tests org:<owner>' \
  --jq '.items[:5][] | "\(.full_name)\t\(.pushed_at)"'
```

**2c. The official image's own tests.** They are smoke tests, not the project's suite, but
they show how the official image is validated. Record them in `evidence`; do not treat them
as the suite.

```bash
gh api repos/docker-library/official-images/contents/test/tests --jq '.[].name' | grep -i '<image>'
gh api repos/docker-library/official-images/contents/library/<image> --jq .content | base64 -d | grep '^GitRepo'
```

**2d. Web search**, if the agent has one: `<project> test suite`, `<project> regression tests`.
Accept only repositories owned by the project.

Verification: you can name a directory (or repository) and the exact command upstream CI uses
to run it, each with a URL or path that shows it.

Failure rule: nothing found after 2a to 2d. Write `DISCOVERY.yaml` with `runner: none`,
`class: none`, `suite_location: none`, `quick_subset: none`, `license: NOASSERTION` (the only
record in which that value is allowed) and the searched locations as `evidence`; add the
TESTING.md line `- Upstream suite: none found (<UTC date>)`; skip Steps 3 to 8.

## Step 3: Classify the suite

Decision test: does the suite start, or connect to, the built server or command-line binary
as a separate program? Then it is **Class A**, even when the suite lives in the same
repository as the product (mariadb's `mtr` starts `mariadbd`; the redis TCL suite starts
`redis-server`). It is **Class B** only when the tests are compiled against the product's
source and run in the build tree (`go test`, Maven surefire).

The table states the same test as questions. Answer them in order; the first "yes" decides.
Question 1 is the exception to question 2, so it comes first.

| # | Question | Result |
|---|---|---|
| 1 | Could the harness be pointed at an existing binary or a running server (question 2), but it cannot run inside one container (needs the host's Docker daemon, fixed host ports, or many hours of sharded CI)? | **Class B** fallback; give the reason in `notes` |
| 2 | Can the harness be pointed at an existing binary (variable, flag, or the binary replaced in the build tree) or at a running server? | **Class A** |
| 3 | Do the tests compile the product's code into the test program (`go test`, in-JVM unit suites)? | **Class B** |

- **Class A**: run the official suite against the shipped binary from a test container. The
  runner image holds the suite at the identical version plus the binary copied out of the
  hardened image (`COPY --from`), or connects to a running hardened container.
- **Class B**: run the suite in a `test` stage of `image/Dockerfile` that is `FROM builder`:
  same checkout, same toolchain, same build tags as the shipped binary. `run.sh` drives
  `docker build --target test` and then asserts that the shipped binary reports the pinned
  version. A Class B image has no `Dockerfile.test` and no `entrypoint.sh`.

Verification: the class is supported by a quoted line of upstream documentation, harness
source or CI configuration, recorded in `evidence`.

Failure rule: undecidable from the sources. Choose Class B (always possible when the builder
stage can run the suite) and say in `notes` what was unclear.

## Step 4: Record the suite's licence

Action:

```bash
gh api repos/<owner>/<repo>/license --jq .license.spdx_id
# without gh:
curl -fsSL https://api.github.com/repos/<owner>/<repo>/license | python3 -c 'import json,sys; print(json.load(sys.stdin)["license"]["spdx_id"])'
```

Verification: the value is an SPDX identifier or expression (for example `Apache-2.0`,
`BSD-3-Clause`, `GPL-2.0-only WITH Universal-FOSS-exception-1.0`).

Failure rule: the API answers `NOASSERTION` or `Other`, or the repository is not on GitHub.
Neither answer is a licence: it means that the API could not classify the file. Open the
`LICENSE`, `COPYING` or `COPYRIGHT` file of the suite at the pinned tag, read it, and record
the SPDX identifier it corresponds to, including any exception (`<id> WITH <exception>`).
If the text matches no SPDX licence, write `LicenseRef-<project>`. Put the file's URL in
`evidence`. Never write `NOASSERTION` for a suite that exists. The licence does not block
integration, because the suite is fetched at run time and not redistributed.

## Step 5: Choose the quick subset

`make upstream-test-quick` is the per-change gate; `make upstream-test` is the full suite and
may take hours. The quick subset must be:

- deterministic and free of external network access;
- done in about ten minutes or less;
- upstream's own selection where one exists (`go test -short`, a `quick`/`smoke` schedule);
  otherwise whole packages or files rather than a name filter of equal cost;
- run with bounded parallelism and a `timeout` (gotcha UP-3).

Verification: every package, file or test class in the subset exists at each supported tag.

Failure rule: no subset meets the rules. Use the full suite as the quick gate if it meets
them; otherwise record the best subset and state the unmet rule in `notes`.

## Step 6: Write the discovery record

Write `images/<IMAGE>/upstream-tests/DISCOVERY.yaml` with exactly these keys:

```yaml
image: nats                       # directory name under images/
upstream_repo: https://github.com/nats-io/nats-server
suite_location: server/           # path inside upstream_repo, or the URL of a separate repository
runner: go test                   # prove | tclsh | go test | vtest | pytest | ctest | mtr |
                                  # pg_regress | maven-surefire | runtests.pl | <project driver> | none
class: B                          # A | B | none
license: Apache-2.0               # SPDX identifier or expression of the suite (Step 4)
quick_subset: "go test ./server/... -run 'TestConfigReload|TestOptions|TestAuth|TestJetStreamBasic|TestMonitor'"
evidence:                         # one URL or path per field you claim above
  - https://github.com/nats-io/nats-server/tree/v2.14.3/server
  - https://github.com/nats-io/nats-server/blob/v2.14.3/.github/workflows/tests.yaml
  - https://api.github.com/repos/nats-io/nats-server/license
  - images/nats/upstream-tests/run.sh
notes: ""                         # optional: fallback reason, unmet quick-subset rule
```

Verification:

```bash
python3 - images/<IMAGE>/upstream-tests/DISCOVERY.yaml <<'EOF'
import sys

import yaml

d = yaml.safe_load(open(sys.argv[1]))
keys = ["image", "upstream_repo", "suite_location", "runner", "class", "license",
        "quick_subset", "evidence"]
missing = [k for k in keys if not d.get(k)]
assert not missing, f"missing or empty: {missing}"
assert d["class"] in ("A", "B", "none"), d["class"]
assert isinstance(d["evidence"], list), "evidence must be a list"
print("DISCOVERY ok:", d["image"], d["runner"], "class", d["class"])
EOF
```

Failure rule: the check fails. Fix the record; for a field you cannot support with evidence,
repeat the step that produces it (Step 4 for the licence).

## Step 7: Write the runner

Contract for every new `run.sh`:

- arguments: `run.sh <version> <image-dir> [--quick]`; `<image-dir>` is the version
  directory's `image/` directory;
- exit status 0 only when the suite passed; never `|| true` on the suite command and never a
  pipe that hides its status (gotchas UP-6, ENV-3);
- output saved under `images/<IMAGE>/upstream-tests/results/<YYYYMMDD-HHMMSS>/`;
- every cloned test tool pinned to a tag or commit; source tarballs pinned by checksum;
- images it builds are tagged `${REGISTRY:-localhost/safecontainers}/<IMAGE>-upstream-test:<version>`
  (Class B) or `…/<IMAGE>-upstream-tests:<version>` (Class A), as in the templates below;
  containers it names are named `sc-<IMAGE>-upstream-*`; no fixed host ports.

Wire it into every version directory's Makefile:

```makefile
upstream-test:
	cd ../upstream-tests && ./run.sh $(VERSION) $(CURDIR)/image

upstream-test-quick:
	cd ../upstream-tests && ./run.sh $(VERSION) $(CURDIR)/image --quick
```

**Class B runner.** The hardened Dockerfile needs a `test` stage (see `images/nats/2.14/image/Dockerfile`
for a complete one):

```dockerfile
FROM builder AS test
ARG TEST_PKGS=./...
ARG TEST_TIMEOUT=30m
# <GO_ENV> and <GO_TAGS>: the same environment (CGO_ENABLED, GOEXPERIMENT) and -tags value as
# the builder's `go build` of the shipped binary; drop -tags when the build uses none.
RUN set -o pipefail && <GO_ENV> go test -count=1 -tags '<GO_TAGS>' -timeout "${TEST_TIMEOUT}" ${TEST_PKGS} 2>&1 | tee /out/go-test.log
```

`set -o pipefail` works in alpine's shell. On Debian or Ubuntu builders add
`SHELL ["/bin/bash", "-o", "pipefail", "-c"]` to the stage instead (gotcha ENV-1).

```bash
#!/bin/bash
# <IMAGE> upstream tests (Class B: the suite runs in the Dockerfile's `test` stage).
# Usage: ./run.sh <version> <image-dir> [--quick]
set -euo pipefail

NAME="<IMAGE>"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:?usage: run.sh <version> <image-dir> [--quick]}"
IMAGE_DIR="${2:?usage: run.sh <version> <image-dir> [--quick]}"
MODE="${3:-full}"
case "$IMAGE_DIR" in /*) ;; *) IMAGE_DIR="$(cd "$IMAGE_DIR" && pwd)" ;; esac

RESULTS_DIR="$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$RESULTS_DIR"

TEST_PKGS='./...'            # full mode: what upstream CI runs
TEST_TIMEOUT='120m'
if [[ "$MODE" == "--quick" ]]; then
    TEST_PKGS='<QUICK_PKGS>' # the quick_subset recorded in DISCOVERY.yaml
    TEST_TIMEOUT='20m'
fi

set +e
docker build --target test --progress plain --no-cache-filter test \
    --build-arg "VERSION=$VERSION" \
    --build-arg "TEST_PKGS=$TEST_PKGS" \
    --build-arg "TEST_TIMEOUT=$TEST_TIMEOUT" \
    -t "${REGISTRY:-localhost/safecontainers}/$NAME-upstream-test:$VERSION" \
    "$IMAGE_DIR" > "$RESULTS_DIR/suite.log" 2>&1
RC=$?
set -e
tail -n 40 "$RESULTS_DIR/suite.log"

# The shipped binary must identify as the tag the suite ran against. A failed `docker run`
# is a failure, not a mismatch to be matched: its error text names the tag.
if ! GOT="$(docker run --rm "${REGISTRY:-localhost/safecontainers}/$NAME:$VERSION-hardened" --version 2>&1)"; then
    echo "shipped binary did not run: $GOT"; exit 1
fi
echo "shipped: $GOT"
# Match the version as a whole field on the first line (adapt it if the version line differs);
# 2.14.3 must not match 2.14.30 or 12.14.3.
head -n 1 <<< "$GOT" | grep -qE "(^|[^0-9.])v?${VERSION//./\\.}([^0-9.]|$)" \
    || { echo "VERSION MISMATCH"; exit 1; }

echo "suite exit: $RC | results: $RESULTS_DIR"
exit "$RC"
```

**Class A runner.** `Dockerfile.test` takes the hardened image as a build argument, installs
what the project's CI installs, fetches the suite at the identical version and puts the
shipped binary where the harness looks for it (`images/curl/upstream-tests/` and
`images/memcached/upstream-tests/` are complete examples):

```dockerfile
ARG IMAGE
FROM ${IMAGE} AS shipped

FROM debian:bookworm
RUN apt-get update && apt-get install -y --no-install-recommends <SUITE_DEPS> \
    && rm -rf /var/lib/apt/lists/*
ARG VERSION
# fetch the suite at ${VERSION}: pinned tarball + checksum, or a tag clone + commit check
COPY --from=shipped <BINARY_PATH> <PATH_THE_HARNESS_EXPECTS>
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]
```

`entrypoint.sh` runs the full suite by default and the quick subset when its first argument
is `--quick`; it exits with the suite's status.

```bash
#!/bin/bash
# <IMAGE> upstream tests (Class A: the official suite drives the shipped binary).
# Usage: ./run.sh <version> <image-dir> [--quick]
set -euo pipefail

NAME="<IMAGE>"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:?usage: run.sh <version> <image-dir> [--quick]}"
IMAGE_DIR="${2:?usage: run.sh <version> <image-dir> [--quick]}"   # unused unless a build stage is needed
MODE="${3:-full}"
IMAGE="${REGISTRY:-localhost/safecontainers}/$NAME:$VERSION-hardened"

RESULTS_DIR="$SCRIPT_DIR/results/$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$RESULTS_DIR"

# Runner image: suite at the identical version + the binary copied out of $IMAGE.
if ! docker build \
    --build-arg "IMAGE=$IMAGE" \
    --build-arg "VERSION=$VERSION" \
    -t "${REGISTRY:-localhost/safecontainers}/$NAME-upstream-tests:$VERSION" \
    -f "$SCRIPT_DIR/Dockerfile.test" "$SCRIPT_DIR" > "$RESULTS_DIR/build.log" 2>&1; then
    tail -n 40 "$RESULTS_DIR/build.log"
    exit 1
fi

ARGS=()
[[ "$MODE" == "--quick" ]] && ARGS+=(--quick)

set +e
docker run --rm --tmpfs /tmp:exec "${REGISTRY:-localhost/safecontainers}/$NAME-upstream-tests:$VERSION" ${ARGS[@]+"${ARGS[@]}"} \
    > "$RESULTS_DIR/suite.log" 2>&1
RC=$?
set -e
tail -n 40 "$RESULTS_DIR/suite.log"
echo "suite exit: $RC | results: $RESULTS_DIR (image dir: $IMAGE_DIR)"
exit "$RC"
```

Verification: `bash -n images/<IMAGE>/upstream-tests/run.sh` exits 0, and `shellcheck` reports
nothing when it is installed.

Failure rule: a syntax error. Fix it before Step 8.

### Runners that already exist

Always start them through `make`, which passes the right arguments. Their direct signatures
differ:

| Signature | Images |
|---|---|
| `run.sh <version> <image-dir> [--quick]` | alertmanager, blackbox-exporter, caddy, coredns, etcd, gitea, nats, node-exporter, prometheus, telegraf, traefik, zookeeper (zookeeper also takes `--full`; its default is quick) |
| `run.sh <image-tag> [--quick]` | curl, haproxy, memcached, mosquitto, redis, valkey |
| `run.sh <image-tag> <version> [--quick]` | mariadb, postgresql |
| `run.sh <image-tag> [<test-file>...]` | nginx |

When calling a `<version> <image-dir>` runner by hand, pass an absolute `<image-dir>`
(gotcha UP-10). Do not change an existing runner's signature as part of discovery.

## Step 8: Run the quick gate and record the result

Action (the image must already be built with `make build`):

```bash
LOG="$(mktemp)"
make -C images/<IMAGE>/<BRANCH> upstream-test-quick > "$LOG" 2>&1; echo "exit=$? log=$LOG"
```

Verification: `exit=0`, and the log shows tests that ran (a suite that ran zero tests is a
failure).

Then append one line under the newest `## Results` heading of `images/<IMAGE>/TESTING.md`:

```
- Upstream quick (Class <A|B>, <runner>): <PASS|FAIL> <counts as printed by the runner> — <version> — <UTC date>
```

Failure rule: non-zero exit. Look the error up in topic 9 of
`.claude/skills/new-image/LEARNINGS.md`; apply a matching fix once and rerun. Still failing:
record the line with `FAIL` and the last error line, and report. Never weaken the runner
(skip lists, `|| true`) to turn a failure into a pass; a skip needs a one-line reason next to
it in the runner and a mention in TESTING.md.

## Known official test suites

The first table is read from the runners in this repository (`images/*/upstream-tests/`).

| Image | Suite location | Runner | Class | What `make upstream-test-quick` runs |
|---|---|---|---|---|
| nginx | separate repository `github.com/nginx/nginx-tests` | `prove` | A (`TEST_NGINX_BINARY`) | `http_variables.t proxy.t rewrite.t` |
| redis | `tests/` in `github.com/redis/redis` | `tclsh tests/test_helper.tcl` | A | 11 `unit/*` suites |
| valkey | `tests/` in `github.com/valkey-io/valkey` | `tclsh tests/test_helper.tcl` | A | 12 `unit/*` suites, `--clients 4` |
| haproxy | `reg-tests/` in the per-branch `git.haproxy.org` repository | `vtest` (VTest2, pinned commit) via `make reg-tests` | A | `reg-tests/http-rules`, `reg-tests/checks`, `reg-tests/connection` |
| memcached | `t/*.t` in the source tarball | `prove` | A (shipped binary linked over `memcached` and `memcached-debug`) | six `t/*.t` files |
| curl | `tests/` in the source tarball | `runtests.pl -c <binary>` | A | tests `1 to 200` |
| mosquitto | `test/broker` in the source tarball | project driver (`python3 test.py`) | A | ten broker tests, serial |
| postgresql | `src/test/regress` in the source tarball | `pg_regress --host` | A (running server) | 28 tests starting with `test_setup` |
| mariadb | `mysql-test/` (10.11) or `mariadb-test/` (11.x) from the `install-tree` stage | `mtr` | A (runner's copy of the shipped tree) | first 200 `main` tests |
| nats | `./server/...` | `go test` | B | `-run 'TestConfigReload\|TestOptions\|TestAuth\|TestJetStreamBasic\|TestMonitor'` |
| caddy | `./...` | `go test` | B | `./caddyconfig/...` |
| coredns | `./...` | `go test` | B | `./core/... ./plugin/file/...` |
| traefik | `./pkg/... ./cmd/...` | `go test` | B (fallback: `integration/` needs the host's Docker daemon) | `./pkg/config/... ./pkg/muxer/... ./pkg/middlewares/headers/...` |
| alertmanager | `./...` | `go test` | B (full mode also drives the shipped binaries) | `./config/... ./dispatch/... ./silence/...` |
| etcd | per module, no go.work | `go test -short` | B | `server=./etcdserver/... client/v3=./... client/pkg=./...` |
| prometheus | `./...` | `go test` | B | `./config/... ./promql/parser/...` |
| node-exporter | `./...` | `go test` | B (full mode also drives the shipped binary) | `./collector/...` |
| blackbox-exporter | `./config/... ./prober/...` | `go test` | B | the same packages with `-short` |
| telegraf | `./...` | `go test` | B | `./config/... ./internal/... ./plugins/parsers/json/...` |
| gitea | upstream unit scope | `go test` | B | `./modules/setting/... ./modules/git/...` |
| zookeeper | `zookeeper-server` module | `maven-surefire` | B | five unit classes, offline |

Not yet integrated. These rows are starting points that have not been verified in this
repository; run the whole skill for them.

| Project | Where upstream keeps tests | Runner |
|---|---|---|
| envoy | `test/` in `github.com/envoyproxy/envoy` | not yet integrated |
| consul | `agent/` in `github.com/hashicorp/consul` | not yet integrated (`go test`) |
| vault | `vault/` in `github.com/hashicorp/vault` | not yet integrated (`go test`) |
| kafka | in the source tree | not yet integrated (gradle) |
| rabbitmq | `deps/rabbit/test/` in `github.com/rabbitmq/rabbitmq-server` | not yet integrated |
| elasticsearch | in the source tree | not yet integrated (gradle) |

## Done means

For `IMAGE=<name>`, from the repository root:

- [ ] `images/<name>/upstream-tests/DISCOVERY.yaml` exists and the Step 6 check exits 0.
- [ ] Every entry of `evidence` is a URL or an existing repository path.
- [ ] If `class` is `A` or `B`: `images/<name>/upstream-tests/run.sh` exists, is executable,
      and `bash -n` on it exits 0.
- [ ] If `class` is `A`: `images/<name>/upstream-tests/Dockerfile.test` exists.
      If `class` is `B`: `grep -c 'AS test' images/<name>/*/image/Dockerfile` is at least 1
      per version directory, and there is no `Dockerfile.test`.
- [ ] Every `images/<name>/*/Makefile` has the targets `upstream-test` and
      `upstream-test-quick` (`grep -cE '^upstream-test(-quick)?:'` prints 2).
- [ ] `make -C images/<name>/<branch> upstream-test-quick` exits 0 for every version directory
      (requires the hardened image to be built).
- [ ] `grep -cE '^- Upstream (quick|full) \(Class [AB]' images/<name>/TESTING.md` is at least 1
      (or the `Upstream suite: none found` line when `class` is `none`).
- [ ] `git status --porcelain images/<name>/upstream-tests` lists no upstream suite files.
