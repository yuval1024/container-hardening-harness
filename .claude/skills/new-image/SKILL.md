---
name: new-image
description: "Onboard a new SafeContainers image from scratch: a from-source multi-stage Dockerfile that uses upstream's own build flags, a vanilla baseline wrapping the official image, a per-version Makefile and BUILD.md, a shared pytest functional suite that must pass on hardened and vanilla, the upstream test-suite runner, and TESTING.md. Triggers on: new image, add image, create image, onboard image, build image for, add a version of."
---

# New SafeContainers image

Build one piece of software from pinned source on a minimal runtime base, and prove with three
test layers that the result behaves like the official image. The value comes from building
from source on a minimal base. It does not come from changing compiler flags.

Related files:
- `wiki/how-it-works/image-layout.md` — the layout contract this skill must satisfy;
  `tests/test_catalog_contract.py` enforces it.
- `.claude/skills/new-image/LEARNINGS.md` — gotcha reference by topic. Read the matching
  topic before each step; when something fails, search it for the error text first. The
  gotcha IDs in this skill (GO-n, PIN-n, EP-n, RT-n, FT-n, DL-n, ENV-n, JVM-n) are its entries.
- `.claude/skills/upstream-test-discovery/SKILL.md` — finds and wires the upstream suite.
- `.claude/skills/distroless-migration/SKILL.md` — rules for a distroless runtime stage.

All paths are relative to the repository root.

## Inputs

Collect these before writing any file:

1. **Image name** — lower case, the directory name under `images/` (`haproxy`,
   `node-exporter`). Python cannot import a hyphen, so the test file replaces `-` by `_`.
2. **Versions** — two: the latest stable release and the previous maintained branch. Three
   when the project maintains several long-term branches (postgresql, mariadb).
3. **Source** — a release tarball URL or a git repository, and the exact tag per version.
4. **Default port(s)** and a **readiness check** (`redis-cli ping`, an HTTP GET). A
   command-line tool has neither (see "Images that are not daemons").
5. **Official image reference** — what `docker pull` uses for the official image.

## Prerequisites

| Tool | Needed for | If missing |
|---|---|---|
| `docker` with BuildKit (`docker buildx`), `make`, `git` | everything | stop |
| `python3` with `pytest` and the Docker SDK (`pip install pytest docker`) | Step 6, `make test` | stop |
| `trivy` | `make scan`, `make compare` | finish the other steps; report the scan as not run |
| `gh` (optional) | reading upstream repositories | use `git ls-remote`, a shallow clone, or `curl https://api.github.com/...` |
| `cosign` (optional) | a distroless runtime base | follow the reuse rule of the distroless-migration skill |

Rules for a shared machine: name test containers `sc-<image>-test-*`, never bind a fixed host
port (map to a random port or use a private Docker network), remove what you create.

## Layout to create

**Version directory naming:** a version directory is named after the upstream support branch
(nginx `1.26/`, redis `7.4/`; postgresql branches are majors: `18/`). When two supported
versions share one branch, use the full patch versions (memcached `1.6.43/`, `1.6.31/`).

```
images/<IMAGE>/
  <BRANCH>/                  # one per supported version
    Makefile                 # build, build-vanilla, test, test-vanilla,
                             # upstream-test, upstream-test-quick, scan, scan-vanilla,
                             # compare, clean
    BUILD.md                 # exact, reproducible build receipt
    image/
      Dockerfile             # hardened build from source
      Dockerfile.vanilla     # thin wrapper around the official image
      patches/.gitkeep       # patches applied in the builder; empty by default
      passwd, group          # only for a distroless runtime stage
      <config files>         # only what the image ships
  tests/
    conftest.py              # fixtures; --image selects the image under test
    test_<IMAGE>_deep.py     # 15 to 25 functional tests ('-' in the name becomes '_')
  upstream-tests/
    DISCOVERY.yaml           # written by the upstream-test-discovery skill; required for
                             # newly onboarded images (older images predate it)
    run.sh                   # run.sh <version> <image-dir> [--quick]
    Dockerfile.test          # Class A only
    entrypoint.sh            # Class A only, when the runner needs modes
  benchmarks/run.sh          # optional
  TESTING.md                 # how to run everything, known deltas, results
```

