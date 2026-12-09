# Build Recipe: PostgreSQL 16.14 (hardened)

- Source: https://ftp.postgresql.org/pub/source/v16.14/postgresql-16.14.tar.bz2
- Source SHA256: `f6d077142737920858ce958ccdb75c6ee137a63b5b0853c70693d401ac7e3471`
  (from docker-library/postgres versions.json; verified in-Dockerfile via sha256sum)
- Version lookup: `git ls-remote --tags --refs https://github.com/postgres/postgres.git 'REL_16_*' | sed 's#.*refs/tags/REL_##; s#_#.#g' | grep -Ex '16\.[0-9]+' | sort -V | tail -1`
  (prints the newest 16.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12, bison, flex (bookworm defaults)
- Configure flags (origin: docker-library/postgres `16/alpine3.24/Dockerfile` at commit
  `b488f03fdff3cd049ba6d000ffb33d571c38654b`, compared 2026-12-09 — the debian officials
  install PGDG apt packages; only alpine compiles — adapted to glibc). Upstream flags not
  used here: `--with-llvm`, `--enable-tap-tests`, `--enable-nls`, `--enable-debug`,
  `--with-pam`, `--with-perl`, `--with-python`, `--with-tcl`, `--enable-thread-safety` and the alpine-only
  `--with-includes`/`--with-libraries`. `--with-readline` is configure's default, written out:
  `--enable-option-checking=fatal --build=<gnuArch> --enable-integer-datetimes
   --disable-rpath --with-uuid=e2fs --with-pgport=5432
   --with-system-tzdata=/usr/share/zoneinfo --prefix=/usr/local
   --with-gssapi --with-icu --with-ldap
   --with-libxml --with-libxslt --with-lz4 --with-zstd --with-openssl --with-readline`
  (no libcurl/liburing — 18+ flags)
- Build targets: `make world-bin && make install-world-bin` (server + client + contrib)
- Runtime deps: libgssapi-krb5-2 libicu72 libldap-2.5-0 liblz4-1 libreadline8
  libssl3 libuuid1 libxml2 libxslt1.1 libzstd1 tzdata zlib1g
- User: postgres (uid/gid 10001); non-root-only model — PGDATA
  `/var/lib/postgresql/data` chowned in-image, no root+gosu step-down
- Entrypoint: `image/docker-entrypoint.sh` — first-run initdb with POSTGRES_PASSWORD
  (scram-sha-256 host auth), honors POSTGRES_DB / POSTGRES_INITDB_ARGS /
  POSTGRES_HOST_AUTH_METHOD=trust. Deltas: no /docker-entrypoint-initdb.d hooks, no
  POSTGRES_USER (superuser is always postgres), and a first argument starting with `-`
  is not run as `postgres -c …` (see ../TESTING.md).
- Patches: none
- Build command:
  `docker build --build-arg VERSION=16.14 -t localhost/safecontainers/postgresql:16.14-hardened image/`
- Known deltas vs official image: JIT disabled (no --with-llvm; `SHOW jit` setting
  exists but no provider is shipped); non-root-only volume model (named volumes only;
  bind mounts need host chown to 10001); no initdb.d hook scripts; POSTGRES_USER not
  supported; no `postgres` prepended to a `-c …` first argument; uid 10001 vs 999.
- Vanilla baseline: postgres:16.14 (PGDG apt packages on debian)
- Test evidence: see ../TESTING.md
