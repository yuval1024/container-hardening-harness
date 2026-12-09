# Memcached Testing Guide

Tests are shared across all memcached versions. Each version dir has its own
Makefile pointing at the shared `tests/` and `upstream-tests/`.

## Directory Layout

```
images/memcached/
  1.6.43/          # VERSION=1.6.43
    Makefile       # VERSION=1.6.43, VANILLA_VERSION=1.6.42 (see delta below)
    BUILD.md       # exact reproducible build recipe
    image/         # Dockerfile, Dockerfile.vanilla, patches/
  1.6.31/          # older 1.6.x release
    Makefile       # VERSION=1.6.31
    BUILD.md
    image/
  tests/           # shared pytest functional tests (20 tests, dependency-free text protocol)
  upstream-tests/  # official t/*.t Perl suite runner (Class A — embedded)
```

Both supported versions share the 1.6 branch, so version dirs use full patch
versions (version-dir naming rule in `../README.md`).

## Quick Reference

From the repository root:

```bash
make -C images/memcached/1.6.43 build test           # build + functional tests (hardened)
make -C images/memcached/1.6.43 test-vanilla         # same suite against official image
make -C images/memcached/1.6.43 upstream-test        # full official t/*.t suite
make -C images/memcached/1.6.43 upstream-test-quick  # 6 core test files
make -C images/memcached/1.6.43 compare              # trivy hardened vs vanilla
```

## Known deltas vs the official image (sanctioned vanilla-parity exceptions)

- **Vanilla version:** the 1.6.43 dir pins `VANILLA_VERSION=1.6.42`, because Docker Hub
  had not published `memcached:1.6.43` on 2026-07-04. On 2026-12-09 `memcached:1.6.43`
  is on Docker Hub (`docker manifest inspect`), but the pin and the recorded comparison
  (`data/cve-compare-2026-12-09/`) still use 1.6.42. The functional suite's version
  assertion parses the version from the image tag under test, so it passes on both.
- **User:** official runs as uid 11211 (`memcache`), we use the SafeContainers
  convention uid 10001. Tests assert "non-root", not a specific uid.
- **Base:** ours is debian bookworm-slim for both versions (SafeContainers convention).
  Official `memcached:1.6.42` is Debian 13 (trixie); official `memcached:1.6.31` is
  Debian 12.7 (`vanilla_os` in `data/cve-compare-2026-12-09/results.json`). Build flags
  are identical (docker-library flags).
- **Entrypoint:** both images run as the non-root `memcache` user. The official image
  starts `docker-entrypoint.sh`, which prepends `memcached` when the first argument
  starts with `-`; ours has no entrypoint script (`ENTRYPOINT ["memcached"]`), so
  arguments go to memcached directly.

## Upstream suite (Class A — embedded)

`upstream-tests/Dockerfile.test` builds the matching source tree, then symlinks the
shipped hardened binary over both `./memcached` and `./memcached-debug` (the harness
spawns `memcached-debug`). Tests requiring a real `-DMEMCACHED_DEBUG` build are
skipped — the list lives in `upstream-tests/entrypoint.sh` (`SKIP_TESTS`) and is the
authoritative skip list. The official docker-library image runs this same suite
inline during its image build (with the same OpenSSL SECLEVEL relaxation for the
suite's small test certs).

The source tree comes from the same SHA256-pinned tarball as the hardened build
(`run.sh` passes the checksum to `Dockerfile.test`, which verifies it).

`--quick` runs six files — `t/getset.t t/incrdecr.t t/touch.t t/flags.t t/cas.t
t/noreply.t` — and is a strict subset of the default run: the entrypoint refuses
a quick file that is on the skip list or missing from the source tree.

## Results — 2026-12-08

`make upstream-test-quick` on 1.6.43-hardened: `memcached.tar.gz: OK` in the
runner build, then Files=6, Tests=38078, Result: PASS. Nothing else was re-run on
this date.

## Results — 2026-07-04 (initial onboarding)

- Functional: 20/20 PASS on all four variants (1.6.43-hardened, 1.6.42-vanilla,
  1.6.31-hardened, 1.6.31-vanilla).
- Upstream t/*.t (shipped binary, Class A-embedded): **All tests successful** —
  103 files / 182,010 subtests PASS on both versions (~101s, prove -j4).
  Skip list (11 files, all debug-build-dependent — mem_move_time clock travel,
  MEMCACHED_DEBUG internals, source-tree lint): see entrypoint.sh SKIP_TESTS.
  Note: upstream's own `make test` only ever tests the memcached-debug binary;
  this runner tests the exact shipped production binary.
- Trivy 0.50.0 HIGH/CRITICAL: 1.6.43-hardened 11 vs 1.6.42-vanilla 10 (official is on
  the newer trixie base — known delta);
  1.6.31-hardened 11 vs 1.6.31-vanilla 35 (**-69%** — the rebuild-on-current-base win).
- Sizes: hardened 85.7MB, vanilla ~85MB.
