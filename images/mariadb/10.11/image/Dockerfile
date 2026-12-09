# SafeContainers - MariaDB 10.11.18 (LTS)
#
# Builds the MariaDB server from the official release source tarball (SHA256-pinned;
# the release tarball vendors the git submodules, so no --recurse-submodules clone).
# Server-only cmake config: embedded server, unit tests, wsrep/galera and
# the heavyweight optional storage-engine plugins (RocksDB, Mroonga, ColumnStore,
# S3, CONNECT) are OFF; TLS is system OpenSSL. No custom C/CXX flags are injected —
# RelWithDebInfo matches upstream release builds.
#
# Source pin: git tag mariadb-10.11.18, peeled commit
#   197f92bee02d8e836f529f37625be69b83e7acbd
# (recorded here + BUILD.md; the tarball SHA256 below is verified in-build).
#
# Non-root-only data model (mirrors images/postgresql): USER mysql uid 10001, no
# root+gosu step-down. /var/lib/mysql is owned by 10001 in the image; named volumes
# inherit ownership via Docker copy-up; bind mounts require host-side chown.
#
# Build:
#   docker build -t localhost/safecontainers/mariadb:10.11.18-hardened .
#
# The `install-tree` stage (FROM scratch) exposes the FULL DESTDIR install tree
# including the test suite dir (mysql-test/, renamed mariadb-test/ in 11.x) for
# the mtr runner:
#   docker build --target install-tree -t sc-mariadb-install-tree:10.11.18 .

ARG VERSION=10.11.18
ARG SHA256=a46852c68075be7c31c7b33fee233c5b5a00c8c28117f5204d124e4f2fd56fa8

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    bison \
    build-essential \
    ca-certificates \
    cmake \
    curl \
    libaio-dev \
    libgnutls28-dev \
    libjemalloc-dev \
    libncurses-dev \
    libpcre2-dev \
    libssl-dev \
    liburing-dev \
    pkg-config \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN curl -fsSL -o mariadb.tar.gz \
        "https://archive.mariadb.org/mariadb-${VERSION}/source/mariadb-${VERSION}.tar.gz" \
    && echo "${SHA256} *mariadb.tar.gz" | sha256sum -c - \
    && mkdir -p src \
    && tar -xzf mariadb.tar.gz -C src --strip-components=1 \
    && rm mariadb.tar.gz

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd src && for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Server-only cmake config.
RUN cd src \
    && cmake . \
        -DCMAKE_BUILD_TYPE=RelWithDebInfo \
        -DCMAKE_INSTALL_PREFIX=/opt/mariadb \
        -DWITH_EMBEDDED_SERVER=OFF \
        -DWITH_UNIT_TESTS=OFF \
        -DWITH_WSREP=OFF \
        -DPLUGIN_ROCKSDB=NO \
        -DPLUGIN_MROONGA=NO \
        -DPLUGIN_COLUMNSTORE=NO \
        -DPLUGIN_S3=NO \
        -DPLUGIN_CONNECT=NO \
        -DWITH_SSL=system \
    && make -j"$(nproc)" \
    && make install DESTDIR=/install

# Strip debug sections once, in /install itself, so the runtime image and the
# install-tree stage (consumed by the mtr runner) ship byte-identical binaries.
RUN set -eux; \
    for d in /install/opt/mariadb/bin /install/opt/mariadb/lib; do \
        if [ -d "$d" ]; then \
            find "$d" -type f -exec sh -c 'strip --strip-debug "$1" 2>/dev/null || true' _ {} \; ; \
        fi; \
    done

# Version stamp assertion: the shipped server must identify as the pinned tag.
RUN /install/opt/mariadb/bin/mariadbd --version \
    && /install/opt/mariadb/bin/mariadbd --version | grep -F "Ver ${VERSION}-MariaDB"

# Runtime tree: exclude the test suite dir (mysql-test/, renamed mariadb-test/ in
# 11.x) and sql-bench/ (Perl benchmark scripts the server never runs) plus
# dev-only artifacts (headers, man pages, static libs, pkgconfig).
RUN cp -a /install /install-runtime \
    && rm -rf /install-runtime/opt/mariadb/mysql-test \
              /install-runtime/opt/mariadb/mariadb-test \
              /install-runtime/opt/mariadb/sql-bench \
              /install-runtime/opt/mariadb/include \
              /install-runtime/opt/mariadb/man \
              /install-runtime/opt/mariadb/lib/pkgconfig \
    && find /install-runtime/opt/mariadb/lib -maxdepth 1 -name '*.a' -delete \
    && du -sh /install-runtime/opt/mariadb

# =============================================================================
# Stage 2: install-tree — full DESTDIR tree (incl. mysql-test/) for the mtr runner
# =============================================================================
FROM scratch AS install-tree
COPY --from=builder /install /install

# =============================================================================
# Stage 3: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="mariadb"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="MariaDB ${VERSION} built from source on minimal base"

RUN apt-get update && apt-get install -y --no-install-recommends \
    libaio1 \
    libncurses6 \
    libpcre2-8-0 \
    libpcre2-posix3 \
    libssl3 \
    libstdc++6 \
    liburing2 \
    zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 mysql \
    && useradd -r -u 10001 -g mysql mysql \
    && mkdir -p /var/lib/mysql /run/mysqld /etc/mysql/conf.d \
    && chown -R mysql:mysql /var/lib/mysql /run/mysqld

COPY --from=builder /install-runtime/opt/mariadb /opt/mariadb
# Shipped libs live outside the default loader path -> register them (shipped
# libs need ldconfig or a correct rpath).
RUN echo /opt/mariadb/lib > /etc/ld.so.conf.d/mariadb.conf && ldconfig

COPY my.cnf /etc/mysql/my.cnf
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

ENV PATH="/opt/mariadb/bin:/opt/mariadb/scripts:${PATH}"

VOLUME /var/lib/mysql

EXPOSE 3306

# Unauthenticated ping is a valid liveness probe: mariadb-admin exits 0 when the
# server answers, even with access denied (verified against the official image).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["mariadb-admin", "ping", "-h", "127.0.0.1", "--silent"]

USER mysql:mysql

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["mariadbd"]
