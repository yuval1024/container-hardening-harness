# Build Recipe: memcached 1.6.43 (hardened)

- Source: https://memcached.org/files/memcached-1.6.43.tar.gz (released 2026-07-02)
- Source SHA256: `8042ee26e004efa0db41ca4a7c713f759c3280c2f8bee438579f13de1e509435`
  (verified in-Dockerfile via `sha256sum -c`; docker-library versions.json publishes
  SHA1 `37307d13528f355fb282bc8841ca033272e44ac9` for the same tarball)
- Version lookup: `git ls-remote --tags --refs https://github.com/memcached/memcached.git '1.6.*' | sed 's#.*refs/tags/##' | grep -Ex '1\.6\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.6.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12 (bookworm default), GNU make, autotools output shipped in tarball
- Configure flags (origin: docker-library/memcached `1/debian/Dockerfile`, do not modify):
  `./configure --build=$(dpkg-architecture --query DEB_BUILD_GNU_TYPE)
   --enable-extstore --enable-proxy --enable-sasl --enable-sasl-pwdb --enable-tls`
- Build deps: gcc, libc6-dev, libevent-dev, libsasl2-dev, libssl-dev, make, perl, dpkg-dev
- Runtime deps: libevent-2.1-7, libssl3, libsasl2-2, libsasl2-modules
- User: memcache (uid/gid 10001, SafeContainers convention; official image uses 11211)
- Patches: none
- Build command:
  `docker build --build-arg VERSION=1.6.43 -t localhost/safecontainers/memcached:1.6.43-hardened image/`
- Known deltas vs official image: base trixie-slim→bookworm-slim; uid 11211→10001;
  no docker-entrypoint.sh (direct `ENTRYPOINT ["memcached"]`, runs as non-root by
  USER instruction instead of root+setuid drop); official runs `make test` inline
  during the image build — we run the same suite in `../upstream-tests/` against the
  shipped binary instead.
- Vanilla baseline: memcached:1.6.42 (official 1.6.43 unpublished as of 2026-07-04)
- Test evidence: see ../TESTING.md
