# Build Recipe: memcached 1.6.31 (hardened)

- Source: https://memcached.org/files/memcached-1.6.31.tar.gz
- Source SHA256: `20d8d339b8fb1f6c79cee20559dc6ffb5dfee84db9e589f4eb214f6d2c873ef5`
  (computed 2026-07-04 from the downloaded tarball; verified in-Dockerfile)
- Version lookup: `git ls-remote --tags --refs https://github.com/memcached/memcached.git '1.6.*' | sed 's#.*refs/tags/##' | grep -Ex '1\.6\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.6.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12 (bookworm default), GNU make, autotools output shipped in tarball
- Configure flags (origin: docker-library/memcached, identical to 1.6.43 — backported
  unchanged; all flags exist in 1.6.31):
  `./configure --build=$(dpkg-architecture --query DEB_BUILD_GNU_TYPE)
   --enable-extstore --enable-proxy --enable-sasl --enable-sasl-pwdb --enable-tls`
- Build deps: gcc, libc6-dev, libevent-dev, libsasl2-dev, libssl-dev, make, perl, dpkg-dev
- Runtime deps: libevent-2.1-7, libssl3, libsasl2-2, libsasl2-modules
- User: memcache (uid/gid 10001)
- Patches: none
- Build command:
  `docker build --build-arg VERSION=1.6.31 -t localhost/safecontainers/memcached:1.6.31-hardened image/`
- Backport note: this dir is a backport of the 1.6.43 recipe (same flags/deps); only
  VERSION and SHA256 differ. Both supported versions share the 1.6 branch, hence
  full-patch-version dir names (version-dir naming rule in `../../README.md`).
- Vanilla baseline: memcached:1.6.31 (published on Docker Hub)
- Test evidence: see ../TESTING.md
