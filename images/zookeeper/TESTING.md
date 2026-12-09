# Apache ZooKeeper Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.
First JVM-family image in SafeContainers.

## Directory Layout

```
images/zookeeper/
  3.9.5/           # current release (VERSION=3.9.5)
  3.9.4/           # previous release, same 3.9 branch (VERSION=3.9.4)
    Makefile, BUILD.md, image/{Dockerfile,Dockerfile.vanilla,docker-entrypoint.sh,patches/}
  tests/           # shared pytest functional tests (16 tests, no client library needed)
  upstream-tests/  # surefire runner (Class B — test stage in the hardened Dockerfile)
  TESTING.md
```

Version dirs use FULL patch versions (3.9.5/, 3.9.4/) because both supported
versions share the 3.9 support branch — the version-dir naming rule (memcached
precedent). The 3.8 line is EOL upstream.

## Quick Reference

From the repository root:

```bash
make -C images/zookeeper/3.9.5 build test           # build + functional (hardened)
make -C images/zookeeper/3.9.5 test-vanilla         # same 16 tests vs official image
make -C images/zookeeper/3.9.5 upstream-test-quick  # surefire quick subset (offline, ~40s)
make -C images/zookeeper/3.9.5 upstream-test        # FULL zookeeper-server surefire (on-demand, hours)
make -C images/zookeeper/3.9.5 compare              # trivy hardened vs vanilla + sizes
```

## Functional tests (layer 2)

16 tests in `tests/test_zookeeper_deep.py`, all passing on both hardened and
vanilla (vanilla is ground truth — the official image was probed before any
test was written): default entrypoint config generation (readiness via
AdminServer), mounted `/conf/zoo.cfg` (clientPort 2181 + 4lw whitelist),
ZOO_TICK_TIME env override visible in `conf` 4lw, myid written, `ruok`→`imok`
over a raw socket, `srvr` Mode standalone, `stat` version matches the image
tag, `mntr` metrics, AdminServer `/commands/stat` JSON version, zkCli
create/get, set, delete (rc=1 on NoNode), ephemeral node gone after session
expiry, persistence across container re-create on named volumes at
/data + /datalog, SIGTERM fast shutdown (exit 143, <15s), server process
non-root (pid-1 uid: 10001 hardened / 1000 vanilla — per-variant assert, no
skips).

Client model: no external ZooKeeper client dependency — raw-socket
four-letter-words + AdminServer HTTP from the host (both on random mapped
ports), and the shipped `zkCli.sh` via exec (which tests the shipped client
tooling as a bonus).

Ground-truth findings baked into the tests (all verified on zookeeper:3.9.5):

- `zkServer.sh start-foreground` execs the JVM, and the official entrypoint
  gosu-drops first — PID 1 is java as uid 1000 on vanilla; SIGTERM exits 143
  (JVM default) in ~1s. 143 is the graceful path; 137 means SIGKILL.
- One-shot zkCli exits without closing its session — ephemeral nodes survive
  until the negotiated session timeout (30s), not until process exit.
- zkCli output interleaves znode data with client logs whose text contains
  arbitrary substrings ("TLSv1.1" matches a naive "v1" check) — assertions
  must match whole lines.
- 4lw commands need `4lw.commands.whitelist` (env
  `ZOO_4LW_COMMANDS_WHITELIST=*` in both entrypoints); the AdminServer (:8080)
  is enabled by default and needs no whitelist — used for readiness when the
  whitelist is absent.

## Upstream suite (layer 1 — Class B, surefire in the Dockerfile test stage)

ZooKeeper's own suite is the zookeeper-server maven surefire tree; servers are
embedded in JVM tests (Class B, in-process — no external-binary
harness). Per the Class-B pattern (nats/caddy/etcd), the hardened Dockerfile
has a `test` stage FROM builder: same SHA512-pinned source tarball, same
temurin-17-jdk toolchain, same ~/.m2 repository as the artifacts that ship.

`upstream-tests/run.sh <version> <image-dir> [--quick|--full]` drives
`docker build --target test --no-cache-filter test` and then asserts the
shipped image's `zkServer.sh version` equals the tag.

- **Quick (default):** 5 small deterministic unit classes
  verified present at both tags — PathUtilsTest, PathTrieTest,
  SerializeUtilsTest, DataTreeTest, QuorumPeerConfigTest (66 tests). The
  builder prefetches all test-scope deps (test-compile + one warm class), so
  the gate layer runs maven fully offline (`-o`) — 0 downloads across reruns,
  verified deterministic ×2 per version. In-stage `timeout 1800`.
