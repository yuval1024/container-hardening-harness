# PostgreSQL Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/postgresql/
  18/              # newest stable major (VERSION=18.4)
  17/              # VERSION=17.10
  16/              # VERSION=16.14
    Makefile, BUILD.md, image/{Dockerfile,Dockerfile.vanilla,docker-entrypoint.sh,patches/}
  tests/           # shared pytest functional tests (13 tests, psycopg2)
  upstream-tests/  # pg_regress runner (Class A — external server over TCP)
```

Version dirs are named after the postgres support branch (= major version), per the
version-dir naming rule in `../README.md`.

## Quick Reference

From the repository root:

```bash
make -C images/postgresql/18 build test           # build + functional (hardened)
make -C images/postgresql/18 test-vanilla         # same suite vs official PGDG image
make -C images/postgresql/18 upstream-test-quick  # pg_regress core subset (28 tests)
make -C images/postgresql/18 upstream-test        # full parallel_schedule
make -C images/postgresql/18 compare              # trivy hardened vs vanilla
```

## Upstream suite (Class A — external)

`upstream-tests/run.sh` builds pg_regress + the regression suite from the identical
patch release (expected files are version-exact), starts the image under test with
`POSTGRES_INITDB_ARGS=--no-locale` and `-c timezone=UTC`, and runs over TCP
(`--host`, never the unix socket) as superuser `postgres` — the four documented
pg_regress-in-Docker gotchas (locale, TZ, TCP, superuser) are all pinned.

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

- **Build provenance:** official debian images install PGDG apt packages; we compile
  from the source tarball (docker-library's alpine flag set, adapted).
- **JIT:** built without `--with-llvm` — `SHOW jit` exists but no JIT provider is
  shipped (PGDG also packages JIT separately). No functional test covers JIT.
- **Non-root-only model:** official starts as root and drops via gosu (exec `id -u`
  returns 0 there); ours is USER 10001 throughout. Tests therefore check
  `/proc/1/status` Uid (postgres never runs as root on either variant).
  Named volumes only; bind mounts require host-side chown to 10001.
- **No /docker-entrypoint-initdb.d hooks** — POSTGRES_PASSWORD/POSTGRES_DB/
  POSTGRES_INITDB_ARGS are honored; init hook scripts are not.
- **POSTGRES_USER is not supported** — the superuser is always `postgres`; a value set
  in POSTGRES_USER is ignored without a message. No functional test covers it.
- **POSTGRES_HOST_AUTH_METHOD** — only `trust` is recognised; any other value (for
  example `md5`) gives `scram-sha-256` host auth.
- **A first argument starting with `-`** — the official entrypoint runs
  `docker run postgres:17 -c shared_buffers=256MB` as `postgres -c …`; ours does not
  add `postgres`, so that command skips first-run init and the final `exec` fails.
  Pass the server name first: `docker run <image> postgres -c shared_buffers=256MB`
  (the form the tests use).
- **uid:** 10001 (SafeContainers) vs 999 (official).

## Results — 2026-07-04 (initial onboarding)

- Functional: 13/13 PASS on all six variants (18.4/17.10/16.14 × hardened/vanilla).
- Trivy 0.50.0 HIGH/CRITICAL: 18.4 hardened 17 vs vanilla 33 (-48%); 17.10 hardened 12 vs
  33 (-64%); 16.14 hardened 12 vs 33 (-64%). Wins across the board vs the PGDG
  debian officials (18-hardened carries +5 from libcurl/liburing runtime deps).
- Sizes: hardened 156-162MB vs vanilla 451-456MB (-65%).
- pg_regress quick (28 tests: core types, DDL/DML, joins, aggregates, constraints,
  transactions, triggers + their dependency tests): **All 28 passed** on 18.4, 17.10
  and 16.14 hardened, running externally against the shipped container over TCP.