## Step 1: Research

Do this before writing code; record every source you use, BUILD.md needs them.

1. Pull the official image and read its contract:
   `docker image inspect <official>:<version> --format '{{json .Config}}'` (ENTRYPOINT, CMD,
   USER, EXPOSE, VOLUME, WORKDIR, ENV). You will mirror the ENTRYPOINT/CMD split.
2. Find where the official image is **actually built**. Start at
   `https://github.com/docker-library/official-images/blob/master/library/<IMAGE>` (its
   `GitRepo` line), or the vendor's own image repository. A `docker-library/<IMAGE>`
   repository has a `versions.json` with the pinned URL and checksum per version.
3. Find the build flags. If the official Dockerfile compiles, copy its flags. If it copies
   prebuilt binaries (most Go projects), the flags are in the source repository's release
   configuration at the tag (gotcha GO-2). Prefer running the project's own build entry point.
4. Pin the source. Tarball: download once and take its SHA256 (or the checksum type upstream
   publishes). Git: `git ls-remote <repo> 'refs/tags/<tag>' 'refs/tags/<tag>^{}'`; pin the
   `^{}` hash when that line is printed, else the plain hash (gotchas PIN-1, PIN-2).
5. For Go: find the release toolchain, which is not the `go` line of go.mod (gotcha GO-1).
6. List build dependencies and runtime dependencies separately.
7. Check that the official tag for each version is published (gotcha PIN-4).

Verification: you can state, with a URL for each, the source pin, the flag origin, the
toolchain and the official image reference for every version.

## Step 2: Find the upstream test suite

The project's own tests are the most important layer: they were written by the maintainers
and cover what a new functional suite never will. Run the
`upstream-test-discovery` skill for this image now (its Steps 1 to 6 need no built image) and
come back with `images/<IMAGE>/upstream-tests/DISCOVERY.yaml`. The record is required for
newly onboarded images; the images onboarded before it existed have none (see "Known gaps" in
`wiki/how-it-works/image-layout.md`), so there is none to copy. The essence:

- Find what upstream CI runs at the tag: Makefile test targets, CI workflow files, a separate
  tests repository.
- **Class A**: the suite can drive an existing binary or server. A test container runs the
  official suite against the shipped binary.
- **Class B**: the tests compile the product's code (Go, in-JVM suites). They run in a `test`
  stage of the hardened Dockerfile, on the same checkout and toolchain.
- Pin everything the runner fetches. Never clone a test tool from a moving branch.
- Define a quick subset (minutes, deterministic, offline) for `make upstream-test-quick`.

The class decides the Dockerfile shape in Step 3: a Class B image needs a `test` stage.

## Step 3: Dockerfile

Create `images/<IMAGE>/<BRANCH>/image/Dockerfile`. Rules for every image:

- The source pin is an `ARG` with a full default (`COMMIT=<40 hex>` or `SHA256=<64 hex>`) and
  the build **fails** when the fetched source does not match it.
- Use upstream's build system and the official image's flags. Do not invent `CFLAGS` or
  `LDFLAGS`. Where the build system requires explicit flags (nginx `--with-cc-opt`), use the
  ones the official build uses.
- The builder asserts what it built: the binary runs and prints the pinned version. Assert
  features in the runtime stage, not in the builder (gotcha C-3).
- The runtime user is uid/gid 10001 and the image never runs as root.
- Mirror the official image's ENTRYPOINT/CMD split (gotcha EP-1). Ship scripts with
  `COPY --chmod=755`.
- After copying shared libraries into the runtime stage, `RUN ldconfig` (gotcha C-1).

**Compiled service (C, C++) on `debian:bookworm-slim`** — `images/memcached/1.6.43/image/Dockerfile`
is a complete example:

