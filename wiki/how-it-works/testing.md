# Testing: the three gates

A hardened image is only useful if it behaves like the official one. Three independent
gates check that. None of them needs the others, and each answers a different question.

| Gate | Question | Where | Needs |
|---|---|---|---|
| Functional suite | Does the shipped image do its job, the same way the official image does? | `images/<name>/tests/` | Docker, pytest |
| Upstream suite | Does the build pass the upstream project's own tests? | `images/<name>/upstream-tests/` | Docker |
| Repository contract | Does every image directory follow the layout and pinning rules? | `tests/` | pytest only |

## Gate 1: the functional suite, on hardened and on vanilla

Each image has one pytest suite, shared by all its version directories. The suite starts
the image as a container and talks to it from outside: a protocol client, HTTP requests,
or `exec` of a binary the image ships. The image under test is a parameter:

```bash
make -C images/nats/2.14 test            # --image localhost/safecontainers/nats:2.14.3-hardened
make -C images/nats/2.14 test-vanilla    # --image localhost/safecontainers/nats:2.14.3-vanilla
```

Suites hold between 9 and 23 tests (`grep -c 'def test_' images/*/tests/test_*_deep.py`).

### Vanilla is ground truth

The same suite must pass on the vanilla image. This is what keeps the tests honest: a
test that fails on the official image is testing an assumption of this repository, not
the behaviour of the software. When hardened and vanilla disagree, the default reading
is that the hardened image has a defect.

### Sanctioned exceptions

A few assertions cannot hold on both images, for example "the process runs as uid
10001" when the official image runs as root. The rule for these:

1. The difference is listed in the image's `TESTING.md` under "Sanctioned deviations".
2. The test handles it explicitly, in one of two ways:
   - a per-variant assertion (`images/zookeeper/tests/test_zookeeper_deep.py` expects
     uid 10001 on hardened and uid 1000 on vanilla), or
   - a skip on vanilla whose message names the `TESTING.md` entry. The shared helper
     `is_vanilla()` in `lib/test_helpers.py` tells the two variants apart.

There are ten such `pytest.skip` calls in the functional suites, in seven images
(`grep -rn 'pytest.skip(' images/*/tests/*.py`). A skip without a `TESTING.md` entry is
a defect. A per-variant assertion is preferred, because it still checks something.

### Test conventions

- Containers get a unique name with a per-image prefix (`sc-nats-test-<n>`) and are removed
  by the fixture that made them.
- Host ports are never fixed. Docker picks a free port, or the test asks
  `find_free_port()` from `lib/test_helpers.py`.
- Readiness is probed from outside the container, because the distroless images have
  no shell to run a probe in.
