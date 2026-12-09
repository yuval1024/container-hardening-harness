# SafeContainers - Eclipse Mosquitto 2.0.22
#
# Builds mosquitto from the official source tarball using the exact build flags
# of the official Docker Hub image (eclipse-mosquitto repo, docker/2.0-openssl/
# Dockerfile at tag v2.0.22): `make ... binary` with WITH_* options, plus a
# statically-linked libwebsockets 4.2.1 built with the same pinned cmake flags.
# The value comes from building on a minimal, current runtime base — not from
# changing compiler flags.
#
# Build:
#   docker build --build-arg VERSION=2.0.22 -t localhost/safecontainers/mosquitto:2.0.22-hardened .
#
# Run:
#   docker run -p 127.0.0.1::1883 localhost/safecontainers/mosquitto:2.0.22-hardened

ARG VERSION=2.0.22
# sha256 of https://mosquitto.org/files/source/mosquitto-${VERSION}.tar.gz
# (GPG-verified 2026-07-04 against key A0D6EEA1DCAE49A635A3B2F0779B22DFB3E717B7,
# the mosquitto release signing key — see BUILD.md)
ARG SHA256=2f752589ef7db40260b633fbdb536e9a04b446a315138d64a7ff3c14e2de6b68
# libwebsockets pin from the official docker/2.0-openssl/Dockerfile
ARG LWS_VERSION=4.2.1
ARG LWS_SHA256=842da21f73ccba2be59e680de10a8cce7928313048750eb6ad73b6fa50763c51

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    cmake \
    curl \
    libcjson-dev \
    libssl-dev \
    uuid-dev \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256
ARG LWS_VERSION
ARG LWS_SHA256

WORKDIR /build

# libwebsockets — same version, SHA256 and cmake flags as the official image
# (static lib; linked into the broker, no runtime dependency).
RUN curl -fsSL -o lws.tar.gz "https://github.com/warmcat/libwebsockets/archive/v${LWS_VERSION}.tar.gz" \
    && echo "${LWS_SHA256}  lws.tar.gz" | sha256sum -c - \
    && mkdir -p /build/lws \
    && tar --strip=1 -xf lws.tar.gz -C /build/lws \
    && rm lws.tar.gz \
    && cd /build/lws \
    && cmake . \
        -DCMAKE_BUILD_TYPE=MinSizeRel \
        -DCMAKE_INSTALL_PREFIX=/usr \
        -DDISABLE_WERROR=ON \
        -DLWS_IPV6=ON \
        -DLWS_WITHOUT_BUILTIN_GETIFADDRS=ON \
        -DLWS_WITHOUT_CLIENT=ON \
        -DLWS_WITHOUT_EXTENSIONS=ON \
        -DLWS_WITHOUT_TESTAPPS=ON \
        -DLWS_WITH_EXTERNAL_POLL=ON \
        -DLWS_WITH_HTTP2=OFF \
        -DLWS_WITH_SHARED=OFF \
        -DLWS_WITH_ZIP_FOPS=OFF \
        -DLWS_WITH_ZLIB=OFF \
    && make -j "$(nproc)"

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

# Build flags match docker/2.0-openssl/Dockerfile at tag v2.0.22 exactly
# (do not invent flags).
RUN make -C /build/mosq -j "$(nproc)" \
        CFLAGS="-Wall -O2 -I/build/lws/include -I/build" \
        LDFLAGS="-L/build/lws/lib" \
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
        /install/mosquitto/config \
        /install/usr/share/licenses/libwebsockets /install/usr/share/licenses/mosquitto \
    && install -s -m755 /build/mosq/client/mosquitto_pub /install/usr/bin/mosquitto_pub \
    && install -s -m755 /build/mosq/client/mosquitto_rr /install/usr/bin/mosquitto_rr \
    && install -s -m755 /build/mosq/client/mosquitto_sub /install/usr/bin/mosquitto_sub \
    && install -s -m644 /build/mosq/lib/libmosquitto.so.1 /install/usr/lib/libmosquitto.so.1 \
    && install -s -m755 /build/mosq/src/mosquitto /install/usr/sbin/mosquitto \
    && install -s -m755 /build/mosq/apps/mosquitto_ctrl/mosquitto_ctrl /install/usr/bin/mosquitto_ctrl \
    && install -s -m755 /build/mosq/apps/mosquitto_passwd/mosquitto_passwd /install/usr/bin/mosquitto_passwd \
    && install -s -m755 /build/mosq/plugins/dynamic-security/mosquitto_dynamic_security.so /install/usr/lib/mosquitto_dynamic_security.so \
    && install -m644 /build/mosq/mosquitto.conf /install/mosquitto/config/mosquitto.conf \
    && install -m644 /build/lws/LICENSE /install/usr/share/licenses/libwebsockets/LICENSE \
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

# Minimal runtime deps (mirror official apk set: ca-certificates, cjson, tzdata)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libcjson1 \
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
                /usr/lib/mosquitto_dynamic_security.so; do \
        echo "ldd $f"; \
        if ldd "$f" | grep "not found"; then exit 1; fi; \
    done \
    && /usr/sbin/mosquitto -h | grep -F "mosquitto version ${VERSION}"

VOLUME ["/mosquitto/data", "/mosquitto/log"]

COPY docker-entrypoint.sh mosquitto-no-auth.conf /
RUN chmod +x /docker-entrypoint.sh

EXPOSE 1883

# $SYS/broker/version is retained, so this returns immediately when healthy.
# Official image defines no HEALTHCHECK (documented delta). Exec form: $SYS is
# not shell-expanded. Works in the default local-only mode (loopback listener).
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD ["mosquitto_sub", "-t", "$SYS/broker/version", "-C", "1", "-W", "3", "-i", "sc-healthcheck"]

# SafeContainers convention: run as non-root at the image level (uid 10001).
# The official image starts as root and relies on the broker's own privilege
# drop to its uid-1883 user (documented delta).
USER mosquitto:mosquitto

ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["/usr/sbin/mosquitto", "-c", "/mosquitto/config/mosquitto.conf"]
