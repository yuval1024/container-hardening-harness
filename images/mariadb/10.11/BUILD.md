# Build Recipe: MariaDB 10.11.18 (hardened)

- Source: https://archive.mariadb.org/mariadb-10.11.18/source/mariadb-10.11.18.tar.gz
  (official release tarball — vendors the git submodules, so no
  `--recurse-submodules` clone is needed)
- Source SHA256: `a46852c68075be7c31c7b33fee233c5b5a00c8c28117f5204d124e4f2fd56fa8`
  (computed from the downloaded tarball at onboarding, 2026-07-04; verified
  in-Dockerfile via `sha256sum -c`)
- Git tag: `mariadb-10.11.18`, peeled commit
  `197f92bee02d8e836f529f37625be69b83e7acbd`
  (via `git ls-remote https://github.com/MariaDB/server.git 'refs/tags/mariadb-10.11.18^{}'` —
  the peeled form of an annotated tag; recorded for provenance, the tarball is the pinned
  build artifact)
- Version lookup: `git ls-remote --tags --refs https://github.com/MariaDB/server.git 'mariadb-10.11.*' | sed 's#.*refs/tags/mariadb-##' | grep -Ex '10\.11\.[0-9]+' | sort -V | tail -1`
  (prints the newest 10.11.x release tag as a version number)
- Builder image: debian:bookworm
- Runtime image: debian:bookworm-slim
- Toolchain: gcc 12.2, cmake 3.25, bison (bookworm defaults)
- Builder deps (discovered via configure trial on bookworm, all demanded or
  consumed by cmake feature detection): bison build-essential ca-certificates
  cmake curl libaio-dev libgnutls28-dev libjemalloc-dev libncurses-dev
  libpcre2-dev libssl-dev liburing-dev pkg-config zlib1g-dev
- Configure/build flags (origin: this repo's server-only cmake config; the official
  Docker image installs MariaDB apt packages — it contains no build flags):
  `cmake . -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_INSTALL_PREFIX=/opt/mariadb
   -DWITH_EMBEDDED_SERVER=OFF -DWITH_UNIT_TESTS=OFF -DWITH_WSREP=OFF
   -DPLUGIN_ROCKSDB=no -DPLUGIN_MROONGA=no -DPLUGIN_COLUMNSTORE=no -DPLUGIN_S3=no
   -DPLUGIN_CONNECT=no -DWITH_SSL=system`
  then `make -j$(nproc) && make install DESTDIR=/install`
- Post-install: binaries/libs stripped of debug sections once in /install (so the
  runtime image and the `install-tree` stage used by the mtr runner ship
  byte-identical bits); runtime tree excludes the test suite (`mysql-test/`, renamed
  `mariadb-test/` in 11.x — exclude both names) and `sql-bench/` (Perl
  benchmark scripts the server never runs), `include/`, `man/`, static libs and
  pkgconfig (dev-only)
- In-Dockerfile assertions: tarball SHA256; `mariadbd --version` contains
  `Ver 10.11.18-MariaDB`
- Runtime deps: libaio1 libncurses6 libpcre2-8-0 libpcre2-posix3 libssl3 libstdc++6
  liburing2 zlib1g; `/opt/mariadb/lib` registered via ld.so.conf.d + ldconfig
  (shipped libs need ldconfig or a correct rpath)
- User: mysql (uid/gid 10001); non-root-only model — /var/lib/mysql and
  /run/mysqld chowned in-image, no root+gosu step-down
- Entrypoint: `image/docker-entrypoint.sh` — first-run `mariadb-install-db`
  (--auth-root-authentication-method=normal --skip-test-db), socket-only temp
  server sets root password and creates root@'%'; honors MARIADB_ROOT_PASSWORD
  (required unless MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1) and MARIADB_DATABASE
- Config: `/etc/mysql/my.cnf` (datadir=/var/lib/mysql, bind-address=0.0.0.0,
  socket=/run/mysqld/mysqld.sock, `!includedir /etc/mysql/conf.d/`) — the
  compiled-in default search path includes /etc/mysql/my.cnf
- Patches: none
- Build command:
  `docker build -t localhost/safecontainers/mariadb:10.11.18-hardened image/`
- Known deltas vs official image (sanctioned; see ../TESTING.md): no gosu
  step-down (uid 10001 vs 999); no /docker-entrypoint-initdb.d hooks; no
  MARIADB_USER/MARIADB_PASSWORD/MARIADB_RANDOM_ROOT_PASSWORD/MARIADB_AUTO_UPGRADE;
  no timezone-table load; datadir fixed at /var/lib/mysql; galera/wsrep and
  RocksDB/Mroonga/ColumnStore/S3/CONNECT engines not shipped
- Vanilla baseline: mariadb:10.11.18 (Ubuntu-based official image)
- Test evidence: see ../TESTING.md (functional 14 tests hardened+vanilla, mtr
  quick subset)
- Scan results: [wiki/results.md](../../../wiki/results.md) (Trivy 0.77.0, 2026-12-09).
