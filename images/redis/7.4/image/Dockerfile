# SafeContainers - Redis 7.4
#
# Builds Redis from the upstream git tag (commit-verified) with upstream's own
# Makefile defaults plus BUILD_TLS=yes — no custom compiler flags.
# The value comes from building on a minimal runtime base, not changing flags.
#
# Build:
#   docker build --build-arg VERSION=7.4.8 -t localhost/safecontainers/redis:7.4.8-hardened .
#
# Run:
#   docker run -p 127.0.0.1::6379 localhost/safecontainers/redis:7.4.8-hardened

ARG VERSION=7.4.8
# Full commit hash of tag ${VERSION} (lightweight tag: tag hash == commit hash),
# verified during the build (supply-chain pin). Building another VERSION
# requires passing its COMMIT.
ARG COMMIT=3c2f227822c358df4b7d4840d0a9b6a5ac1d20c4

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    build-essential \
    libssl-dev \
    pkg-config \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG COMMIT

WORKDIR /build

# Clone Redis source at the exact tag and verify the commit it resolves to
RUN (git clone --depth 1 --branch ${VERSION} https://github.com/redis/redis.git . || \
    (git clone https://github.com/redis/redis.git . && git checkout ${VERSION})) \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag ${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build Redis with TLS support (upstream Makefile defaults — no custom CFLAGS)
RUN make -j$(nproc) BUILD_TLS=yes all \
    && make PREFIX=/install install

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="redis"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="Redis ${VERSION} built from source with TLS on minimal base"

RUN apt-get update && apt-get install -y --no-install-recommends \
    libssl3 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 redis \
    && useradd -r -u 10001 -g redis redis \
    && mkdir -p /data /var/run/redis \
    && chown redis:redis /data /var/run/redis

# Copy Redis binaries (server + cli for healthcheck)
COPY --from=builder /install/bin/ /usr/local/bin/

VOLUME /data

WORKDIR /data

EXPOSE 6379

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD redis-cli ping || exit 1

USER redis:redis

ENTRYPOINT ["redis-server"]
CMD ["--protected-mode", "no"]
