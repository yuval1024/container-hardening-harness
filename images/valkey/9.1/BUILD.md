# Build Recipe: valkey 9.1.0 (hardened)

- Source: https://github.com/valkey-io/valkey.git, tag `9.1.0` (no `v` prefix)
- Source pin: commit `c9e8005e9d0ec817e26c7db318861cb821409249` — valkey release
  tags are lightweight, so the tag hash is the commit hash (asserted in-Dockerfile
  via `git rev-parse HEAD`). Official tarball equivalent:
  https://github.com/valkey-io/valkey/archive/refs/tags/9.1.0.tar.gz
  SHA256 `7789fe1df257774457bafb4c1d56c9f7020c3879a7f5b4234af9030b2bd82dfd`
  (from valkey-io/valkey-container versions.json, "9.1" entry).
- Version lookup: `git ls-remote --tags --refs https://github.com/valkey-io/valkey.git '9.1.*' | sed 's#.*refs/tags/##' | grep -Ex '9\.1\.[0-9]+' | sort -V | tail -1`
  (prints the newest 9.1.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12 / g++ 12 (bookworm default), GNU make. g++ is required
  because USE_FAST_FLOAT=yes compiles the vendored C++ fast_float library.
- Build flags (origin: valkey-io/valkey-container Dockerfile.template, debian
  variant, version >= 8.1 — do not modify):
  `BUILD_TLS=yes USE_FAST_FLOAT=yes USE_SYSTEMD=yes make all && make install`
- Official source tweaks replicated verbatim (both grep-guarded in-Dockerfile):
  1. `sed` protected-mode default 1 -> 0 in src/config.c
  2. bundled jemalloc `./configure` gets `--build=<gnuArch> --with-lg-page=12`
     (amd64) `--with-lg-hugepage=21` (Debian jemalloc compatibility)
  3. post-install dedup: valkey-* binaries byte-identical to valkey-server
     become symlinks to it (official does the same; valkey-cli and
     valkey-benchmark remain separate binaries; redis-* compat symlinks are
     installed by `make install` default USE_REDIS_SYMLINKS=yes, same as official)
- Build deps: ca-certificates, dpkg-dev, g++, gcc, git, libc6-dev, libssl-dev,
  libsystemd-dev, make
- Runtime deps: libssl3 (BUILD_TLS), libsystemd0 (USE_SYSTEMD link), tzdata
  (official parity, docker-library/redis#138)
- User: valkey (uid/gid 10001, SafeContainers convention; official image creates
  uid 999 and starts as root, dropping via setpriv in docker-entrypoint.sh)
- Data directories: `/data` and `/run/valkey` owned by valkey, mode 1777, the same as
  valkey-container's Dockerfile.template (commit `7d9c94ba8f16a456fa8b614343926065259d7f45`),
  so a `--user` override can write to them. No `VOLUME` is declared; the template
  declares none either.
- ENTRYPOINT/CMD: `ENTRYPOINT ["docker-entrypoint.sh"]`, `CMD ["valkey-server"]`
  — mirrors the official image shape exactly; the entrypoint
  script is a verbatim copy of valkey-container's.
- Patches: none
- Build command:
  `docker build --build-arg VERSION=9.1.0 --build-arg EXPECTED_COMMIT=c9e8005e9d0ec817e26c7db318861cb821409249 -t localhost/safecontainers/valkey:9.1.0-hardened image/`
- Known deltas vs official image: base trixie-slim -> bookworm-slim; uid
  999 -> 10001 with `USER valkey` (server never starts as root); HEALTHCHECK
  added (official has none); built from git tag clone instead of release
  tarball (identical tree, pinned by commit assert).
- Test evidence: 2026-07-04 — see ../TESTING.md (functional 23/23 hardened and
  vanilla, upstream TCL quick subset green).
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
- Third-party file: `image/docker-entrypoint.sh` is the entrypoint of
  valkey-io/valkey-container (BSD-3-Clause) with only its header changed; see the file header and the root `NOTICE`.
