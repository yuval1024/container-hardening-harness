# Mosquitto Image Testing

How the SafeContainers mosquitto images (2.1.2, 2.0.22) are tested, and the
results for the current build.

## Directory layout

```
images/mosquitto/
  2.1/                      # newer line (2.1.2)
    Makefile                # build/test/scan targets
    BUILD.md                # exact reproducible build receipt
    image/
      Dockerfile            # hardened from-source build (debian bookworm)
      Dockerfile.vanilla    # wraps eclipse-mosquitto:2.1.2-alpine (see below)
      docker-entrypoint.sh  # vendored official entrypoint (shebang ash->sh)
      patches/              # empty (future use)
  2.0/                      # previous stable line (2.0.22)
    Makefile
    BUILD.md
    image/
      Dockerfile            # + static libwebsockets 4.2.1 (official pin)
      Dockerfile.vanilla    # wraps eclipse-mosquitto:2.0.22
      docker-entrypoint.sh
      mosquitto-no-auth.conf
      patches/
  tests/
    conftest.py             # fixtures + dependency-free raw MQTT 3.1.1 client
    test_mosquitto_deep.py  # 21 functional tests (shared hardened+vanilla)
  upstream-tests/
    Dockerfile.test         # Class A-embedded runner (official test/broker suite)
    entrypoint.sh           # full / --quick modes, skip-list mechanism
    run.sh                  # build + run, results under results/
  TESTING.md                # this file
```

## Quick reference

```bash
cd images/mosquitto/2.1        # or 2.0

make build                     # hardened image from source
make build-vanilla             # official-image wrapper (baseline)
make test                      # pytest functional tests vs hardened
make test-vanilla              # same tests vs vanilla (ground truth)
make upstream-test             # official test/broker suite vs shipped binary
make upstream-test-quick       # 10-test core subset
make compare                   # trivy CVE + size comparison
```

Pytest is always invoked as
`python3 -m pytest test_mosquitto_deep.py -v -o "addopts=" --image <tag>`
(the Makefile targets do this).

## Test layers

### 1. Upstream tests (`upstream-tests/`) — most important layer

The official mosquitto `test/broker` suite (Python; each test spawns the
broker binary at `<tree>/src/mosquitto` with a per-test .conf) run against the
exact shipped hardened binary:

- The runner builds the source tree from the same SHA256-pinned release
  tarball as the image build (no floating git refs), the same way upstream CI
  does (`.github/workflows/mosquitto-make.yml`: plain `make` with config.mk
  defaults; we add `WITH_DOCS=no` to skip man-page tooling).
- `src/mosquitto` is then replaced with the shipped binary, and the shipped
  plugin `.so` files are overlaid over the in-tree ones, so broker + plugins
  under test are the shipped artifacts.
- Parallelism is bounded by upstream's own `ptest.py` driver: max 20
  concurrent tests, up to 5 retries per test (the suite is timing-sensitive by
  design), 3-minute per-test cap; the whole run is wrapped in `timeout 5400`.
- The suite covers connect/auth edge cases, QoS0-2 state machines, retain,
  wills, clean-session/persistence, bridges (spawning multiple broker
  instances), TLS/PSK (pre-generated test CA, valid to 2030), auth plugins
  (C plugins compiled by `test-compile`), dynamic-security, MQTT v5
  properties, and (2.1) http_api + acl-file/persist-sqlite plugin tests.
- Scope decision: `test/lib`, `test/client`, `test/unit` and `test/apps` test
  in-tree-built library/client/source artifacts, not the shipped broker — the
  broker suite is the layer that exercises our shipped bits, so it is what we
  run. (Upstream's own `make ptest` additionally runs those suites against
  in-tree builds.)

Run:

```bash
cd upstream-tests
./run.sh localhost/safecontainers/mosquitto:2.1.2-hardened            # full (~6 min)
./run.sh localhost/safecontainers/mosquitto:2.0.22-hardened --quick   # subset (~30 s)
```

Results land in `upstream-tests/results/YYYYMMDD-HHMMSS/`.

### Upstream skip list

Empty for both versions — release builds with the official image's
flag set pass the full broker suite with no sanctioned exceptions. The
skip-list mechanism (comment-out via `SKIP_TESTS` in `entrypoint.sh`) stays in
place for future branches.

Note on retries: individual runs typically show a handful of tests passing on
attempt 2-3 (e.g. `06-bridge-*`, `14-dynsec-config-init-*`,
`15-persist-*`) — this is upstream's own flake-retry design (`ptest.py`
retries up to 5x; upstream CI relies on the same mechanism, cmake CI even uses
`--repeat until-pass:5`). A test only counts as failed after 5 attempts.

### 2. Pytest functional tests (`tests/`) — hardened AND vanilla

