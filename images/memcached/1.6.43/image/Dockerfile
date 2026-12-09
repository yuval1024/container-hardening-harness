# SafeContainers - Memcached 1.6.43
#
# Builds memcached from the official source tarball using the exact configure
# flags of the official docker-library image (docker-library/memcached,
# 1/debian/Dockerfile). The value comes from rebuilding the pinned upstream
# release on a freshly updated minimal runtime base — not from changing compiler flags.
#
# Build:
#   docker build --build-arg VERSION=1.6.43 -t localhost/safecontainers/memcached:1.6.43-hardened .
#
# Run:
#   docker run localhost/safecontainers/memcached:1.6.43-hardened

ARG VERSION=1.6.43
ARG SHA256=8042ee26e004efa0db41ca4a7c713f759c3280c2f8bee438579f13de1e509435

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    dpkg-dev \
    gcc \
    libc6-dev \
    libevent-dev \
    libsasl2-dev \
    libssl-dev \
    make \
    perl \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN curl -fsSL -o memcached.tar.gz "https://memcached.org/files/memcached-${VERSION}.tar.gz" \
    && echo "${SHA256}  memcached.tar.gz" | sha256sum -c - \
    && mkdir -p src \
    && tar -xzf memcached.tar.gz -C src --strip-components=1 \
    && rm memcached.tar.gz

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd src && for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Configure flags match docker-library/memcached exactly (do not invent flags).
RUN cd src \
    && gnuArch="$(dpkg-architecture --query DEB_BUILD_GNU_TYPE)" \
    && ./configure \
        --build="$gnuArch" \
        --enable-extstore \
        --enable-proxy \
        --enable-sasl \
        --enable-sasl-pwdb \
        --enable-tls \
    && make -j"$(nproc)" \
    && make install

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="memcached"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="memcached ${VERSION} built from source on minimal base"

# Minimal runtime deps: libevent + TLS + SASL runtime libs only.
# libsasl2-modules provides libplain.so per the memcached SASLHowto (matches official).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libevent-2.1-7 \
    libssl3 \
    libsasl2-2 \
    libsasl2-modules \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 memcache \
    && useradd -r -u 10001 -g memcache memcache

COPY --from=builder /usr/local/bin/memcached /usr/local/bin/memcached

EXPOSE 11211

# memcached has no client CLI in this image; probe the text protocol via bash /dev/tcp.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/11211 && printf 'version\\r\\n' >&3 && read -t 2 -u 3 reply && case \"$reply\" in VERSION*) exit 0;; *) exit 1;; esac"]

USER memcache:memcache

ENTRYPOINT ["memcached"]
