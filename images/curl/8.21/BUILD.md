# Build Recipe: curl 8.21.0 (hardened)

- Source: https://curl.se/download/curl-8.21.0.tar.xz (official release tarball)
- Source SHA256: `aa1b66a70eace83dc624508745646c08ae561de512ab403adffb93ac87fc72e6`
  (computed 2026-07-04 from curl.se download; verified in-Dockerfile via `sha256sum -c`)
- Git tag cross-check: `curl-8_21_0` → commit `68720b4837284335b2d63cb358f8f6ce65f5bc55`
  (peeled `refs/tags/curl-8_21_0^{}`, verified with `git ls-remote`)
- Version lookup: `git ls-remote --tags --refs https://github.com/curl/curl.git 'curl-8_21_*' | sed 's#.*refs/tags/curl-##; s#_#.#g' | grep -Ex '8\.21\.[0-9]+' | sort -V | tail -1`
  (prints the newest 8.21.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12 (bookworm default), GNU make; release tarball ships a
  preconfigured `./configure` (no autoreconf needed — that is only required
  for git-tree builds)
- Configure flags (origin: github.com/curl/curl-container branch `v8.21.0`,
  Makefile `build_opts` — the recipe that builds the official curlimages/curl):
  `./configure --disable-dependency-tracking --disable-ldap --enable-ipv6
   --enable-unix-sockets --with-openssl --with-libssh2 --with-nghttp2
   --with-gssapi --with-ca-bundle=/etc/ssl/certs/ca-certificates.crt
   --with-ca-path=/etc/ssl/certs`
  - dropped vs official alpine build: `--enable-static` (only adds `libcurl.a`
    to their dev image; curl-container's own debian variant omits it too)
  - added: the two CA-path flags — debian-runtime adaptation (the official
    image instead ships a downloaded Mozilla bundle at `/cacert.pem` +
    `CURL_CA_BUNDLE` env). `--disable-dependency-tracking` is from their
    `create_dev_image.sh`.
  - brotli/zstd/libpsl/libidn2/zlib enabled via autodetection of installed
    -dev packages, exactly as the official alpine build does
- Build deps: gcc, libc6-dev, make, perl, pkg-config, xz-utils, libssl-dev,
  libssh2-1-dev, libnghttp2-dev, zlib1g-dev, libbrotli-dev, libzstd-dev,
  libpsl-dev, libidn2-dev, libkrb5-dev
- Runtime deps: ca-certificates, libssl3, libssh2-1, libnghttp2-14, zlib1g,
  libbrotli1, libzstd1, libpsl5, libidn2-0, libgssapi-krb5-2
- Shipped artifacts: `/usr/local/bin/curl`, `/usr/local/lib/libcurl.so.4*`
  (+ `ldconfig`); headers/dev symlinks not shipped (CLI image)
- Feature-parity gate (in-Dockerfile, runtime stage — in the builder the fresh
  binary resolves libcurl.so.4 to the distro libcurl, so builder-stage `-V`
  lies): tool and libcurl version == 8.21.0; `curl -V` must list SSL HTTP2
  libz brotli zstd IDN IPv6 UnixSockets PSL GSS-API Kerberos SPNEGO alt-svc
  HSTS threadsafe + sftp protocol (mirrors official curlimages/curl; NTLM is
  absent from both — upstream dropped it from default builds)
- User: curl_user/curl_group (official names), uid/gid 10001 (SafeContainers
  convention; official uses uid 100)
- Non-daemon deltas: no EXPOSE / HEALTHCHECK / CMD; `ENTRYPOINT ["curl"]`
  (official wraps via /entrypoint.sh — see ../TESTING.md deltas)
- Patches: none
- Build command:
  `docker build --build-arg VERSION=8.21.0 -t localhost/safecontainers/curl:8.21.0-hardened image/`
- Vanilla baseline: curlimages/curl:8.21.0 (published; no version lag)
- Test evidence: see ../TESTING.md "Results log"