```dockerfile
ARG VERSION=<FULL_VERSION>
ARG SHA256=<sha256 of the source tarball>

FROM debian:bookworm AS builder
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates curl <BUILD_DEPS> \
    && rm -rf /var/lib/apt/lists/*
ARG VERSION
ARG SHA256
WORKDIR /build
RUN curl -fsSL -o source.tar.gz "<SOURCE_URL>" \
    && echo "${SHA256}  source.tar.gz" | sha256sum -c - \
    && mkdir -p src && tar -xzf source.tar.gz -C src --strip-components=1 \
    && rm source.tar.gz
COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd src && for p in /patches/*.patch; do patch -p1 < "$p" || exit 1; done; \
    fi
RUN cd src && ./configure <OFFICIAL_CONFIGURE_FLAGS> \
    && make -j"$(nproc)" \
    && make install

FROM debian:bookworm-slim
ARG VERSION
LABEL org.opencontainers.image.title="<IMAGE>"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
RUN apt-get update && apt-get install -y --no-install-recommends <RUNTIME_DEPS> \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 <IMAGE> \
    && useradd -r -u 10001 -g <IMAGE> <IMAGE> \
    && mkdir -p <DATA_DIRS> && chown <IMAGE>:<IMAGE> <DATA_DIRS>
COPY --from=builder /usr/local/bin/<BINARY> /usr/local/bin/<BINARY>
RUN <BINARY> --version | grep -F "${VERSION}"
EXPOSE <PORT>
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD <HEALTHCHECK_CMD>
USER <IMAGE>:<IMAGE>
ENTRYPOINT ["<BINARY>"]
CMD [<DEFAULT_ARGS>]
```

**Choosing the runtime base.** Use the distroless template below only when the image is a
static binary that needs no shell at run time. If the official image's entrypoint does real work
in a shell (rewrites configuration, maps subcommands, creates files) or the program needs other
tools at run time, keep a `debian:bookworm-slim` runtime as in the template above, run it as a
non-root user, and say why in `BUILD.md`. This is a choice inside onboarding, not a reason to
stop: the "stop and report" row of the distroless-migration skill applies to migrating an
existing image, not to onboarding a new one.

**Static Go binary on a distroless base, with a Class B test stage** —
`images/nats/2.14/image/Dockerfile` is a complete example. Take the base digest and the rules
for the final stage (no `RUN`, `passwd`/`group` files, no shell healthcheck) from the
distroless-migration skill:

```dockerfile
ARG VERSION=<FULL_VERSION>
ARG COMMIT=<40-hex commit of the tag>
ARG GO_VERSION=<release toolchain>

FROM golang:${GO_VERSION}-alpine AS builder
RUN apk add --no-cache git
ARG VERSION
ARG COMMIT
WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" <REPO_URL> . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)
COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for p in /patches/*.patch; do git apply "$p" || exit 1; done; \
    fi
# Static-binary gate: the binary must exist, musl ldd must report "Not a valid dynamic
# program" and the Go build info must record CGO_ENABLED=0; a failing tool fails the build.
RUN go mod download \
    && CGO_ENABLED=0 go build <RELEASE_FLAGS> -o /out/<BINARY> <MAIN_PACKAGE> \
    && test -x /out/<BINARY> \
    && ldd /out/<BINARY> 2>&1 | grep -q "Not a valid dynamic program" \
    && go version -m /out/<BINARY> | grep -q "CGO_ENABLED=0" \
    && /out/<BINARY> --version | grep -F "${VERSION}" \
    && mkdir -p /out/skel/data

# Class B upstream tests: same checkout, toolchain and flags. Not part of the shipped image.
FROM builder AS test
ARG TEST_PKGS=./...
ARG TEST_TIMEOUT=30m
RUN set -o pipefail && CGO_ENABLED=0 go test -count=1 -timeout "${TEST_TIMEOUT}" ${TEST_PKGS} 2>&1 | tee /out/go-test.log

FROM gcr.io/distroless/static-debian13:nonroot@<digest>
ARG VERSION
LABEL org.opencontainers.image.title="<IMAGE>"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
COPY passwd /etc/passwd
COPY group /etc/group
COPY --from=builder --chown=10001:10001 /out/skel/data <DATA_DIR>
COPY --from=builder /out/<BINARY> /usr/local/bin/<BINARY>
EXPOSE <PORT>
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/<BINARY>"]
CMD [<DEFAULT_ARGS>]
```

`set -o pipefail` works in alpine's shell only; on Debian or Ubuntu builders see gotcha ENV-1.

