# SafeContainers - PostgreSQL 16
#
# Builds PostgreSQL from the official source tarball (SHA256-pinned) using the
# configure flags of the official docker-library alpine image (the debian official
# images install PGDG apt packages — only the alpine variant compiles from source),
# adapted to glibc/bookworm. Left out: --with-llvm (JIT disabled: keeps llvm out of the
# runtime; PGDG also ships JIT as a separate optional package), --enable-tap-tests
# (TAP runs are not part of the image build), and --enable-nls, --enable-debug,
# --with-pam, --with-perl, --with-python, --with-tcl, --enable-thread-safety, --with-includes,
# --with-libraries (full list and upstream commit in BUILD.md).
#
# Non-root-only data model: no root+gosu step-down. PGDATA is owned by uid 10001 in
# the image; named volumes inherit ownership via Docker copy-up. Bind mounts require
# host-side chown to 10001 (documented in ../TESTING.md).
#
# Build:
#   docker build --build-arg VERSION=16.14 -t localhost/safecontainers/postgresql:16.14-hardened .

ARG VERSION=16.14
ARG SHA256=f6d077142737920858ce958ccdb75c6ee137a63b5b0853c70693d401ac7e3471

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    bison \
    build-essential \
    ca-certificates \
    curl \
    dpkg-dev \
    flex \
    libicu-dev \
    libkrb5-dev \
    libldap2-dev \
    liblz4-dev \
    libreadline-dev \
    libssl-dev \
    libxml2-dev \
    libxslt1-dev \
    libzstd-dev \
    pkg-config \
    tzdata \
    uuid-dev \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN curl -fsSL -o postgresql.tar.bz2 \
        "https://ftp.postgresql.org/pub/source/v${VERSION}/postgresql-${VERSION}.tar.bz2" \
    && echo "${SHA256} *postgresql.tar.bz2" | sha256sum -c - \
    && mkdir -p src \
    && tar -xjf postgresql.tar.bz2 -C src --strip-components=1 \
    && rm postgresql.tar.bz2

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd src && for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Flags: docker-library postgres 16/alpine3.24 Dockerfile, minus the flags listed
# in the header. (16.x: no libcurl/liburing flags)
RUN cd src \
    && gnuArch="$(dpkg-architecture --query DEB_BUILD_GNU_TYPE)" \
    && ./configure \
        --enable-option-checking=fatal \
        --build="$gnuArch" \
        --enable-integer-datetimes \
        --disable-rpath \
        --with-uuid=e2fs \
        --with-pgport=5432 \
        --with-system-tzdata=/usr/share/zoneinfo \
        --prefix=/usr/local \
        --with-gssapi \
        --with-icu \
        --with-ldap \
        --with-libxml \
        --with-libxslt \
        --with-lz4 \
        --with-zstd \
        --with-openssl \
        --with-readline \
    && make -j"$(nproc)" world-bin \
    && make install-world-bin

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="postgresql"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="PostgreSQL ${VERSION} built from source on minimal base"

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgssapi-krb5-2 \
    libicu72 \
    libldap-2.5-0 \
    liblz4-1 \
    libreadline8 \
    libssl3 \
    libuuid1 \
    libxml2 \
    libxslt1.1 \
    libzstd1 \
    tzdata \
    zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 postgres \
    && useradd -r -u 10001 -g postgres postgres \
    && mkdir -p /var/lib/postgresql/data /var/run/postgresql \
    && chown -R postgres:postgres /var/lib/postgresql /var/run/postgresql \
    && chmod 700 /var/lib/postgresql/data

COPY --from=builder /usr/local /usr/local
RUN ldconfig
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

ENV PGDATA=/var/lib/postgresql/data

VOLUME /var/lib/postgresql/data

EXPOSE 5432

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["pg_isready", "-U", "postgres"]

USER postgres:postgres

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["postgres"]