21 tests, all shared between hardened and vanilla (no skips): broker startup
with a mounted `mosquitto.conf` (listener 1883, `allow_anonymous true`),
version banner in logs, CONNACK accept, broker process runs non-root
(hardened: uid 10001 via USER; vanilla: official broker's own privilege drop
— asserted via `/proc/1/status`), QoS0 roundtrip, QoS1 with PUBACK, QoS2 full
handshake, retained messages, `+`/`#` wildcards, unsubscribe, will message on
unclean disconnect, PINGREQ/PINGRESP keepalive, 100KB payloads,
`$SYS/broker/version` content vs image tag, `$SYS/#` hierarchy, password_file
auth (anonymous rejected rc=5, wrong password rejected, valid credentials
accepted — pwfile generated at test time by `mosquitto_passwd` from the image
under test), persistence across restart on a named volume (saved on SIGTERM),
SIGTERM graceful shutdown (exit code 0), and an in-container
`mosquitto_pub`/`mosquitto_sub` CLI roundtrip.

MQTT traffic uses a dependency-free raw MQTT 3.1.1 client (conftest.py) — no
paho-mqtt requirement on the host. All containers use random host ports and
`sc-mosquitto-test-*` names; mounted files are chmod 644 so uid 10001 can read
them.

### 3. Benchmarks

Not included (matches the postgresql/mariadb Class-A precedent; no standard
pinned MQTT benchmark tool in the ecosystem of the caliber of pgbench/
memtier). If added later: `mosquitto_pub`/`sub` throughput or emqtt-bench on a
private docker network.

## Results (2026-07-04 builds)

### Functional tests — 2026-07-04 (shared suite, both variants)

| Image | Result |
|-------|--------|
| localhost/safecontainers/mosquitto:2.1.2-hardened | 21/21 PASS |
| localhost/safecontainers/mosquitto:2.1.2-vanilla (eclipse-mosquitto:2.1.2-alpine) | 21/21 PASS |
| localhost/safecontainers/mosquitto:2.0.22-hardened | 21/21 PASS |
| localhost/safecontainers/mosquitto:2.0.22-vanilla (eclipse-mosquitto:2.0.22) | 21/21 PASS |

### Upstream test/broker suite — 2026-07-04 (shipped binary + plugins under test)

| Image | Quick (10 tests) | Full suite |
|-------|------------------|-----------|
| 2.1.2-hardened | PASS | 276 passed / 0 failed (1 test passed on retry), exit 0 |
| 2.0.22-hardened | PASS | msg_sequence_test + 181 passed / 0 failed, exit 0 |

The runner executes the suite as a non-root user (uid 1000) owning the tree,
matching upstream CI semantics. Run as root, the broker drops privileges to
'mosquitto'/'nobody' and cannot write per-test persistence .db files into the
tree — 06-bridge-*/15-persist-* fail with "Permission denied" (hit and fixed
during onboarding; see Dockerfile.test comment).

### CVE comparison (Trivy 0.50.0, HIGH+CRITICAL, 2026-07-04)

| Image | H/C findings | Size |
|-------|--------------|------|
| 2.1.2-hardened (bookworm-slim) | 12 (8H/4C) — all debian base pkgs, 0 in mosquitto tree | 88 MB |
| 2.1.2-vanilla (alpine 3.23) | 1 (p11-kit, fix released) | 22 MB |
| 2.0.22-hardened (bookworm-slim) | 11 (8H/3C) — all debian base pkgs, 0 in mosquitto tree | 85 MB |
| 2.0.22-vanilla (alpine 3.21) | 0 | 11 MB |

**Known base delta (not a hardening regression):** the official
eclipse-mosquitto images sit on fresh alpine; our bookworm-slim runtime
carries the usual will_not_fix/fix_deferred debian base-package backlog (gzip,
libacl1, ncurses, perl-base, zlib1g, libsqlite3-0). This is the same measured
inversion also seen on nats/caddy/
mariadb; the follow-up (distroless/trixie
evaluation) applies to this image too. The mosquitto binaries themselves scan
clean.

## Results — 2026-12-08

2.0.22-hardened was rebuilt after provenance header comments were added to
`image/docker-entrypoint.sh` and `image/mosquitto-no-auth.conf`: the build
succeeded and the functional suite gave 21 passed. Nothing else was re-run on
this date.

## Known deltas vs official images (sanctioned exceptions)

1. **Base**: alpine → debian bookworm-slim (see CVE note above).
2. **User**: official creates uid 1883 and starts as root (entrypoint chowns
   /mosquitto, broker drops privileges itself); ours sets `USER mosquitto`
   (uid 10001) at the image level. Consequence: bind-mounted data dirs must be
   writable by uid 10001 (named volumes get copy-up ownership automatically);
   the entrypoint's root-only chown branch is skipped.
3. **Entrypoint shebang**: `#!/bin/ash` → `#!/bin/sh` (no ash on debian;
   script body unchanged).
4. **HEALTHCHECK added** (official has none): retained `$SYS/broker/version`
   probe via the bundled mosquitto_sub; also added to Dockerfile.vanilla.
   Note: on brokers configured with `allow_anonymous false` the probe reports
   unhealthy — probe assumes the default/anonymous config.
5. **2.1 vanilla tag**: Docker Hub has no plain `eclipse-mosquitto:2.1.2` —
   the 2.1 line ships variant tags only; the vanilla baseline wraps
   `2.1.2-alpine` (verified 2026-07-04).
