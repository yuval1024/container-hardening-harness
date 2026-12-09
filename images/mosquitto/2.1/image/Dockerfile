# SafeContainers - Eclipse Mosquitto 2.1.2
#
# Builds mosquitto from the official source tarball using the exact build flags
# of the official Docker Hub image (eclipse-mosquitto repo, docker/2.1-alpine/
# Dockerfile at tag v2.1.2): `make ... binary` with WITH_* options. 2.1 has
# built-in websockets (vendored picohttpparser) — no libwebsockets needed.
# The value comes from building on a minimal, current runtime base — not from
# changing compiler flags.
#
# Note: Docker Hub publishes the 2.1 line only as variant tags
# (eclipse-mosquitto:2.1.2-alpine); there is no plain 2.1.2 tag. See
# Dockerfile.vanilla and BUILD.md.
#
# Build:
#   docker build --build-arg VERSION=2.1.2 -t localhost/safecontainers/mosquitto:2.1.2-hardened .
#
# Run:
#   docker run -p 127.0.0.1::1883 localhost/safecontainers/mosquitto:2.1.2-hardened

ARG VERSION=2.1.2
# sha256 of https://mosquitto.org/files/source/mosquitto-${VERSION}.tar.gz
# (GPG-verified 2026-07-04 against key A0D6EEA1DCAE49A635A3B2F0779B22DFB3E717B7,
# the mosquitto release signing key — see BUILD.md)
ARG SHA256=fd905380691ac65ea5a93779e8214941829e3d6e038d5edff9eac5fd74cbed02

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    curl \
    libargon2-dev \
    libcjson-dev \
    libedit-dev \
    libmicrohttpd-dev \
    libsqlite3-dev \
    libssl-dev \
    uuid-dev \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN curl -fsSL -o mosq.tar.gz "https://mosquitto.org/files/source/mosquitto-${VERSION}.tar.gz" \
    && echo "${SHA256}  mosq.tar.gz" | sha256sum -c - \
    && mkdir -p /build/mosq \
    && tar --strip=1 -xf mosq.tar.gz -C /build/mosq \
    && rm mosq.tar.gz

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd /build/mosq && for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Build flags match docker/2.1-alpine/Dockerfile at tag v2.1.2 exactly
# (do not invent flags).
RUN make -C /build/mosq -j "$(nproc)" \
        CFLAGS="-Wall -O2 -I/build -DHTTP_API_DIR=\\\"/usr/share/mosquitto/dashboard\\\"" \
        WITH_ADNS=no \
        WITH_DOCS=no \
        WITH_SHARED_LIBRARIES=yes \
        WITH_SRV=no \
        WITH_STRIP=yes \
        WITH_WEBSOCKETS=yes \
        prefix=/usr \
        binary

