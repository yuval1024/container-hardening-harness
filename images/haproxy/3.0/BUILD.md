# Build Recipe: HAProxy 3.0.7 (hardened)

- Source: https://www.haproxy.org/download/3.0/src/haproxy-3.0.7.tar.gz
- Source SHA256: `5c5c6b66645278435a89cd6e2a0d39f8e7d2546212d847bd0d236511ff996f11`
  (verified in-Dockerfile via `sha256sum -c`; the build fails on a mismatch. The
  value equals the `haproxy-3.0.7.tar.gz.sha256` file that haproxy.org publishes
  next to the tarball and the hash of the tarball itself, both fetched on 2026-12-08.)
- Version lookup: `git ls-remote --tags --refs https://git.haproxy.org/git/haproxy-3.0.git 'v3.0.*' | sed 's#.*refs/tags/v##' | grep -Ex '3\.0\.[0-9]+' | sort -V | tail -1`
  (prints the newest 3.0.x release tag as a version number)
- Builder image: debian:bookworm (tag; not digest-pinned)
- Runtime image: debian:bookworm-slim (tag; not digest-pinned)
- Toolchain: gcc 12.2.0, GNU make (from `haproxy -vv` of the image built on
  2026-12-08: "Built with gcc compiler version 12.2.0", OpenSSL 3.0.22, Lua 5.4.4,
  PCRE2 10.42, zlib 1.2.13 — the bookworm packages)
- Build deps: build-essential curl ca-certificates libssl-dev libpcre2-dev zlib1g-dev
  liblua5.4-dev libcap2-bin (`setcap`/`getcap`, builder only)
- Build flags (origin: this Dockerfile; upstream's Makefile supplies the compiler
  flags — `haproxy -vv` reports `CFLAGS = -O2 -g -fwrapv`, no flags are added):
  `make -j$(nproc) TARGET=linux-glibc USE_OPENSSL=1 USE_PCRE2=1 USE_ZLIB=1 USE_LUA=1
   USE_THREAD=1 LUA_LIB_NAME=lua5.4 LUA_INC=/usr/include/lua5.4`
  then `make install DESTDIR=/install PREFIX=/usr/local`
- File capability: `setcap cap_net_bind_service=+ep /install/usr/local/sbin/haproxy`
  in the builder (the `make install DESTDIR=/install` staging path). The `security.capability` xattr survives `COPY --from`; the runtime stage
  checks it with the builder's `getcap` (bind-mounted for that one `RUN`, not shipped).
- Runtime packages (the complete `apt-get install` list of the runtime stage; each
  one is a library the binary links against, per `ldd /usr/local/sbin/haproxy` in
  the final image): `libssl3` (libssl.so.3, libcrypto.so.3), `libpcre2-8-0`
  (libpcre2-8.so.0), `zlib1g` (libz.so.1), `liblua5.4-0` (liblua5.4.so.0). libc,
  libm and libcrypt come with the base image. There is no `curl`: the HEALTHCHECK
  uses bash's `/dev/tcp` (package counts: ../TESTING.md, Results — 2026-12-08).
- Shipped from the builder: `/usr/local/sbin/haproxy` only
- Config: `image/haproxy.cfg` → `/usr/local/etc/haproxy/haproxy.cfg` (HTTP frontend
  on :80 forwarding to `127.0.0.1:8080`, stats frontend on :8404 with `/stats` and
  the `/healthz` monitor URI)
- User: `haproxy` (uid/gid 10001), `USER 10001:10001`. The master and the worker
  both run as uid 10001; nothing runs as root. Ports 80/443 are bound through the
  file capability, or through the runtime's unprivileged-port setting where that is
  0 (Docker's default). The default config has no `user`/`group` lines in `global`,
  and a replacement config should not add them. `/var/lib/haproxy` and
  `/var/run/haproxy` are owned by that user.
- Runtime settings: `EXPOSE 80 443 8404`, `STOPSIGNAL SIGUSR1`,
  a HEALTHCHECK that needs no extra package (bash opens `/dev/tcp/127.0.0.1/8404`,
  sends `GET /healthz` and requires status 200), `ENTRYPOINT ["haproxy"]`,
  `CMD ["-W", "-db", "-f", "/usr/local/etc/haproxy/haproxy.cfg"]`.
  With `--cap-drop ALL` the container does not start unless `NET_BIND_SERVICE` is
  added back (see ../TESTING.md, "Running as non-root").
- Patches: none (`image/patches/` is empty; any `*.patch` placed there is applied
  with `patch -p1` before the build)
- Build command (`make build`):
  `docker build --build-arg VERSION=3.0.7 -t localhost/safecontainers/haproxy:3.0.7-hardened image/`
  Building another patch version also needs `--build-arg SHA256=<its sha256>`.
- Known deltas vs the official image: not inspected for 3.0. The official
  `haproxy:3.0.7` image was not compared for this receipt; the deltas are inferred
  from `../3.2/BUILD.md`, because this Dockerfile differs from `../3.2/` only in the
  version, the checksum and comments. From `haproxy -vv` of our 3.0.7 image: options
  `USE_THREAD=1 USE_OPENSSL=1 USE_LUA=1 USE_ZLIB=1 USE_PCRE2=1`, feature list
  `-PROMEX -PCRE2_JIT -QUIC +ZLIB -SLZ`.
- Vanilla baseline: `haproxy:3.0.7` (`image/Dockerfile.vanilla`)
- Upstream tests (Class A): `../upstream-tests/run.sh` extracts the shipped binary
  and runs the reg-tests of the matching haproxy tag with VTest2 at a pinned commit
  (see `../upstream-tests/Dockerfile.test`).
- Evidence (2026-12-08, image built from this Dockerfile under a scratch tag):
  the build succeeded with `haproxy.tar.gz: OK` from the in-build checksum step and
  with the in-build `getcap` and `ldd` checks; `make test` → 18 passed; full
  reg-tests suite → 205 passed / 1 skipped / 3 failed, all three on the
  runner's expected-failure list; health status `healthy`;
  `docker top` shows uid 10001 only; `dpkg-query` finds no curl, libcurl, libkrb5 or
  libgssapi package. Details and the capability matrix: ../TESTING.md
