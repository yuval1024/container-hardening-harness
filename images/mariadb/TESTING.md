# MariaDB Testing Guide

Tests are shared across versions; each version dir's Makefile targets them.

## Directory Layout

```
images/mariadb/
  11.8/            # newest LTS branch (VERSION=11.8.8)
  11.4/            # LTS (VERSION=11.4.12)
  10.11/           # LTS (VERSION=10.11.18)
    Makefile, BUILD.md, image/{Dockerfile,Dockerfile.vanilla,docker-entrypoint.sh,my.cnf,patches/}
  tests/           # shared pytest functional tests (14 tests, PyMySQL from host)
  upstream-tests/  # mysql-test-run.pl (mtr) runner (Class A — shipped install tree)
  TESTING.md
```

Version dirs are named after the upstream support branch (11.8 / 11.4 / 10.11),
per the version-dir naming rule in `../README.md`. All three branches are LTS; Docker Hub
publishes all three exact versions (no VANILLA_VERSION lag var needed).

## Quick Reference

From the repository root:

```bash
make -C images/mariadb/11.8 build test           # build + functional (hardened)
make -C images/mariadb/11.8 test-vanilla         # same 14 tests vs official image
make -C images/mariadb/11.8 upstream-test-quick  # mtr: first 200 main-suite tests
make -C images/mariadb/11.8 upstream-test        # mtr: full --suite=main (on-demand, ~1h)
make -C images/mariadb/11.8 compare              # trivy hardened vs vanilla + sizes
```

## Functional tests (layer 2)

14 tests in `tests/test_mariadb_deep.py`, all passing on both hardened and
vanilla (vanilla is ground truth): version-matches-tag, root login, wrong
password rejected (1045), CRUD roundtrip, transaction rollback, utf8mb4
roundtrip, MARIADB_DATABASE env, drop-in config via /etc/mysql/conf.d mount
(max_connections=142), option-only command override (--max-connections=143),
pid-1-not-root, unauthenticated healthcheck ping, persistence across container
re-create on a named volume at /var/lib/mysql, SIGTERM clean shutdown (exit 0),
no InnoDB crash recovery after restart.

Client decision: PyMySQL was not installed on the
host at onboarding; it was installed (`pip install pymysql`, pure-python) and
the suite talks TCP from the host like the postgresql suite. The only
exec_run-based checks are the healthcheck probe and /proc/1 uid.

## Upstream suite (layer 1 — Class A, mtr on the shipped install tree)

The hardened Dockerfile exposes an `install-tree` stage (FROM scratch) carrying
the FULL DESTDIR install *including* the test suite dir (`mysql-test/`; renamed
`mariadb-test/` in 11.x), which the runtime image deliberately excludes as CVE
surface. `upstream-tests/run.sh <image> <version> [--quick]`:

1. cross-checks the image under test reports `Ver <version>-MariaDB`;
2. builds the `install-tree` stage from the same version dir (identical pinned
   tarball; layer-cache shared with the runtime image — binaries are stripped
   once in /install, so runner and runtime bits are byte-identical);
3. overlays the tree into a debian:bookworm + perl runner (non-root user `mtr`);
4. runs `mysql-test-run.pl --force --max-test-fail=0 --parallel=8 --mem`
   (bounded parallelism; `--shm-size=8g`; wrapped in `timeout`:
   quick 1800s, full 10800s).

Quick mode = first 200 main-suite tests in sorted order (deterministic).
Full mode = entire `--suite=main`, on-demand.

### Skip/fail budget (sanctioned)

(none — populate `SKIP_RE` in `upstream-tests/entrypoint.sh` and
document each entry here with a reason)

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

- **Build provenance:** official images install MariaDB apt packages on Ubuntu;
  we compile the release source tarball on debian:bookworm (server-only cmake
  config — no galera/wsrep, no RocksDB/Mroonga/ColumnStore/S3/CONNECT
  engines, no embedded server). Core engines (InnoDB, Aria, MyISAM, sequence,
  partition, FederatedX, Spider, blackhole, archive) are shipped.
