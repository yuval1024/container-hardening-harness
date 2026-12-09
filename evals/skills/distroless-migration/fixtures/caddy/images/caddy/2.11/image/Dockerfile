# SafeContainers - Caddy 2.11
#
# Builds caddy from source at a pinned tag whose commit hash is verified
# (Chainguard melange "expected-commit" practice). Class-B upstream testing: the
# `test` build stage runs the official `go test` suite on the SAME checkout,
# toolchain, and build tags that produced the shipped binary.
#
# Build:
#   docker build --build-arg VERSION=2.11.4 -t localhost/safecontainers/caddy:2.11.4-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test --build-arg TEST_PKGS='./caddyconfig/...' .
#
# NOTE: the official Docker Hub image (github.com/caddyserver/caddy-docker) does
# NOT compile caddy — it downloads the prebuilt goreleaser release binary onto
# alpine. We build from source deliberately, mirroring the release build flags
# from .goreleaser.yml at this tag. See BUILD.md for the full delta.

ARG VERSION=2.11.4
# Peeled commit of tag v${VERSION}: git ls-remote 'refs/tags/v2.11.4^{}'
ARG COMMIT=e2eee6a7fce366321294c9c2a79f3146891dcbdf
# From go.mod of the exact tag: go 1.25.1
ARG GO_VERSION=1.25

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM golang:${GO_VERSION}-alpine AS builder

RUN apk add --no-cache git

ARG VERSION
ARG COMMIT

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/caddyserver/caddy.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build flags mirror the official release builds (.goreleaser.yml at this tag):
# CGO_ENABLED=0, -trimpath, -mod=readonly, ldflags "-s -w",
# tags nobadger,nomysql,nopgx. goreleaser compiles a ./caddy-build wrapper module
# that requires github.com/caddyserver/caddy/v2@<tag>; the standard from-source
# equivalent is building ./cmd/caddy. Version stamping: caddy.Version() only
# reads the caddy entry in build-info Deps (wrapper-module builds) and IGNORES
# bi.Main — a main-module build would report the bare VCS revision. The
# documented mechanism for source builds is caddy's own CustomVersion ldflags
# var (see caddy.go), set here; `caddy version` then reports
# "v${VERSION} <commit> (<date>)" vs the official "v${VERSION} h1:...".
RUN CGO_ENABLED=0 go build \
        -trimpath \
        -mod=readonly \
        -tags nobadger,nomysql,nopgx \
        -ldflags "-s -w -X github.com/caddyserver/caddy/v2.CustomVersion=v${VERSION}" \
        -o /out/caddy ./cmd/caddy \
    && (ldd /out/caddy 2>&1 | grep -qi "not a" || ! ldd /out/caddy 2>/dev/null) \
    && /out/caddy version \
    && /out/caddy version | grep -q "^v${VERSION}"

# =============================================================================
# Stage: test (Class B upstream tests — NOT part of the shipped image)
# Same checkout + toolchain + build tags as the binary above.
#   TEST_PKGS: packages to test (default ./... = full suite, long, needs network)
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG TEST_PKGS=./...
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail; verified).
RUN set -o pipefail \
    && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        -tags nobadger,nomysql,nopgx \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="caddy"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="caddy ${VERSION} built from source on minimal base"

# Runtime deps: ca-certificates (TLS/ACME roots), media-types (Content-Type map;
# the official alpine image installs the equivalent mailcap package).
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        media-types \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 caddy \
    && useradd -r -u 10001 -g caddy -d /config -s /usr/sbin/nologin caddy \
    && mkdir -p /config/caddy /data/caddy /etc/caddy /var/www/html /srv \
    && chown -R caddy:caddy /config /data /var/www/html

COPY --from=builder /out/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
COPY index.html /var/www/html/index.html

# Same file-location conventions as the official image:
# https://caddyserver.com/docs/conventions#file-locations
ENV XDG_CONFIG_HOME=/config
ENV XDG_DATA_HOME=/data

EXPOSE 80 443 2019

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/80 && printf 'GET / HTTP/1.0\r\nHost: localhost\r\n\r\n' >&3 && grep -q '200 OK' <&3"]

# Non-root (uid 10001). Binding :80 works because Docker sets
# net.ipv4.ip_unprivileged_port_start=0 inside containers (Docker >= 20.10);
# the official image instead stays root and setcaps the binary.
USER caddy:caddy

WORKDIR /srv

# CMD-only (no ENTRYPOINT) to mirror the official image exactly — tests and
# users override the whole command the same way on hardened and vanilla.
CMD ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
