# Build Recipe: Redis 7.4.8 (hardened)

- Source: https://github.com/redis/redis.git @ tag `7.4.8`
- Source pin: commit `3c2f227822c358df4b7d4840d0a9b6a5ac1d20c4`
  (verified in-Dockerfile: the build fails if the checked-out tag does not resolve to
  this commit. The tag is lightweight — `git ls-remote` on 2026-12-08 returned this
  hash for `refs/tags/7.4.8` and no peeled `^{}` entry, so tag hash == commit hash.)
- Version lookup: `git ls-remote --tags --refs https://github.com/redis/redis.git '7.4.*' | sed 's#.*refs/tags/##' | grep -Ex '7\.4\.[0-9]+' | sort -V | tail -1`
  (prints the newest 7.4.x release tag as a version number)
- Builder image: debian:bookworm (tag; not digest-pinned)
- Runtime image: debian:bookworm-slim (tag; not digest-pinned)
- Toolchain: gcc and GNU make from bookworm's `build-essential`; jemalloc 5.3.0 from
  the source tree's `deps/` (`redis-server --version` of the image built on
  2026-12-08: `v=7.4.8 sha=3c2f2278:0 malloc=jemalloc-5.3.0 bits=64`)
- Build deps: git build-essential libssl-dev pkg-config ca-certificates
- Build flags (origin: this Dockerfile; upstream's Makefile defaults plus TLS, no
  compiler flags added):
  `make -j$(nproc) BUILD_TLS=yes all && make PREFIX=/install install`
- Runtime deps: libssl3
- Shipped from the builder: `/usr/local/bin/` with `redis-server`, `redis-cli`,
  `redis-benchmark` and the `redis-sentinel`, `redis-check-aof`, `redis-check-rdb`
  symlinks to `redis-server`. No `redis.conf` is shipped.
- User: `redis` (uid/gid 10001), `USER redis:redis`; `/data` (the `VOLUME` and
  working directory) and `/var/run/redis` are owned by that user
- Runtime settings: `EXPOSE 6379`, `HEALTHCHECK redis-cli ping`,
  `ENTRYPOINT ["redis-server"]`, `CMD ["--protected-mode", "no"]`
- Patches: none (`image/patches/` is empty; any `*.patch` placed there is applied
  with `git apply` before the build)
- Build command (`make build`):
  `docker build --build-arg VERSION=7.4.8 -t localhost/safecontainers/redis:7.4.8-hardened image/`
  Building another patch version also needs `--build-arg COMMIT=<its tag commit>`.
- Known deltas vs the official image: the official `redis:7.4.8` image was not
  inspected for this receipt. From this Dockerfile itself: there is no
  `docker-entrypoint.sh` (direct `ENTRYPOINT ["redis-server"]`), the process runs as
  uid 10001 from the start through the `USER` instruction, protected mode is turned
  off by the default `CMD`, and the image defines a HEALTHCHECK.
- Vanilla baseline: `redis:7.4.8` (`image/Dockerfile.vanilla`)
- Upstream tests (Class A): `../upstream-tests/run.sh` clones the Redis source at the
  matching version tag, links the shipped binaries into it and runs the official
  TCL suite, which starts its own servers.
- Evidence (2026-12-08, image built from this Dockerfile under a scratch tag):
  the build succeeded past the in-build commit check; a build with a deliberately
  wrong `COMMIT` failed with `FATAL: tag 7.4.8 resolved to 3c2f2278…, expected
  0000…`; `make test` → 20 passed; `make upstream-test-quick` (11 unit suites) →
  "All tests passed without errors!" with 1136 `[ok]` lines. Earlier results:
  ../TESTING.md