- **Full (on-demand):** the entire zookeeper-server surefire suite
  (`TEST_RUN=""`). Upstream CI shards it across many executors and it takes
  hours; bounded by an in-stage `timeout 14400` (4h). This is deliberately not
  a routine gate — the decision is quick-subset + functional
  depth via 4lw/zkCli instead.
- Negative path verified: a bad selector
  (`TEST_RUN=DataTreeTest#testNoSuchMethodZZZ`) fails the build (pipefail via
  bash SHELL — the temurin-jammy builder's /bin/sh is dash, which does not
  support `set -o pipefail`).

## Benchmarks

Skipped ("if applicable") — no pgbench/memtier-caliber standard bench tool for
ZooKeeper; matches the postgresql/mariadb/etcd DB-class precedent.
`zk-latencies`/`zk-smoketest` (phunt) noted as candidates if wanted later.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

1. **Build provenance:** official installs the Apache `-bin` release tarball
   (GPG-verified) on eclipse-temurin:17-jre-jammy; we compile the Apache
   source tarball (SHA512-verified) with maven and ship the resulting
   zookeeper-assembly distribution on debian:bookworm-slim + the Temurin 17
   JRE copied from eclipse-temurin:17-jre-jammy (same JRE family/version —
   `java -version` prints the same Temurin build on both variants).
2. **Version stamp:** official jars are built from the release git checkout, so
   `stat`/`srvr` print `3.9.5-<git sha>`; the source tarball has no `.git`, so
   our stamp is `3.9.5-<empty rev>`. Version tests match the `3.9.5` prefix.
3. **Non-root-only model:** official starts root and gosu-drops to
   zookeeper (uid 1000); ours is `USER zookeeper` uid 10001 throughout, gosu
   is not shipped, and the entrypoint's root branch is removed. `docker run
   --user` step-down semantics are therefore not supported. Bind mounts on
   /data, /datalog, /logs need host-side chown to 10001 (named volumes
   inherit via copy-up).
4. **Packages dropped:** wget, gnupg, dirmngr, gosu, netcat (official installs
   them; none are needed at runtime). `docs/` and Windows `*.cmd` scripts are
   not shipped.
5. **HEALTHCHECK:** we define one (bash /dev/tcp TCP-connect on 2181, exec
   form, same probe on both variants — verified `healthy` on both); the
   official image defines none.

## Results — 2026-07-04 (initial onboarding)

- Build: hardened ×2 first-try green (in-runtime asserts: `java -version`,
  `zkServer.sh version` == tag). ~4 min each (maven build 1m36s of it).
- Functional: **16/16 PASS on all four variants** (3.9.5/3.9.4 ×
  hardened/vanilla), zero skips.
- Upstream quick gate: **66 tests / 0 failures / 0 skipped** per version,
  offline (0 maven downloads in the gate layer), rerun-deterministic (×2 on
  3.9.5), shipped-version identity asserted; negative-selector path fails as
  expected. Full surefire documented as on-demand (above).
- Healthcheck: reaches `healthy` on hardened and vanilla (3.9.5 probed).
- Trivy 0.50.0 HIGH/CRITICAL (2026-07-04 DB):

  | image | OS pkgs | Java (jars) | total |
  |---|---|---|---|
  | 3.9.5-hardened | 11 (8H/3C) | 9 H | 20 |
  | 3.9.5-vanilla  | 0          | 9 H | 9  |
  | 3.9.4-hardened | 11 (8H/3C) | 9 H | 20 |
  | 3.9.4-vanilla  | 2 H        | 9 H | 11 |

  Reading (both sides): the Java findings are identical
  hardened-vs-vanilla per version (jackson-databind 2.15.2 ×2, netty-handler
  ×3, netty-codec ×1, jetty-http ×1, plus jline-remote-telnet ×2 on 3.9.5 /
  org.apache.zookeeper:zookeeper itself ×2 on 3.9.4 — CVE-2026-24281/-24308,
  fixed in 3.9.5) — all pinned by the tag's pom; our build introduces
  nothing and can fix nothing there without a new upstream release. The
  OS-side compare is the known bookworm-slim will_not_fix base set (gzip,
  libacl1, ncurses ×3, perl-base ×5, zlib1g — same 11 as
  nats/caddy/mariadb/coredns) vs an ubuntu jammy base that was fully patched on that date
  (0 findings on 3.9.5-vanilla; 2 on the older 3.9.4-vanilla snapshot,
  libssl3/openssl). Same pattern as the other debian-based images: the compare
  outcome is decided by the official base's freshness — evidence for a
  fresher runtime base. What hardening does buy here: 5 fewer
  attack-surface packages (wget/gnupg/dirmngr/gosu/netcat), non-root by
  default, and −79MB.
- Sizes: hardened 238/236 MB vs vanilla 317/315 MB (−25%).
