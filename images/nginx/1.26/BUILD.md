# Build Recipe: nginx 1.26.3 (hardened)

- Source: https://nginx.org/download/nginx-1.26.3.tar.gz
- Source SHA256: `69ee2b237744036e61d24b836668aad3040dda461fe6f570f1787eab570c75aa`
  (verified in-Dockerfile via `sha256sum -c`; the build fails on a mismatch).
  nginx.org publishes detached PGP signatures, not checksums: the hash was computed
  on 2026-12-08 from a tarball whose `nginx-1.26.3.tar.gz.asc` gave a good signature
  from key `D6786CE303D9A9022998DC6CC8464D549AF75C0A` (one of the keys published
  at https://nginx.org/keys/). The Dockerfile checks the SHA256 only, not the
  signature.
- Version lookup: `git ls-remote --tags --refs https://github.com/nginx/nginx.git 'release-1.26.*' | sed 's#.*refs/tags/release-##' | grep -Ex '1\.26\.[0-9]+' | sort -V | tail -1`
  (prints the newest 1.26.x release tag as a version number)
- Builder image: debian:bookworm (tag; not digest-pinned)
- Runtime image: debian:bookworm-slim (tag; not digest-pinned)
- Toolchain: gcc 12.2.0 (Debian 12.2.0-14+deb12u1), GNU make; linked against the
  bookworm OpenSSL 3.0, PCRE2 and zlib packages (from `nginx -V` of the image built
  on 2026-12-08: "built by gcc 12.2.0", "built with OpenSSL 3.0.22")
- Build deps: build-essential curl ca-certificates libpcre2-dev zlib1g-dev libssl-dev
  libgeoip-dev libcap2-bin (libgeoip-dev is installed in the builder, but no GeoIP
  module is configured; libcap2-bin provides `setcap`/`getcap` for the builder only)
- Configure flags (origin: this Dockerfile; the path layout, user/group and module
  list follow the nginx.org Debian package — see "Known deltas" for the differences):
  `--prefix=/etc/nginx --sbin-path=/usr/sbin/nginx --modules-path=/usr/lib/nginx/modules
   --conf-path=/etc/nginx/nginx.conf --error-log-path=/var/log/nginx/error.log
   --http-log-path=/var/log/nginx/access.log --pid-path=/var/run/nginx.pid
   --lock-path=/var/run/nginx.lock
   --http-client-body-temp-path=/var/cache/nginx/client_temp
   --http-proxy-temp-path=/var/cache/nginx/proxy_temp
   --http-fastcgi-temp-path=/var/cache/nginx/fastcgi_temp
   --http-uwsgi-temp-path=/var/cache/nginx/uwsgi_temp
   --http-scgi-temp-path=/var/cache/nginx/scgi_temp --user=nginx --group=nginx
   --with-http_ssl_module --with-http_v2_module --with-http_realip_module
   --with-http_addition_module --with-http_sub_module --with-http_gunzip_module
   --with-http_gzip_static_module --with-http_random_index_module
   --with-http_secure_link_module --with-http_slice_module
   --with-http_stub_status_module --with-http_auth_request_module
   --with-http_dav_module --with-http_flv_module --with-http_mp4_module --with-mail
   --with-mail_ssl_module --with-stream --with-stream_ssl_module
   --with-stream_ssl_preread_module --with-stream_realip_module --with-pcre
   --with-cc-opt="-O2 -fstack-protector-strong -D_FORTIFY_SOURCE=2 -fPIE -Wformat -Werror=format-security"
   --with-ld-opt="-pie -Wl,-z,relro,-z,now"`
- Build: `make -j$(nproc) && make DESTDIR=/install install`
- File capability: `setcap cap_net_bind_service=+ep /usr/sbin/nginx` in the builder.
  The `security.capability` xattr survives `COPY --from`; the runtime stage checks
  it with the builder's `getcap` (bind-mounted for that one `RUN`, not shipped).
- Runtime packages (the complete `apt-get install` list of the runtime stage; each
  one is a library the binary links against, per `ldd /usr/sbin/nginx` in the final
  image): `libssl3` (libssl.so.3, libcrypto.so.3), `libpcre2-8-0` (libpcre2-8.so.0),
  `zlib1g` (libz.so.1). libc and libcrypt come with the base image. `curl` was
  removed on 2026-12-08: it served only the HEALTHCHECK and pulled in 14 more
  packages (libcurl4, libgssapi-krb5-2, libkrb5-3, libk5crypto3, libkrb5support0,
  libkeyutils1, libldap-2.5-0, libsasl2-2, libsasl2-modules-db, libssh2-1,
  libnghttp2-14, libbrotli1, libpsl5, librtmp1). Installed packages: 104 → 89.
- Shipped from the builder: `/usr/sbin/nginx` and `/etc/nginx/` as written by
  `make install` (stock `nginx.conf`, `mime.types`, `*_params`, and the default
  document root `/etc/nginx/html`). No config file from this repo is copied in.
- User: `nginx` (uid/gid 10001), `USER 10001:10001`. The master process and the
  workers all run as uid 10001; nothing runs as root. Ports 80/443 are bound through
  the file capability, or through the runtime's unprivileged-port setting where that
  is 0 (Docker's default). Writable paths for that user: `/run` (group `nginx`,
  mode 775, for the compile-time pid file `/var/run/nginx.pid`), `/var/cache/nginx`
  (all temp paths) and `/var/log/nginx`.
- Runtime settings: `EXPOSE 80 443`, `STOPSIGNAL SIGQUIT`,
  a HEALTHCHECK that needs no extra package (bash opens `/dev/tcp/127.0.0.1/80`,
  sends `GET /` and accepts a 2xx or 3xx status), access/error logs symlinked to
  `/dev/stdout` / `/dev/stderr`, `ENTRYPOINT ["nginx"]`, `CMD ["-g", "daemon off;"]`.
  With `--cap-drop ALL` the container does not start unless `NET_BIND_SERVICE` is
  added back (see ../TESTING.md, "Running as non-root").
- Patches: none (`image/patches/` is empty; any `*.patch` placed there is applied
  with `patch -p1` before configure)
- Build command (`make build`):
  `docker build --build-arg VERSION=1.26.3 -t localhost/safecontainers/nginx:1.26.3-hardened image/`
  Building another patch version also needs `--build-arg SHA256=<its sha256>`.
- Known deltas vs the official image: this Dockerfile differs from `../1.28/`
  only in the version and the checksum, so the deltas recorded in
  `../1.28/BUILD.md` are expected to apply; the official `nginx:1.26.3` image was
  not inspected for this receipt. From the Dockerfile itself: direct
  `ENTRYPOINT ["nginx"]` with no entrypoint script, the stock `nginx.conf` from the
  source tree, master and workers as uid 10001 with a file capability on the
  binary, no HTTP/3 module.
- Vanilla baseline: `nginx:1.26.3` plus a `curl -f http://localhost/` HEALTHCHECK
  (`image/Dockerfile.vanilla`; the official image ships curl)
- Upstream tests (Class A): `../upstream-tests/run.sh` extracts the shipped binary
  and runs the official `nginx/nginx-tests` Perl suite against it. That repository
  has no release tags; the runner pins it to commit
  `4637eacdafc18bc1e806e4b379dc2da748630b1b` (`NGINX_TESTS_COMMIT` in `run.sh`).
- Evidence (2026-12-08, image built from this Dockerfile under a scratch tag):
  the build succeeded with `nginx.tar.gz: OK` from the in-build checksum step and
  with the in-build `getcap` and `ldd` checks; `make test` → 9 passed;
  `make upstream-test` (483 files, nginx-tests at the pinned commit) →
  341 passed, 136 skipped, 6 failed (listed in ../TESTING.md, exit status 2); health status `healthy`;
  `docker top` shows uid 10001 only; `dpkg-query` finds no curl, libcurl, libkrb5 or
  libgssapi package. Details and the capability matrix: ../TESTING.md