Other families: JVM — `images/zookeeper/` and gotcha JVM-1. A database with a first-run
entrypoint — `images/postgresql/`. A service that shells out to other tools at run time —
`images/gitea/`.

**Files taken from upstream.** When a file in `image/` is copied or adapted from an upstream
project (an entrypoint, a default configuration), give it a header comment with its origin URL,
the tag or commit, the SPDX licence id and what was changed, and add a block for it to the root
`NOTICE` in the same format as the existing blocks (reproduce the copyright line and licence text
when the licence requires it). Add the image's own licence to the list in NOTICE section 2.
A file written from scratch needs neither.

## Step 4: Dockerfile.vanilla

Create `images/<IMAGE>/<BRANCH>/image/Dockerfile.vanilla`: the official image with nothing
changed but labels and, where the official base allows it, a healthcheck.

```dockerfile
ARG VERSION=<FULL_VERSION>
FROM <OFFICIAL_IMAGE>:${VERSION}
ARG VERSION
LABEL org.opencontainers.image.title="<IMAGE>"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="<IMAGE> ${VERSION} vanilla baseline (official image plus labels and a healthcheck)"
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 CMD <HEALTHCHECK_CMD>
```

Fit the probe to the official base: no bash on alpine, nothing at all on scratch or
distroless (omit the HEALTHCHECK there; gotcha EP-6).

## Step 5: Makefile

Create `images/<IMAGE>/<BRANCH>/Makefile` (this is the shape of `images/nats/2.14/Makefile`):

```makefile
# SafeContainers - <IMAGE> <BRANCH>
# Self-contained build targets; shared tests live at ../tests/ and ../upstream-tests/

IMAGE_NAME ?= <IMAGE>
REGISTRY ?= localhost/safecontainers
export REGISTRY
VERSION ?= <FULL_VERSION>
TAG = $(REGISTRY)/$(IMAGE_NAME):$(VERSION)-hardened
VANILLA_TAG = $(REGISTRY)/$(IMAGE_NAME):$(VERSION)-vanilla

.PHONY: build build-vanilla test test-vanilla upstream-test upstream-test-quick scan scan-vanilla compare clean help

help:
	@echo "<IMAGE> <BRANCH> hardened image"
	@echo ""
	@echo "  make build              Build hardened image (VERSION=$(VERSION))"
	@echo "  make build-vanilla      Build vanilla baseline image"
	@echo "  make test               Run pytest functional tests (hardened)"
	@echo "  make test-vanilla       Run pytest functional tests (vanilla)"
	@echo "  make upstream-test      Run the upstream test suite (full)"
	@echo "  make upstream-test-quick  Run the quick upstream subset"
	@echo "  make scan               Run Trivy CVE scan (hardened)"
	@echo "  make scan-vanilla       Run Trivy CVE scan (vanilla)"
	@echo "  make compare            Build both + scan both for CVE comparison"
	@echo "  make clean              Remove built images"

build:
	docker build --build-arg VERSION=$(VERSION) -t $(TAG) image/

build-vanilla:
	docker build --build-arg VERSION=$(VERSION) -t $(VANILLA_TAG) -f image/Dockerfile.vanilla image/

test:
	cd ../tests && python3 -m pytest test_<IMAGE>_deep.py -v -o "addopts=" --image $(TAG)

test-vanilla: build-vanilla
	cd ../tests && python3 -m pytest test_<IMAGE>_deep.py -v -o "addopts=" --image $(VANILLA_TAG)

upstream-test:
	cd ../upstream-tests && ./run.sh $(VERSION) $(CURDIR)/image

upstream-test-quick:
	cd ../upstream-tests && ./run.sh $(VERSION) $(CURDIR)/image --quick

scan:
	trivy image --severity HIGH,CRITICAL $(TAG)

scan-vanilla: build-vanilla
	trivy image --severity HIGH,CRITICAL $(VANILLA_TAG)

compare: build build-vanilla
	@echo "=== CVE Scan: Hardened ==="
	@trivy image --severity HIGH,CRITICAL --quiet $(TAG)
	@echo "=== CVE Scan: Vanilla ==="
	@trivy image --severity HIGH,CRITICAL --quiet $(VANILLA_TAG)
	@docker images --format "{{.Repository}}:{{.Tag}}  {{.Size}}" $(TAG)
	@docker images --format "{{.Repository}}:{{.Tag}}  {{.Size}}" $(VANILLA_TAG)

# -f: an image that does not exist is not an error; any other failure is.
clean:
	docker rmi -f $(TAG) $(VANILLA_TAG)
```

