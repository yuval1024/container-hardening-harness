# SafeContainers - CoreDNS 1.14
#
# Builds coredns from source at a pinned tag whose commit hash is verified
# (Chainguard melange "expected-commit" practice; coredns tags are LIGHTWEIGHT,
# so the ref SHA *is* the commit SHA — no peeled ^{} form exists).
# Class-B upstream testing: the `test` build stage runs the official `go test`
# suite on the SAME checkout, toolchain, and build tags that produced the
# shipped binary.
#
# Build:
#   docker build --build-arg VERSION=1.14.4 -t localhost/safecontainers/coredns:1.14.4-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test --build-arg TEST_PKGS='./core/... ./plugin/file/...' .
#
# NOTE: the official image (Dockerfile at the tag in coredns/coredns) does NOT
# compile — it copies the prebuilt release binary onto
# gcr.io/distroless/static-debian12:nonroot. We build from source deliberately,
# mirroring the release build recipe from the repo Makefile at this tag
# (`make coredns`). See BUILD.md for the full delta.

ARG VERSION=1.14.4
# Lightweight tag v${VERSION}: git ls-remote 'refs/tags/v1.14.4' (ref SHA = commit SHA)
ARG COMMIT=232d7cac38fbb8baeb900150d683e61da288ae75
# Exact release toolchain from .go-version at the tag (the Makefile exports
# GOTOOLCHAIN=go$(cat .go-version)); go.mod's `go 1.25.0` is only the minimum.
# The official 1.14.4 binary confirms: `-version` prints "go1.26.3".
ARG GO_TOOLCHAIN=1.26.3
ARG GO_IMAGE=golang:1.26-alpine
# Build tags from the Makefile at this tag (GOTAGS?=grpcnotrace — new in 1.14.x)
ARG GOTAGS=grpcnotrace

# =============================================================================
# Stage 1: Builder
# =============================================================================
FROM ${GO_IMAGE} AS builder

RUN apk add --no-cache git libcap

ARG VERSION
ARG COMMIT
ARG GO_TOOLCHAIN
ARG GOTAGS

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/coredns/coredns.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1) \
    && test "$(cat .go-version)" = "${GO_TOOLCHAIN}" \
        || (echo "FATAL: .go-version is $(cat .go-version), Dockerfile pins ${GO_TOOLCHAIN}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# Build recipe mirrors the repo Makefile at this tag (`make coredns`):
#   CGO_ENABLED=0 go build -v -tags="grpcnotrace"
#     -ldflags="-s -w -X github.com/coredns/coredns/coremain.GitCommit=$(git describe --dirty --always)"
# GOTOOLCHAIN/GOSUMDB exported exactly as the Makefile does. The tags are
# lightweight, so `git describe --dirty --always` falls back to the short
# commit hash — identical to the official binary's stamp ("232d7ca").
# The generated plugin files (core/plugin/zplugin.go, core/dnsserver/
# zdirectives.go) are committed in the repo; plugin.cfg is unmodified, so no
# `go generate` is needed (the Makefile's `check` target is a no-op here).
RUN export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && GITCOMMIT=$(git describe --dirty --always) \
    && CGO_ENABLED=0 go build -v -tags="${GOTAGS}" \
        -ldflags="-s -w -X github.com/coredns/coredns/coremain.GitCommit=${GITCOMMIT}" \
        -o /out/coredns . \
    && (ldd /out/coredns 2>&1 | grep -qi "not a" || ! ldd /out/coredns 2>/dev/null) \
    && /out/coredns -version \
    && /out/coredns -version | grep -q "^CoreDNS-${VERSION}$" \
    # Mirror the official Dockerfile: setcap cap_net_bind_service so :53 also
    # binds as non-root where Docker's ip_unprivileged_port_start=0 does not
    # apply (e.g. Kubernetes). BuildKit's COPY --from preserves the
    # security.capability xattr (the official image relies on the same).
    && setcap cap_net_bind_service=+ep /out/coredns

# =============================================================================
# Stage: test (Class B upstream tests — NOT part of the shipped image)
# Same checkout + toolchain + build tags as the binary above.
#   TEST_PKGS: packages to test (default quick subset; ./... = full suite)
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG GO_TOOLCHAIN
ARG GOTAGS
ARG TEST_PKGS="./core/... ./plugin/file/..."
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail; verified in the caddy/nats exemplars).
RUN set -o pipefail \
    && export GOTOOLCHAIN="go${GO_TOOLCHAIN}" GOSUMDB=sum.golang.org \
    && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        -tags="${GOTAGS}" \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 2: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="coredns"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="coredns ${VERSION} built from source on minimal base"

# Runtime deps: ca-certificates only (TLS roots for forward-over-TLS / DoH
# upstreams; the official distroless base ships the same bundle).
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 coredns \
    && useradd -r -u 10001 -g coredns -d / -s /usr/sbin/nologin coredns \
    && mkdir -p /etc/coredns

# Same env as the official image (distroless sets it; on debian this is the
# default bundle path anyway — kept for exact parity).
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

# Binary at /coredns, exactly like the official image.
COPY --from=builder /out/coredns /coredns

EXPOSE 53 53/udp

# Default config (no Corefile) serves whoami on .:53 over UDP and TCP — probe
# the TCP listener. Custom Corefiles that move off :53 should override this.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/53"]

# Non-root uid 10001 (official uses distroless nonroot 65532). Binding :53
# works via the setcap'd binary (mirroring official) and, under plain Docker,
# via the default net.ipv4.ip_unprivileged_port_start=0 sysctl.
USER coredns:coredns

WORKDIR /

# ENTRYPOINT-only with no CMD, mirroring the official image exactly — args
# (e.g. -conf /etc/coredns/Corefile) append identically on hardened and vanilla.
ENTRYPOINT ["/coredns"]
