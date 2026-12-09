# SafeContainers - Valkey 8.1
#
# Builds Valkey from source following the official valkey-container recipe
# (github.com/valkey-io/valkey-container, Dockerfile.template debian variant):
# same make flags, same protected-mode and jemalloc source tweaks. The value
# comes from building on a minimal runtime base — not from changing flags.
#
# Build:
#   docker build --build-arg VERSION=8.1.8 \
#       --build-arg EXPECTED_COMMIT=9b4ab3bed968426c169d0b674d5cd067fa66dfc1 \
#       -t localhost/safecontainers/valkey:8.1.8-hardened .
#
# Run:
#   docker run -p 127.0.0.1::6379 localhost/safecontainers/valkey:8.1.8-hardened

ARG VERSION=8.1.8
ARG EXPECTED_COMMIT=9b4ab3bed968426c169d0b674d5cd067fa66dfc1

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

# Build deps mirror valkey-container's debian variant, plus git for the pinned
# clone. g++ is required because USE_FAST_FLOAT=yes (official for >= 8.1)
# compiles the vendored C++ fast_float library.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    dpkg-dev \
    g++ \
    gcc \
    git \
    libc6-dev \
    libssl-dev \
    libsystemd-dev \
    make \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG EXPECTED_COMMIT

WORKDIR /usr/src/valkey

# Clone at the exact release tag and assert the pin. Valkey release tags have
# no "v" prefix and are lightweight tags: the tag hash is the commit hash.
RUN git clone --depth 1 --branch ${VERSION} https://github.com/valkey-io/valkey.git . \
    && test "$(git rev-parse HEAD)" = "${EXPECTED_COMMIT}"

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Official source tweaks, verbatim from valkey-container (BSD-3-Clause, see NOTICE
# section 1.1; grep guards fail the build if upstream changes the patterns):
# 1. protected-mode default 1 -> 0 — Docker publishes ports explicitly; patching
#    the source (not CMD flags) keeps arg-less defaults like save-on-SIGTERM.
# 2. bundled jemalloc ./configure flags matched to Debian's jemalloc build.
RUN set -eux; \
    grep -E '^ *createBoolConfig[(]"protected-mode",.*, *1 *,.*[)],$' src/config.c; \
    sed -ri 's!^( *createBoolConfig[(]"protected-mode",.*, *)1( *,.*[)],)$!\10\2!' src/config.c; \
    grep -E '^ *createBoolConfig[(]"protected-mode",.*, *0 *,.*[)],$' src/config.c; \
    gnuArch="$(dpkg-architecture --query DEB_BUILD_GNU_TYPE)"; \
    extraJemallocConfigureFlags="--build=$gnuArch"; \
    dpkgArch="$(dpkg --print-architecture)"; \
    case "${dpkgArch##*-}" in \
        amd64 | i386 | x32) extraJemallocConfigureFlags="$extraJemallocConfigureFlags --with-lg-page=12" ;; \
        *) extraJemallocConfigureFlags="$extraJemallocConfigureFlags --with-lg-page=16" ;; \
    esac; \
    extraJemallocConfigureFlags="$extraJemallocConfigureFlags --with-lg-hugepage=21"; \
    grep -F 'cd jemalloc && ./configure ' deps/Makefile; \
    sed -ri 's!cd jemalloc && ./configure !&'"$extraJemallocConfigureFlags"' !' deps/Makefile; \
    grep -F "cd jemalloc && ./configure $extraJemallocConfigureFlags " deps/Makefile

# Build with the official valkey-container flags (debian variant, >= 8.1):
# BUILD_TLS=yes USE_FAST_FLOAT=yes USE_SYSTEMD=yes. Do not invent CFLAGS.
# Post-install: official dedup step — every valkey-* binary byte-identical to
# valkey-server becomes a symlink to it (valkey builds one multi-name binary).
RUN set -eux; \
    export BUILD_TLS=yes USE_FAST_FLOAT=yes USE_SYSTEMD=yes; \
    make -j "$(nproc)" all; \
    make install; \
    serverMd5="$(md5sum /usr/local/bin/valkey-server | cut -d' ' -f1)"; export serverMd5; \
    find /usr/local/bin/valkey* -maxdepth 0 \
        -type f -not -name valkey-server \
        -exec sh -eux -c ' \
            md5="$(md5sum "$1" | cut -d" " -f1)"; \
            test "$md5" = "$serverMd5"; \
        ' -- '{}' ';' \
        -exec ln -svfT 'valkey-server' '{}' ';'

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION
ENV VALKEY_VERSION=${VERSION}

LABEL org.opencontainers.image.title="valkey"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.source="https://github.com/valkey-io/valkey"
LABEL org.opencontainers.image.description="Valkey ${VERSION} built from source with TLS on minimal base"

# Minimal runtime deps mirroring the official image: libssl3 (BUILD_TLS),
# libsystemd0 (USE_SYSTEMD link), tzdata (TZ handling — docker-library/redis#138).
# /data and /run/valkey are owned by valkey with mode 1777 (world-writable, sticky), as in
# valkey-container's Dockerfile.template (commit 7d9c94ba), so that a container started
# with --user <other uid> can still write its data and socket files.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libssl3 \
    libsystemd0 \
    tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 valkey \
    && useradd -r -u 10001 -g valkey valkey \
    && mkdir -p /data /run/valkey \
    && chown valkey:valkey /data /run/valkey \
    && chmod 1777 /data /run/valkey

# valkey-server + tool names (valkey-cli/-benchmark real binaries; sentinel and
# check-* are symlinks; redis-* compat symlinks included, same as official)
COPY --from=builder /usr/local/bin/ /usr/local/bin/

COPY docker-entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && valkey-cli --version \
    && valkey-server --version

WORKDIR /data

EXPOSE 6379

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD valkey-cli ping || exit 1

USER valkey:valkey

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["valkey-server"]