- **Non-root-only model:** official starts as root and drops via gosu (pid 1
  ends up uid 999); ours is USER 10001 throughout. Tests check `/proc/1/status`
  uid != 0, true on both. Named volumes only; bind mounts require host-side
  chown to 10001.
- **Entrypoint scope:** MARIADB_ROOT_PASSWORD (required unless
  MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1) and MARIADB_DATABASE are honored;
  root@'%' is created (as official does by default). Not implemented:
  /docker-entrypoint-initdb.d hooks, MARIADB_USER/MARIADB_PASSWORD,
  MARIADB_RANDOM_ROOT_PASSWORD, MARIADB_ROOT_HOST, MARIADB_AUTO_UPGRADE,
  timezone-table load, healthcheck.sh helper. Datadir fixed at /var/lib/mysql.
- **uid:** 10001 (SafeContainers) vs 999 (official).
- **HEALTHCHECK:** we define one (unauthenticated `mariadb-admin ping`, which
  exits 0 whenever the server answers — verified on the official image); the
  official image defines none by default.

## Results log

(appended per run)

## Results — 2026-12-08 (entrypoint helper rewritten)

The option check at the top of `image/docker-entrypoint.sh` and its help/version
detection (`is_info_only`) were rewritten; behaviour is intended to be unchanged.
11.8.8-hardened was rebuilt from the current Dockerfile:

- Functional: 14 passed.
- `docker run --rm <image> --version` prints
  `mariadbd  Ver 11.8.8-MariaDB for Linux on x86_64 (Source distribution)` and
  exits 0; `--help` prints the help text and exits 0. Neither run initializes a
  data directory or asks for `MARIADB_ROOT_PASSWORD`.
- Not re-run on this date: 11.4 and 10.11 (same entrypoint file), vanilla, the
  upstream suite, Trivy.

## Results — 2026-07-04 (initial onboarding)

- Functional: 14/14 PASS on all six variants (11.8.8/11.4.12/10.11.18 ×
  hardened/vanilla), zero sanctioned skips needed.
- mtr quick (first 200 main tests, `--parallel=8 --mem`, ~1 min wall each):
  - 11.8.8: **178 pass / 0 fail**, 31 skipped (16 by the test itself)
  - 11.4.12: **178 pass / 0 fail**, 31 skipped (16 by the test itself)
  - 10.11.18: **178 pass / 0 fail**, 29 skipped (14 by the test itself)
  All skips are mtr's own feature-gated auto-skips, expected for a release
  (non-debug) server-only build: "Requires debug build" (12), "debug_sync is
  not available" (5), "Need windows" (4), "Need udf example" (3), "requires
  patch executable" (2), embedded server, view-protocol, --with-max-indexes=128,
  utf8 command line, zh_CN.gbk locale (1 each). The skip/fail budget is unused —
  `SKIP_RE` in upstream-tests/entrypoint.sh is empty.
- Trivy 0.50.0 HIGH/CRITICAL:
  | image | hardened | vanilla |
  |---|---|---|
  | 11.8.8 | 12 (H9/C3) | 0 |
  | 11.4.12 | 12 (H9/C3) | 0 |
  | 10.11.18 | 12 (H9/C3) | 0 |
  All 12 hardened findings are debian bookworm-slim BASE packages (gzip,
  libacl1, libncurses6, perl-base, zlib1g, …) in fix_deferred / will_not_fix /
  affected state — zero findings in MariaDB itself or the shipped /opt/mariadb
  tree. The official images sit on ubuntu:noble, which scanned 0 H/C on that date.
  Same pattern as memcached/nats/caddy: the bookworm-slim will_not_fix backlog
  loses the compare against officials on fresher bases — more evidence for
  moving the runtime base.
- Sizes: hardened 324/317/316 MB vs vanilla 336/334/326 MB.