- Three images carry a file capability and need `NET_BIND_SERVICE` when all
  capabilities are dropped; see
  [image-layout.md](image-layout.md#runtime-user-and-low-ports). The nginx and haproxy
  suites test that port 80 is bound without the unprivileged-port setting.

## Gate 2: the upstream project's own suite

Passing our own tests shows the image works for the cases we thought of. The upstream
suite shows the build is the software its authors intended. How the suite is run depends
on whether it can test a binary it did not build.

**Class A: the suite drives the shipped binary.** A runner image is built from
`upstream-tests/Dockerfile.test`. It contains the upstream source tree at the same
version, the test tools, and the binary copied out of the hardened image. The suite then
starts that binary, or connects to a running hardened container.

**Class B: the suite runs in the Dockerfile's test stage.** Go and JVM unit suites
compile the code under test into the test binary; there is no external binary to point
them at. The hardened `Dockerfile` therefore has a `test` stage that starts `FROM
builder`: same checkout, same toolchain, same build tags as the shipped binary.
`run.sh` builds that stage with `docker build --target test`, then checks that the
shipped image reports the pinned version. The test stage is not part of the shipped
image. The Class B runners accept a relative image directory and take the registry
prefix of the shipped image from `REGISTRY`.

**What a runner fetches is pinned.** Class A runners take the upstream test sources
from the release tarball with the checksum the hardened Dockerfile verifies (curl,
memcached, mosquitto, postgresql), from a git tag whose commit is checked (haproxy,
redis, valkey), or from the install tree of the hardened build (mariadb). The nginx
suite has no release tags, so `images/nginx/upstream-tests/run.sh` pins it to a commit
(`NGINX_TESTS_COMMIT`) and refuses to run on any other checkout. A runner with a
per-version pin table exits non-zero for a version that is not in the table.

| Image | Class | Upstream suite | Quick subset (`upstream-test-quick`) |
|---|---|---|---|
| nginx | A | `nginx-tests` (Perl) at a pinned commit, binary via `TEST_NGINX_BINARY`. **The full suite failed in the 2026-12-08 run** (`images/nginx/TESTING.md`); see the limits below | 3 test files |
| redis | A | TCL suite, source pinned by commit | 11 unit suites |
| valkey | A | TCL suite, source pinned by commit | core unit suites |
| haproxy | A | `reg-tests` (source pinned by commit) run by VTest2 (pinned by commit) | 3 test directories |
| memcached | A | `t/*.t` (Perl `prove`) | 6 test files |
| mosquitto | A | `test/broker` from the checksum-pinned tarball | a list of broker tests, run serially |
| curl | A | `runtests.pl -c <shipped curl>` | tests 1 to 200 |
| postgresql | A | `pg_regress` against a running hardened server | core types, DDL, joins, transactions |
| mariadb | A | `mtr --suite=main` on the install tree the image is cut from | first 200 tests |
| alertmanager | B | `go test` | `./config/... ./dispatch/... ./silence/...` |
| blackbox-exporter | B | `go test` | `-short ./config/... ./prober/...` |
| caddy | B | `go test` | `./caddyconfig/...` |
| coredns | B | `go test` | `./core/... ./plugin/file/...` |
| etcd | B | `go test`, one run per Go module | `server/etcdserver` and the client modules |
| gitea | B | `go test` | `./modules/setting/... ./modules/git/...` |
| nats | B | `go test ./server/...` | five test-name patterns |
| node-exporter | B | `go test` | collector packages |
| prometheus | B | `go test` | `./config/... ./promql/parser/...` |
| telegraf | B | `go test -short` | `./config/... ./internal/... ./plugins/parsers/json/...` |
| traefik | B | `go test` (unit packages) | `./pkg/config/... ./pkg/muxer/... ./pkg/middlewares/headers/...` |
| zookeeper | B | Maven Surefire, `zookeeper-server` | five unit test classes |

The table is derived from `images/*/upstream-tests/run.sh`, the `entrypoint.sh` next to
it and the `upstream-test*` targets of each Makefile. Each image's `TESTING.md` explains
the choice and lists known failures and skips. The table says what is run, not that it
passes: the recorded state of each quick and full run is in the image's `TESTING.md`.

### Limits of this gate

- **Quick is a subset.** `upstream-test-quick` is the gate that is run routinely. The
  full suites take from minutes to hours and are run on demand; see the
  [roadmap](../roadmap.md).
- **Class B does not execute the shipped file.** It tests the same source with the same
  toolchain, plus a version check on the shipped binary. The functional suite is what
  exercises the shipped binary.
- **traefik and node-exporter** have upstream harnesses that can drive a built binary,
  but run as Class B here. `images/traefik/TESTING.md` and
  `images/node-exporter/upstream-tests/run.sh` say why.
- **The full nginx suite is red.** `make upstream-test` for nginx exited non-zero on both
  versions in the 2026-12-08 run: some test files fail, and no expected-failure list is applied to this
  suite. The quick subset passes (recorded for 1.28.3 on the current Dockerfiles).
  `images/nginx/TESTING.md` names the failing files and says that their cause has not
  been investigated and that the official image has not been run through the suite.
- **The full haproxy suite passes with an expected-failure list.**
  `images/haproxy/upstream-tests/entrypoint.sh` exits non-zero on any failed test that
  is not listed for the branch in `images/haproxy/upstream-tests/expected-failures.txt`,
  and when the suite prints no summary line. The list holds three tests for the 3.0
  branch and none for 3.2; their cause has not been investigated either
  (`images/haproxy/TESTING.md`).
- **A full suite that is not listed here is not thereby green.** The state of each full
  suite, with its date, is in the image's `TESTING.md`.

## Gate 3: repository contract tests

`tests/` runs without Docker and without network:

```bash
make test
```

| File | Checks |
|---|---|
| `tests/test_catalog_contract.py` | Layout, Makefile targets, pinning and base rules for every version directory |
| `tests/test_catalog_yaml.py` | `catalog.yaml` matches the directories; the parsers in `tools/catalog.py` |
| `tests/test_cve_compare.py` | Counting and table rendering of `tools/cve_compare.py`, on recorded scan reports |
| `tests/test_cve_repro_runner.py` | The CVE reproduction harness fails closed: `cve-repro/run.py` with a replaced `subprocess.run`, one `reproduce.sh` with a stub `docker` |
| `tests/test_makefile_compare.py` | The `compare` recipe of every Makefile runs both scans and cannot hide a failing scanner |
| `tests/test_dockerhub_pulls.py` | `tools/dockerhub_pulls.py`, with the network replaced by a mock |
| `tests/test_results_summary.py` | The tables that `tools/results_summary.py` derives from a comparison run |
| `tests/test_no_private_strings.py` | No host paths, credentials or internal names in any file |
| `tests/test_shell.py` | `shellcheck` on the shell scripts (skipped when shellcheck is not installed) |
| `tests/test_skills.py` | Skill files: frontmatter, and that the repository paths they name exist |

## What to run before a change

The repository has no hosted CI. The checks are run locally:

| Change | Checks |
|---|---|
| Any change | `make lint`, `make test` (gate 3 and the unit tests of the eval harness); no docker needed |
| An image directory | `make -C images/<name>/<branch> build test test-vanilla upstream-test-quick`, and `scan` for the findings (informational) |

A full upstream suite, the catalog-wide comparison (`tools/cve_compare.py`), the CVE
reproduction cases (`cve-repro/run.py`) and the agent evals (`evals/run.py`) are run by
hand when they are needed; their recorded results are dated.

## Where results are recorded

Pass counts are evidence only with a date and a version next to them. They live in the
"Results" blocks of each image's `TESTING.md`, not in this wiki. The current measured
state of the catalog is in [results.md](../results.md).
