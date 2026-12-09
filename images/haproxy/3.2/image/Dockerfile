# SafeContainers - HAProxy 3.2 (LTS)
#
# Builds HAProxy from the haproxy.org source tarball (SHA256-verified) with
# upstream's own Makefile and its default compiler flags. The USE_* build options
# differ from the official image; see ../BUILD.md.
# 3.2 is an LTS branch maintained until 2030-Q2.
#
# Build:
#   docker build --build-arg VERSION=3.2.5 -t localhost/safecontainers/haproxy:3.2.5-hardened .
#
# Run:
#   docker run -p 127.0.0.1::80 -p 127.0.0.1::8404 -v haproxy.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro \
#       localhost/safecontainers/haproxy:3.2.5-hardened

ARG VERSION=3.2.5
# SHA256 of haproxy-${VERSION}.tar.gz (equals the .sha256 file haproxy.org publishes
# next to the tarball), verified during the build (supply-chain pin).
# Building another VERSION requires passing its SHA256.
ARG SHA256=77316a3e1b6c39245bc11ef58f4d6dadd063c014c1baec8f0d81798c519e072b

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    ca-certificates \
    libssl-dev \
    libpcre2-dev \
    zlib1g-dev \
    liblua5.4-dev \
    libcap2-bin \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN MAJOR=$(echo ${VERSION} | cut -d. -f1,2) \
    && curl -fsSL -o haproxy.tar.gz \
       "https://www.haproxy.org/download/${MAJOR}/src/haproxy-${VERSION}.tar.gz" \
    && echo "${SHA256}  haproxy.tar.gz" | sha256sum -c - \
    && tar -xzf haproxy.tar.gz \
    && rm haproxy.tar.gz

WORKDIR /build/haproxy-${VERSION}

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Build HAProxy (upstream default CFLAGS; USE_* options are listed in ../BUILD.md)
# USE_QUIC is not enabled: this build links against bookworm's OpenSSL 3.0.
RUN make -j$(nproc) \
    TARGET=linux-glibc \
    USE_OPENSSL=1 \
    USE_PCRE2=1 \
    USE_ZLIB=1 \
    USE_LUA=1 \
    USE_THREAD=1 \
    LUA_LIB_NAME=lua5.4 \
    LUA_INC=/usr/include/lua5.4 \
    && make install DESTDIR=/install PREFIX=/usr/local

# The image runs as uid 10001. The file capability lets that user bind ports
# below 1024 (80/443) where the runtime does not already allow it; BuildKit's
# COPY --from keeps the security.capability xattr (checked in the runtime stage).
RUN setcap cap_net_bind_service=+ep /install/usr/local/sbin/haproxy \
    && getcap /install/usr/local/sbin/haproxy | grep -q cap_net_bind_service

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="haproxy"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="HAProxy ${VERSION} built from source with TLS, Lua, PCRE2 on minimal base"

# Runtime packages: only the shared libraries the haproxy binary links against
# (see "Runtime packages" in ../BUILD.md). No HTTP client is installed: the
# HEALTHCHECK below uses bash's /dev/tcp.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libssl3 \
    libpcre2-8-0 \
    zlib1g \
    liblua5.4-0 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 haproxy \
    && useradd -r -u 10001 -g haproxy -d /var/lib/haproxy -s /sbin/nologin haproxy \
    && mkdir -p /var/lib/haproxy /var/run/haproxy /usr/local/etc/haproxy \
    && chown haproxy:haproxy /var/lib/haproxy /var/run/haproxy

COPY --from=builder /install/usr/local/sbin/haproxy /usr/local/sbin/haproxy

# The capability must have survived the COPY (getcap is borrowed from the
# builder for this check only; it is not shipped).
# Linkage gate: the binary must exist, ldd must succeed on it and no shared
# library may be reported "not found", so a missing binary or a failing ldd
# fails the build.
RUN --mount=type=bind,from=builder,source=/sbin/getcap,target=/tmp/getcap \
    /tmp/getcap /usr/local/sbin/haproxy | grep -q cap_net_bind_service \
    && test -x /usr/local/sbin/haproxy \
    && libs="$(ldd /usr/local/sbin/haproxy)" \
    && case "$libs" in *"not found"*) false ;; esac

# Default config: simple HTTP proxy with stats page
COPY haproxy.cfg /usr/local/etc/haproxy/haproxy.cfg

EXPOSE 80 443 8404

# Healthy when the monitor URI of the default config answers 200 on port 8404.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8404 && printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' >&3 && read -t 2 -u 3 _ code _ && [ \"$code\" = 200 ]"]

STOPSIGNAL SIGUSR1

# Master and worker run as haproxy (uid 10001); nothing runs as root. A config
# mounted over the default one must not rely on `user`/`group` in `global`.
USER 10001:10001

ENTRYPOINT ["haproxy"]
CMD ["-W", "-db", "-f", "/usr/local/etc/haproxy/haproxy.cfg"]