Recipe lines start with a tab. The pytest flag is the one every Makefile in the repository
uses: `-o "addopts="` ignores options from any pytest configuration found above the tests
directory. Add
`benchmark` and `benchmark-vanilla` targets only if Step 8 applies.

Verification:
`make -C images/<IMAGE>/<BRANCH> -s --no-print-directory --eval 'print-%: ; @echo $($*)' print-TAG`
prints `localhost/safecontainers/<IMAGE>:<FULL_VERSION>-hardened`.

## Step 6: Functional tests

Create `images/<IMAGE>/tests/conftest.py`:

```python
"""Fixtures for <IMAGE> functional tests."""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent / "lib"))

import pytest
from test_helpers import cleanup_container, wait_for_ready

import docker

DEFAULT_IMAGE = "localhost/safecontainers/<IMAGE>:<FULL_VERSION>-hardened"


def pytest_addoption(parser):
    parser.addoption("--image", action="store", default=DEFAULT_IMAGE,
                     help="Container image tag to test")


@pytest.fixture(scope="session")
def docker_client():
    return docker.from_env()


@pytest.fixture(scope="module")
def image_under_test(request):
    return request.config.getoption("--image")


def service_ready(container):
    """Return True when the service answers; probe from outside where possible."""
    raise NotImplementedError


@pytest.fixture(scope="module")
def service_container(docker_client, image_under_test):
    container = docker_client.containers.run(
        image_under_test,
        detach=True,
        name=f"sc-<IMAGE>-test-{uuid.uuid4().hex[:12]}",  # unique per run
        ports={"<PORT>/tcp": None},  # random host port
    )
    try:
        assert wait_for_ready(container, service_ready, timeout=30), "not ready within 30s"
        yield container
    finally:
        cleanup_container(container)
```

`lib/test_helpers.py` provides `find_free_port()`, `http_get(port, path)`,
`wait_for_http(port)`, `wait_for_tcp(port)`, `config_mount(host_path, container_path)`,
`wait_for_ready(container, check_fn)`, `run_query(container, command)`,
`cleanup_container(container)` and `image_version(image_tag)`.

Create `images/<IMAGE>/tests/test_<IMAGE>_deep.py` with **15 to 25 tests** covering: core
operations, the features specific to the service, a mounted custom configuration, persistence
across a restart (if it stores data), version and status output, and shutdown on SIGTERM.
The minimum applies to newly onboarded images; the older suites listed under "Known gaps" in
`wiki/how-it-works/image-layout.md` are smaller and are not a model for the size of a new one.

**Vanilla parity.** Every test must pass on the hardened image and on the vanilla image; the
official image is the ground truth for behaviour. Run the suite against vanilla first. If a
test passes on only one variant, the test or the build is wrong. A real difference (for
example the uid) is handled by a per-variant assertion, or a skip, whose comment names a
numbered entry under "Known deltas" in TESTING.md.

Read topic 8 of the gotcha reference before writing tests. The most frequent traps:
`command=` replaces the whole CMD (EP-2); mounted temporary files must be made readable with
`os.chmod(path, 0o644)` (RT-3); an image with `VOLUME` leaks anonymous volumes unless removed
with `v=True` (FT-3); a distroless image has no `id`, `sh` or `grep` (DL-1).

## Step 7: Upstream test runner

Return to the `upstream-test-discovery` skill and do its Steps 7 and 8: it writes
`images/<IMAGE>/upstream-tests/run.sh` (and `Dockerfile.test` for Class A), runs
`make upstream-test-quick` and records the result. If discovery found no suite, TESTING.md
says so and the functional suite carries more weight.

## Step 8: Benchmarks (optional)