# Stage the exact file set the official image installs.
RUN mkdir -p /install/usr/bin /install/usr/sbin /install/usr/lib \
        /install/mosquitto/config /install/usr/share/mosquitto \
        /install/usr/share/licenses/mosquitto \
    && install -s -m755 /build/mosq/client/mosquitto_pub /install/usr/bin/mosquitto_pub \
    && install -s -m755 /build/mosq/client/mosquitto_rr /install/usr/bin/mosquitto_rr \
    && install -s -m755 /build/mosq/client/mosquitto_sub /install/usr/bin/mosquitto_sub \
    && install -s -m644 /build/mosq/lib/libmosquitto.so.1 /install/usr/lib/libmosquitto.so.1 \
    && install -s -m755 /build/mosq/src/mosquitto /install/usr/sbin/mosquitto \
    && install -s -m755 /build/mosq/apps/mosquitto_ctrl/mosquitto_ctrl /install/usr/bin/mosquitto_ctrl \
    && install -s -m755 /build/mosq/apps/mosquitto_passwd/mosquitto_passwd /install/usr/bin/mosquitto_passwd \
    && install -s -m755 /build/mosq/apps/mosquitto_signal/mosquitto_signal /install/usr/bin/mosquitto_signal \
    && install -s -m755 /build/mosq/plugins/acl-file/mosquitto_acl_file.so /install/usr/lib/mosquitto_acl_file.so \
    && install -s -m755 /build/mosq/plugins/dynamic-security/mosquitto_dynamic_security.so /install/usr/lib/mosquitto_dynamic_security.so \
    && install -s -m755 /build/mosq/plugins/password-file/mosquitto_password_file.so /install/usr/lib/mosquitto_password_file.so \
    && install -s -m755 /build/mosq/plugins/persist-sqlite/mosquitto_persist_sqlite.so /install/usr/lib/mosquitto_persist_sqlite.so \
    && install -s -m755 /build/mosq/plugins/sparkplug-aware/mosquitto_sparkplug_aware.so /install/usr/lib/mosquitto_sparkplug_aware.so \
    && install -m644 /build/mosq/docker/2.1-alpine/mosquitto.conf /install/mosquitto/config/mosquitto.conf \
    && install -m644 /build/mosq/docker/2.1-ubuntu/mosquitto.conf /install/mosquitto-no-auth.conf \
    && cp -r /build/mosq/dashboard/src /install/usr/share/mosquitto/dashboard \
    && install -m644 /build/mosq/epl-v20 /install/usr/share/licenses/mosquitto/epl-v20 \
    && install -m644 /build/mosq/edl-v10 /install/usr/share/licenses/mosquitto/edl-v10

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="mosquitto"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.licenses="EPL-2.0 OR BSD-3-Clause"
LABEL org.opencontainers.image.description="Eclipse Mosquitto ${VERSION} built from source on minimal base"

# Minimal runtime deps (mirror official apk set: argon2-libs, ca-certificates,
# cjson, libedit, libmicrohttpd, sqlite-libs, tzdata)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libargon2-1 \
    libcjson1 \
    libedit2 \
    libmicrohttpd12 \
    libsqlite3-0 \
    libssl3 \
    tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 mosquitto \
    && useradd -r -u 10001 -g mosquitto -d /var/empty -s /usr/sbin/nologin mosquitto \
    && mkdir -p /mosquitto/config /mosquitto/data /mosquitto/log \
    && chown -R mosquitto:mosquitto /mosquitto

COPY --from=builder /install/ /

# ld cache predates the COPY, so refresh it + verify every shipped ELF resolves,
# and that the broker reports the expected version.
RUN ldconfig \
    && for f in /usr/sbin/mosquitto /usr/bin/mosquitto_pub /usr/bin/mosquitto_sub \
                /usr/bin/mosquitto_rr /usr/bin/mosquitto_ctrl /usr/bin/mosquitto_passwd \
                /usr/bin/mosquitto_signal /usr/lib/mosquitto_acl_file.so \
                /usr/lib/mosquitto_dynamic_security.so /usr/lib/mosquitto_password_file.so \
                /usr/lib/mosquitto_persist_sqlite.so /usr/lib/mosquitto_sparkplug_aware.so; do \
        echo "ldd $f"; \
        if ldd "$f" | grep "not found"; then exit 1; fi; \
    done \
    && /usr/sbin/mosquitto -h | grep -F "mosquitto version ${VERSION}"

VOLUME ["/mosquitto/data", "/mosquitto/log"]

COPY docker-entrypoint.sh /
RUN chmod +x /docker-entrypoint.sh

EXPOSE 1883

# $SYS/broker/version is retained, so this returns immediately when healthy.
# Official image defines no HEALTHCHECK (documented delta). Exec form: $SYS is
# not shell-expanded. The 2.1 default config opens listener 1883 (anonymous).
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["mosquitto_sub", "-t", "$SYS/broker/version", "-C", "1", "-W", "3", "-i", "sc-healthcheck"]

# SafeContainers convention: run as non-root at the image level (uid 10001).
# The official image starts as root and relies on the broker's own privilege
# drop to its uid-1883 user (documented delta).
USER mosquitto:mosquitto

ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["/usr/sbin/mosquitto", "-c", "/mosquitto/config/mosquitto.conf"]
