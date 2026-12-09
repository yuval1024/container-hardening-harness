# Valkey Testing Guide

Tests are shared across all Valkey versions. Each version has its own Makefile
that points to the shared `tests/` and `upstream-tests/` dirs. Valkey is a
redis fork; this image mirrors the redis image layout with the official
valkey-container build recipe.

## Directory Layout

```
images/valkey/
  9.1/             # newer branch
    Makefile       # VERSION=9.1.0, COMMIT pinned
    BUILD.md       # exact reproducible build receipt
    image/         # Dockerfile, Dockerfile.vanilla, docker-entrypoint.sh, patches/
  8.1/             # previous stable branch (still patched upstream)
    Makefile       # VERSION=8.1.8, COMMIT pinned
    BUILD.md
    image/
  tests/           # shared pytest functional tests (23 tests)
  upstream-tests/  # official Valkey TCL test suite (Class A — embedded)
```

## Quick Reference

From the repository root:

```bash
# Build
make -C images/valkey/9.1 build                # localhost/safecontainers/valkey:9.1.0-hardened
make -C images/valkey/9.1 build-vanilla        # localhost/safecontainers/valkey:9.1.0-vanilla (FROM valkey/valkey:9.1.0)

# Pytest functional tests (23 tests; both variants must pass identically)
make -C images/valkey/9.1 test
make -C images/valkey/9.1 test-vanilla

# Upstream TCL suite
make -C images/valkey/9.1 upstream-test-quick  # 12 core unit suites, ~3 min
make -C images/valkey/9.1 upstream-test        # full default suite (bounded --clients 8, 3h timeout)

# CVE scan
make -C images/valkey/9.1 scan
make -C images/valkey/9.1 compare
```

Note: the official image lives at `valkey/valkey` (vendor namespace) — there is
no `library/valkey` on Docker Hub. Both pinned versions are published there.

## Test Results (2026-07-04)

### Functional — 2026-07-04 (pytest, shared suite — vanilla is ground truth)

| Image | Result |
|-------|--------|
| localhost/safecontainers/valkey:9.1.0-hardened | 23/23 pass |
| localhost/safecontainers/valkey:9.1.0-vanilla  | 23/23 pass |
| localhost/safecontainers/valkey:8.1.8-hardened | 23/23 pass |
| localhost/safecontainers/valkey:8.1.8-vanilla  | 23/23 pass |

Zero skips — no sanctioned exceptions are needed; every test passes unmodified
on both variants (the non-root check reads `/proc/1/status`, which holds on
hardened uid 10001 and vanilla's setpriv drop to uid 999 alike).

### Upstream TCL suite — 2026-07-04 (quick subset: 12 unit suites, `--clients 4`)

| Image | Result |
|-------|--------|
| localhost/safecontainers/valkey:9.1.0-hardened | All tests passed (1243 ok assertions) |
| localhost/safecontainers/valkey:8.1.8-hardened | All tests passed (1195 ok assertions) |

Suites: unit/auth, unit/protocol, unit/keyspace, unit/scan, unit/type/{string,
incr,list,set,zset,hash}, unit/expire, unit/pubsub. Full mode (default
`./run.sh <image>`) runs the whole default test set with `--clients 8` under a
3-hour timeout; quick mode is the routine gate.

### Trivy 0.50.0 HIGH/CRITICAL + size — 2026-07-04

| Image | H/C findings | Size |
|-------|--------------|------|
| localhost/safecontainers/valkey:9.1.0-hardened | 11 (8 HIGH, 3 CRIT) | 116 MB |
| localhost/safecontainers/valkey:9.1.0-vanilla  | 13 (11 HIGH, 2 CRIT) | 125 MB |
| localhost/safecontainers/valkey:8.1.8-hardened | 11 (8 HIGH, 3 CRIT) | 113 MB |
| localhost/safecontainers/valkey:8.1.8-vanilla  | 10 (8 HIGH, 2 CRIT) | 111 MB |

All 11 hardened findings are debian bookworm base packages (gzip, libacl1,
libtinfo6, ncurses-base/bin, perl-base, zlib1g — the known will_not_fix set);
zero findings in the shipped valkey tree. The 8.1.8 inversion (11 vs 10) is the
documented bookworm-vs-trixie base delta (runtime-base decision
record), not a hardening regression; officials sit on trixie-slim.

TOOLING Note: trivy 0.50.0 segfaults scanning the official valkey images — they
ship an SPDX SBOM at `/usr/local/valkey.spdx.json` that crashes trivy's SPDX
unmarshaller. Scan vanilla with
`--skip-files /usr/local/valkey.spdx.json` (or upgrade trivy). The hardened
image copies only `/usr/local/bin` and is unaffected.

## Test Types

| Type | Location | What it tests | Connects to |
|------|----------|---------------|-------------|
| pytest functional | `tests/` | strings/lists/hashes/sets/zsets, INFO + version-vs-tag, non-root server, AOF persistence, custom valkey.conf | running container (random host ports, exec valkey-cli) |
| upstream TCL | `upstream-tests/` | official Valkey suite: protocol, keyspace, types, expire, pubsub, auth (+ full suite on demand) | embedded — harness spawns our valkey-server binary |

## How Upstream Tests Work (Class A — embedded)

The Valkey TCL suite needs the full source tree (`tests/support/`, helpers) and
spawns `src/valkey-server` itself. The runner:

1. Clones valkey-io/valkey at the release tag and asserts the commit equals the
   pin in `run.sh` (valkey tags are lightweight — tag hash == commit hash)
2. Copies the shipped binaries out of the image under test and symlinks them
   over `src/valkey-server`, `src/valkey-cli`, etc.
3. Runs `tclsh tests/test_helper.tcl` with bounded parallelism (`--clients 4`
   quick / `--clients 8` full) wrapped in `timeout` (2700s / 10800s) so a
   jammed suite fails instead of hanging

Pinned commits live in `upstream-tests/run.sh` (valkey tags are lightweight:
tag hash == commit hash, verifiable with `git ls-remote`).

## Known deltas vs official image (sanctioned, documented)

1. Runtime base: debian bookworm-slim (ours) vs trixie-slim (official) — see
   the runtime-base decision; a trixie/distroless evaluation is
   the follow-up.
2. Non-root by construction: `USER valkey` (uid 10001) — the server process
   never runs as root. Official starts root and drops to uid 999 via setpriv in
   docker-entrypoint.sh. Same entrypoint script is shipped, so `--user` and
   root-mode behavior stay official-compatible.
3. HEALTHCHECK (`valkey-cli ping`) added to both hardened and vanilla wrappers;
   the official image defines none.
4. Source obtained via pinned git tag clone instead of the release tarball —
   identical tree, verified by commit assert (tarball SHA256s recorded in
   BUILD.md for cross-reference).

None of these require test exceptions — the functional suite passed 23/23 on
both variants (2026-07-04).