Only when the ecosystem has a standard load tool (`memtier_benchmark` or `redis-benchmark`,
`wrk` or `ab`, `pgbench`). `images/<IMAGE>/benchmarks/run.sh` takes an image tag, starts the
container on a private Docker network without host ports, runs the tool, and saves the
output under `benchmarks/results/<YYYYMMDD-HHMMSS>/`. Run it on hardened and vanilla with
identical configuration. `images/caddy/benchmarks/run.sh` is the example to follow.

## Step 9: Build and verify

Run from the repository root, for every version directory `<dir>`. Redirect each gate to a
log file and read the file; never pipe a gate (gotcha ENV-3).

| # | Command | Passes when |
|---|---|---|
| 1 | `make -C <dir> build` | exit 0; the in-Dockerfile pin and version assertions ran |
| 2 | `make -C <dir> build-vanilla` | exit 0 |
| 3 | `make -C <dir> test-vanilla` | exit 0 |
| 4 | `make -C <dir> test` | exit 0; same tests as gate 3 apart from documented deltas |
| 5 | `make -C <dir> upstream-test-quick` | exit 0 |
| 6 | `make -C <dir> compare` | prints both scans; record the HIGH/CRITICAL totals |

Failure rule: search `.claude/skills/new-image/LEARNINGS.md` for the error text and apply the
matching fix. Do not weaken a test or a pin to get a pass. If vanilla passes and hardened
fails, the build is wrong; if hardened passes and vanilla fails, the test assumes something
that is true only of our image.

## Step 10: BUILD.md

Every version directory has a `BUILD.md`: the receipt from which the binary can be
reproduced without reading the Dockerfile.

```markdown
# Build Recipe: <IMAGE> <FULL_VERSION> (hardened)

- Source: <exact tarball URL, or git repository + tag>
- Source pin: <SHA256 of the tarball, or the commit of the tag> (verified in the Dockerfile)
- Version lookup: <the command that lists newer releases of this branch>
- Builder image: <image:tag>
- Runtime image: <image:tag, with the digest for a distroless base>
- Toolchain: <compiler or Go version and where that choice comes from>
- Build flags: <exact flags and their origin: official Dockerfile, release config at the tag>
- Patches: <files in image/patches/, or "none">
- User: <name> (uid/gid 10001)
- Build command: `docker build --build-arg VERSION=<V> -t localhost/safecontainers/<IMAGE>:<V>-hardened image/`
- Known deltas vs official image: <list>
- Vanilla baseline: <official image reference>
- Test evidence: see ../TESTING.md
```

Pinned: the source (commit or checksum), the toolchain version and a distroless runtime base
(by digest). Not pinned: builder images and a `debian:bookworm-slim` runtime are referenced by
tag, and the packages installed from Debian take the version current at build time; the
receipt names those tags so a reader knows what moves. `latest` and clones of a moving branch
are defects. The `Version lookup` line is what `factory-nightly` runs for sources it cannot
look up generically.

## Step 11: TESTING.md and the catalog

Write `images/<IMAGE>/TESTING.md` with: the directory layout; a quick reference of the make
commands; what each test layer covers; how the upstream suite is integrated (class, quick
subset, how to run the full suite); a numbered **Known deltas** list (every intended
difference from the official image, referenced by test comments); and a **Results** section
with the outcome of each Step 9 gate per version, including the scan totals for hardened and
vanilla, split into OS packages and application dependencies where they differ.

Then register the image:

```bash
python3 tools/catalog.py --write     # regenerates catalog.yaml from the image directories
python3 tools/catalog.py --check     # exits 0 when catalog.yaml is current
```

`catalog.yaml` is generated; never edit it by hand. The table in `images/README.md` is
generated too: replace it with the output of `python3 tools/catalog.py --markdown`.

## Step 12: Learning loop

If you met a failure that the gotcha reference did not cover, add one entry to
`.claude/skills/new-image/LEARNINGS.md` in the format given at the end of that file (symptom,
cause, fix, image). If the failure shows that a rule in this document is wrong, change the
rule here as well. Do not append run narratives, checklists or results; results belong in
TESTING.md.

## Images that are not daemons

For a command-line tool (`images/curl/`): no EXPOSE, HEALTHCHECK or CMD; the smoke check is
`<tool> --version` asserted in the Dockerfile; functional tests keep a container alive with an
entrypoint override (`entrypoint=["sleep"], command=["infinity"]`) and exec the tool against
servers on a private Docker network; persistence and shutdown tests are replaced by exit-code
and option tests; no benchmarks.

