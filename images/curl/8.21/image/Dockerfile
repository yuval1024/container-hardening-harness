# SafeContainers - curl 8.21.0
#
# Builds curl from the official release tarball using the configure flags of
# the official curl-container build (github.com/curl/curl-container, branch
# v8.21.0, Makefile `build_opts`), adapted from alpine to debian. The value
# comes from building the upstream release on a minimal runtime base — not
# from changing compiler flags.
#
# NON-DAEMON IMAGE: curl is a CLI tool. There is deliberately no EXPOSE, no
# HEALTHCHECK and no CMD — there is no listening port and no long-running
# process to probe. Smoke test = `curl --version` exits 0. See ../../TESTING.md.
#
# Build:
#   docker build --build-arg VERSION=8.21.0 -t localhost/safecontainers/curl:8.21.0-hardened .
#
# Run:
#   docker run --rm localhost/safecontainers/curl:8.21.0-hardened --version
#   docker run --rm localhost/safecontainers/curl:8.21.0-hardened -fsSL https://example.com/

ARG VERSION=8.21.0
ARG SHA256=aa1b66a70eace83dc624508745646c08ae561de512ab403adffb93ac87fc72e6

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM debian:bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    gcc \
    libbrotli-dev \
    libc6-dev \
    libidn2-dev \
    libkrb5-dev \
    libnghttp2-dev \
    libpsl-dev \
    libssh2-1-dev \
    libssl-dev \
    libzstd-dev \
    make \
    perl \
    pkg-config \
    xz-utils \
    zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

ARG VERSION
ARG SHA256

WORKDIR /build

RUN curl -fsSL -o curl.tar.xz "https://curl.se/download/curl-${VERSION}.tar.xz" \
    && echo "${SHA256}  curl.tar.xz" | sha256sum -c - \
    && mkdir -p src \
    && tar -xJf curl.tar.xz -C src --strip-components=1 \
    && rm curl.tar.xz

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        cd src && for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            patch -p1 < "$patch" || exit 1; \
        done; \
    fi

# Configure flags mirror the official curl-container build (Makefile build_opts
# at branch v8.21.0):
#   --enable-static --disable-ldap --enable-ipv6 --enable-unix-sockets
#   --with-openssl --with-libssh2 --with-nghttp2 --with-gssapi
# minus --enable-static (only adds libcurl.a to their dev image; their own
# debian variant omits it too). brotli/zstd/libpsl/libidn2/zlib are enabled by
# autodetection of the installed -dev packages, exactly as in the official
# alpine build. CA bundle flags are the debian-runtime adaptation (the official
# image instead sets CURL_CA_BUNDLE=/cacert.pem to a downloaded Mozilla bundle).
# Release tarballs ship a preconfigured ./configure — no autoreconf needed.
RUN cd src \
    && ./configure \
        --disable-dependency-tracking \
        --disable-ldap \
        --enable-ipv6 \
        --enable-unix-sockets \
        --with-openssl \
        --with-libssh2 \
        --with-nghttp2 \
        --with-gssapi \
        --with-ca-bundle=/etc/ssl/certs/ca-certificates.crt \
        --with-ca-path=/etc/ssl/certs \
    && make -j"$(nproc)" \
    && make install

# Tool-version sanity only. Do not assert features here: in the builder the
# fresh binary resolves libcurl.so.4 to the DISTRO libcurl (apt curl was
# installed as a download tool), so `-V` features reflect the wrong library.
# The real feature-parity gate runs in the runtime stage below.
RUN /usr/local/bin/curl --version | head -n1 \
    && /usr/local/bin/curl --version | head -n1 | grep -F "curl ${VERSION}"

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="curl"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="curl ${VERSION} built from source on minimal base"

# Minimal runtime deps: shared libs for the enabled features + CA certificates.
# Mirrors curl-container base_deps (brotli-libs libssh2 nghttp2 libidn2 krb5
# libpsl zstd) in debian package names, plus openssl/zlib runtime libs.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libbrotli1 \
    libgssapi-krb5-2 \
    libidn2-0 \
    libnghttp2-14 \
    libpsl5 \
    libssh2-1 \
    libssl3 \
    libzstd1 \
    zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 curl_group \
    && useradd -r -m -u 10001 -g curl_group -d /home/curl_user curl_user

COPY --from=builder /usr/local/bin/curl /usr/local/bin/curl
COPY --from=builder /usr/local/lib/libcurl.so.4* /usr/local/lib/

# ldconfig rule: the runtime ld cache predates the libcurl.so.4 copy.
# Feature-parity gate vs the official curlimages/curl (`curl -V` parity):
# runs here (not in the builder) so it reflects the shipped libcurl — the
# version line must show both the tool and libcurl at ${VERSION}. NTLM is
# deliberately absent: upstream dropped it from default builds and the
# official image lacks it too.
RUN ldconfig \
    && curl --version | head -n1 \
    && curl --version | head -n1 | grep -F "curl ${VERSION}" \
    && curl --version | head -n1 | grep -F "libcurl/${VERSION}" \
    && v="$(curl --version)" \
    && for f in SSL HTTP2 libz brotli zstd IDN IPv6 UnixSockets PSL GSS-API Kerberos SPNEGO alt-svc HSTS threadsafe; do \
           echo "$v" | grep -qw "$f" || { echo "MISSING FEATURE: $f"; exit 1; }; \
       done \
    && echo "$v" | grep -qw sftp || { echo "MISSING PROTOCOL: sftp"; exit 1; }

# Non-daemon image: no EXPOSE (no listening port), no HEALTHCHECK (no
# long-running process to probe), no CMD (bare `curl` prints the --help hint
# and exits 2, matching the official image's effective behavior).

WORKDIR /home/curl_user

USER curl_user:curl_group

ENTRYPOINT ["curl"]
