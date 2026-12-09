# Image layout

Every image is one directory under `images/`. The directory holds everything needed to
build the image, test it and compare it with the official one. Nothing outside the
directory is needed except `lib/test_helpers.py`, which the test suites import.

## The contract

```
images/<name>/
  <branch>/                 one directory per supported upstream branch (nginx 1.26,
                            postgresql 18); the full patch version when two supported
                            versions share a branch (memcached 1.6.43, zookeeper 3.9.5)
    Makefile                the build, test and scan targets for this branch
    BUILD.md                the build receipt (see build-receipt.md)
    image/
      Dockerfile            hardened image, built from pinned source
      Dockerfile.vanilla    thin wrapper around the official upstream image
      patches/              source patches applied during the build (may be empty)
      ...                   configuration files and entrypoint scripts the image ships
  tests/                    pytest functional suite, shared by all branches; it runs
                            against the hardened and the vanilla image through --image
  upstream-tests/           run.sh runs the upstream project's own test suite (Class A
                            also has Dockerfile.test); DISCOVERY.yaml is the discovery
                            record of a newly onboarded image
  benchmarks/               optional
  TESTING.md                how to run every gate, dated results, accepted differences
                            from the official image
```

This page is the normative text of the contract. `images/README.md` is the short
orientation for the directory, and `tests/test_catalog_contract.py` enforces the part
of the contract that a test can check ([below](#what-enforces-the-contract)).

The rules that go with the tree:

- **Tags.** `localhost/safecontainers/<name>:<version>-hardened` and `...-vanilla`
  ([Tags](#tags)).
- **Verified source.** Every hardened Dockerfile verifies its source: a SHA-256
  (SHA-512 for ZooKeeper) for a tarball, or the commit a git tag resolves to. The build
  fails on a mismatch ([build-receipt.md](build-receipt.md)).
- **Non-root.** Every final stage declares a non-root `USER` with uid 10001
  ([Runtime user and low ports](#runtime-user-and-low-ports)).
- **Two shapes of upstream suite.** Class A: the suite is an external program that
  drives the binary taken from the built image. Class B: the suite runs in-process
  (`go test`, Maven Surefire), so it runs in a `test` stage of the hardened Dockerfile,
  on the same checkout and toolchain as the shipped binary ([testing.md](testing.md)).
- **A runner can fail.** `upstream-tests/run.sh` exits non-zero when the suite fails,
  when it is given a version it has no pinned sources for, and when the shipped binary
  does not report the version under test (the version probe must succeed and match the
  version as a whole token). It exits 2 on an unknown mode argument or a version it
  cannot parse. A known failure is never hidden behind a blanket success
  ([testing.md](testing.md#limits-of-this-gate)).
- **No fixed host ports.** Tests publish container ports on random host ports. The
  shared pytest helpers are in `lib/test_helpers.py`.
- **Scans need Trivy on the host:** `scan`, `scan-vanilla` and `compare`.

"Hardened" is the image this repository builds from source. "Vanilla" is the official
upstream image with labels added and, in 32 of the 44 version directories, a
`HEALTHCHECK`; nothing else changes. It is the baseline for the functional tests and for
the vulnerability comparison. In 14 of those 32 directories (alertmanager,
blackbox-exporter, caddy, node-exporter, prometheus, telegraf, traefik) the hardened
image is distroless and has no `HEALTHCHECK`, because it has no shell or HTTP client to
run one:

```bash
grep -l '^HEALTHCHECK' images/*/*/image/Dockerfile.vanilla | wc -l      # 32
grep -L '^HEALTHCHECK' $(grep -l '^HEALTHCHECK' images/*/*/image/Dockerfile.vanilla \
    | sed 's/\.vanilla$//') | wc -l                                      # 14
```

The repository holds 21 images and 44 version directories:

```bash
ls -d images/*/ | wc -l            # 21
ls -d images/*/*/image | wc -l     # 44
```

`catalog.yaml` at the repository root lists them with their versions, tags, upstream
image, runtime base, pin type and user. It is generated from the directories by
`tools/catalog.py` (`make catalog`) and is never edited by hand.
`python3 tools/catalog.py --markdown` prints the same data as a table; the table in
`images/README.md` is that output. The upstream suite of each image is in the table of
[testing.md](testing.md#gate-2-the-upstream-projects-own-suite).

## A real example: nats

These are the files git tracks for `images/nats/` (the `2.12/` directory has the same
files as `2.14/`):

```
images/nats/
  2.14/
    Makefile                  VERSION ?= 2.14.3; defines the ten targets listed below
    BUILD.md                  source tag and commit, base images, build command, deltas
    image/
      Dockerfile              three stages: builder, test, runtime
      Dockerfile.vanilla      FROM nats:${VERSION} plus four labels
      nats-server.conf        default configuration copied to /etc/nats/
      passwd                  one line: user nats, uid 10001
      group                   one line: group nats, gid 10001
      patches/.gitkeep        no patches; the directory must exist for the COPY
  2.12/                       same layout, VERSION ?= 2.12.12
  tests/
    conftest.py               fixtures, a minimal NATS protocol client, --image option
    test_nats_deep.py         15 tests
  upstream-tests/
    run.sh                    go test in the Dockerfile's test stage, then a version check
  TESTING.md
```

The `passwd` and `group` files exist because the runtime base has no shell: users cannot
be created with `RUN useradd`. See [distroless-runtime.md](distroless-runtime.md).

Running the gates creates files that are ignored by git: `upstream-tests/results/`,
`.pytest_cache/` and `__pycache__/`.

## Makefile targets

Every version directory defines the same targets. List them with:

```bash
make -C images/nats/2.14 help
```

| Target | What it does |
|---|---|
| `build` | Builds the hardened image from `image/Dockerfile` |
| `build-vanilla` | Builds the vanilla image from `image/Dockerfile.vanilla` |
| `test` | Runs the functional suite against the hardened image |
| `test-vanilla` | Builds the vanilla image, then runs the same suite against it |
| `upstream-test` | Runs the upstream project's full suite (can take hours) |
| `upstream-test-quick` | Runs a documented subset of the upstream suite |
| `scan` | Scans the hardened image with Trivy, HIGH and CRITICAL only |
| `scan-vanilla` | Builds the vanilla image, then scans it the same way |
| `compare` | Builds both images, scans both with Trivy (HIGH and CRITICAL) and prints both image sizes. Findings do not fail the target; a scan that cannot run does |
| `clean` | Removes the two image tags |

All 44 Makefiles define these ten targets and `help`
(`grep -l '^scan-vanilla:' images/*/*/Makefile | wc -l` prints 44). The contract test requires all ten
(`REQUIRED_TARGETS` in `tests/test_catalog_contract.py`) and requires `help` to list
each of them. Four Makefiles (caddy, redis) also have `benchmark` targets.

The root `Makefile` forwards to these: `make build IMG=nats` runs `build` in the newest
version directory of `nats`.

## Tags

```
localhost/safecontainers/<name>:<version>-hardened
localhost/safecontainers/<name>:<version>-vanilla
```

`<version>` is the full upstream version (`2.14.3`), taken from `VERSION ?=` in the
Makefile. The prefix comes from the `REGISTRY` variable. Keep it starting with
`localhost/safecontainers/`: several test suites use that prefix to tell a hardened image from a
vanilla one.

## Variations you will meet

- **Version directory names.** Most are `<major>.<minor>`. See
  [versioning.md](versioning.md) for the exceptions.
- **Upstream test files.** Images whose suite drives the shipped binary also have
  `upstream-tests/Dockerfile.test` and usually `entrypoint.sh`. See
  [testing.md](testing.md).
- **Benchmarks.** `images/caddy/`, `images/haproxy/` and `images/redis/` have a
  `benchmarks/` directory. It is optional and not part of the contract.
- **Vanilla version.** `images/memcached/` sets `VANILLA_VERSION` in its Makefiles because
  the vanilla image is pinned separately from the hardened version.

## Runtime user and low ports

The final stage of all 44 Dockerfiles sets a non-root `USER`, and the user has uid 10001
in every image. No image starts a process as root.

```bash
grep -L '^USER' images/*/*/image/Dockerfile    # prints nothing
```

Five images listen on a port below 1024 by default: caddy (80, 443), traefik (80),
coredns (53), nginx (80) and haproxy (80). A non-root process may bind such a port only
when the kernel setting `net.ipv4.ip_unprivileged_port_start` allows it, or when the
process has the capability `NET_BIND_SERVICE`. The images use two approaches, and each
has a cost that an operator must know.

| Images | Approach | Does not work when |
|---|---|---|
| caddy, traefik | Nothing in the image. Docker sets `net.ipv4.ip_unprivileged_port_start=0` inside a container. They start under `--cap-drop ALL` | that setting is higher than the port: the bind fails with `permission denied`, and `--cap-add NET_BIND_SERVICE` does not change that; listen on a port of 1024 or higher there. `images/caddy/2.11/BUILD.md` names `--network=host`, where the host's value applies |
| coredns, nginx, haproxy | A file capability on the server binary, set in the builder stage (`setcap cap_net_bind_service=+ep`); it survives the copy into the final stage. They bind the port also where the setting is 1024 | the container is started with `--cap-drop ALL`: it does not start at all |

Each of the five images states in its `TESTING.md` what this means for a deployment.

```bash
grep -l '^ *\(RUN\|&&\) *setcap' images/*/*/image/Dockerfile    # the six Dockerfiles of the second row
```

The second row is a property of file capabilities. The kernel refuses to execute a
binary whose file capability is missing from the bounding set of the container, so the
failure does not depend on the port the server is configured to use:

```bash
docker run --rm --cap-drop ALL localhost/safecontainers/coredns:1.14.4-hardened
# exec /coredns: operation not permitted
```

Add the one capability back:

```bash
docker run --rm --cap-drop ALL --cap-add NET_BIND_SERVICE localhost/safecontainers/coredns:1.14.4-hardened
```

Where the behaviour was measured:

- nginx and haproxy: the table of start options in `images/nginx/TESTING.md` and
  `images/haproxy/TESTING.md` (2026-12-08). In those tables
  `--security-opt no-new-privileges` does not prevent the start. Both files give the
  Kubernetes form, `capabilities: drop: ["ALL"], add: ["NET_BIND_SERVICE"]`, and say
  that it was derived from the Docker runs and not tested on a cluster.
- coredns, caddy and traefik: started for this page on 2026-12-09 with Docker 27.4.1
  on the hardened images of the newest version directory, with `--cap-drop ALL` and
  with `--sysctl net.ipv4.ip_unprivileged_port_start=1024`. coredns failed only with
  the first option; caddy and traefik failed only with the second.

The other sixteen images are not affected: their binaries carry no file capability, and
their default ports are above 1024 (curl has none).

## Known gaps against the current contract

The contract and the onboarding procedure were tightened after most of the catalog
existed. These differences are known and are not hidden:

- **No discovery record.** The 21 existing images predate
  `upstream-tests/DISCOVERY.yaml`, and none of them has one
  (`ls images/*/upstream-tests/DISCOVERY.yaml` finds nothing). Their suite and class
  are recorded in the table of
  [testing.md](testing.md#gate-2-the-upstream-projects-own-suite) and in the "Known
  official test suites" table of `.claude/skills/upstream-test-discovery/SKILL.md`. The
  record is required for newly onboarded images.
- **Functional suites below the 15-test minimum** that the onboarding procedure sets
  for new images: nginx (9), postgresql (13), node-exporter (13), mariadb (14). The
  other 17 suites have 15 to 23 tests
  (`grep -c 'def test_' images/*/tests/test_*_deep.py`).
- **nginx: the full upstream suite fails.** `make upstream-test` exits non-zero on both
  versions. The results blocks of `images/nginx/TESTING.md` list the failing test
  files; their cause has not been investigated, and no expected-failure list hides
  them. The haproxy runner accepts the three failures listed for the 3.0 branch in
  `images/haproxy/upstream-tests/expected-failures.txt`.
- **No "Known deltas" list in three `TESTING.md` files.** nginx and haproxy list their
  differences from the official image under "Sanctioned deviations"; redis has no such
  section.
- **Runner arguments and image names differ.** New runners take
  `run.sh <version> <image-dir> [--quick]`; the nine Class A runners take an image tag
  instead (the table of signatures is in the upstream-test-discovery skill). Start
  every runner through `make upstream-test` or `make upstream-test-quick`, which pass
  the right arguments. Runners tag their helper images under the same `REGISTRY` as the
  image they test, with the version: a Class B runner tags the Dockerfile's `test` stage
  `$REGISTRY/<image>-upstream-test:<version>`, a Class A runner tags its runner image
  `$REGISTRY/<image>-upstream-tests:<version>` (mariadb builds two:
  `$REGISTRY/sc-mariadb-install-tree:<version>` and `$REGISTRY/sc-mariadb-mtr:<version>`).
  Two runs with different registries or versions never share a helper tag.

## What enforces the contract

`tests/test_catalog_contract.py` checks every image and version directory without Docker.
Among its checks: required files exist, the Makefile defines the ten required targets
and its `help` lists them,
every `COPY` source exists in a fresh clone, the final stage runs as a non-root user,
the final base is not a floating `latest`, a distroless final stage is digest-pinned and
has no `RUN`, the source is pinned, and the vanilla Dockerfile starts from an upstream
image. `tests/test_catalog_yaml.py` fails when `catalog.yaml` no longer
matches the directories. `tests/test_makefile_compare.py` checks that the `compare`
recipe of every Makefile runs both scans and cannot hide a failing scanner. Run them
with:

```bash
make test
```