## Conventions

- **User**: uid/gid 10001. Data directories are owned by it.
- **Tags**: `localhost/safecontainers/<image>:<version>-hardened` and `...-vanilla`.
- **Runtime base**: `debian:bookworm-slim` for dynamically linked software; a digest-pinned
  distroless static base for static binaries.
- **Runtime contents**: shared libraries the binaries need, nothing else. Run `ldd` over
  every shipped ELF (gotcha C-6). No compilers, headers or package caches.
- **Compiled-in defaults**: keep upstream's (gotcha C-2).
- **Patches**: `image/patches/` exists in every version directory, with a `.gitkeep`.
- **Renamed paths across branches**: verify per branch (gotcha C-5).

## Existing images for reference

Start from the image closest to yours:

| Family | Image directory | Why |
|---|---|---|
| Go, static, distroless, Class B | `images/nats/` | smallest complete example |
| Go, official image is CMD-only, benchmarks | `images/caddy/` | entrypoint parity, version stamping |
| Go, multi-module repository, upstream build script | `images/etcd/` | per-module test loop |
| Go, release-config flags, UI assets | `images/prometheus/`, `images/traefik/` | stamp parity, asset stages |
| C, tarball with checksum, Class A | `images/memcached/` | harness driving the shipped binary |
| C, command-line tool | `images/curl/` | not a daemon |
| C, database with entrypoint, Class A against a running server | `images/postgresql/` | non-root initialisation |
| C++, cmake, large install tree | `images/mariadb/` | `install-tree` stage for the suite |
| JVM | `images/zookeeper/` | maven build, JRE copy, offline quick gate |
| Go with run-time tool dependencies | `images/gitea/` | building a pinned dependency from source |

## Done means

For `IMAGE=<name>` and every version directory `<dir>` = `images/<name>/<branch>`, from the
repository root:

- [ ] These files exist: `<dir>/Makefile`, `<dir>/BUILD.md`, `<dir>/image/Dockerfile`,
      `<dir>/image/Dockerfile.vanilla`, `<dir>/image/patches/.gitkeep`,
      `images/<name>/tests/conftest.py`, `images/<name>/tests/test_<name with - as _>_deep.py`,
      `images/<name>/upstream-tests/run.sh`, `images/<name>/upstream-tests/DISCOVERY.yaml`
      (required for newly onboarded images; see "Known gaps" in
      `wiki/how-it-works/image-layout.md` for the older ones),
      `images/<name>/TESTING.md`.
- [ ] `grep -cE '^(build|build-vanilla|test|test-vanilla|upstream-test|upstream-test-quick|scan|scan-vanilla|compare|clean):' <dir>/Makefile`
      prints 10, and `make -C <dir> help` prints one `make <target>` line for each of them.
- [ ] `python3 -m pytest tests/test_catalog_contract.py -q` exits 0 (the layout contract).
- [ ] `grep -cE '^ARG ([A-Z0-9]+_)?(COMMIT|SHA256|SHA512)=[0-9a-f]{40,128}' <dir>/image/Dockerfile`
      is at least 1, and the same hash appears in `<dir>/BUILD.md`.
- [ ] `make -C <dir> build`, `build-vanilla`, `test`, `test-vanilla` and `upstream-test-quick`
      each exit 0.
- [ ] `docker image inspect <TAG> --format '{{.Config.User}}'` is not empty, `root` or `0`.
- [ ] `cd images/<name>/tests && python3 -m pytest test_<...>_deep.py --collect-only -q -o "addopts="`
      reports between 15 and 25 tests.
- [ ] `images/<name>/TESTING.md` has a "Known deltas" list and a "Results" section that
      names every version.
- [ ] `python3 tools/catalog.py --check` exits 0, `grep -c "name: <name>" catalog.yaml`
      prints 1, and the table in `images/README.md` is the current output of
      `python3 tools/catalog.py --markdown`.
- [ ] No container named `sc-<name>-*` is left (`docker ps -a --filter name=sc-<name>-` is
      empty).
