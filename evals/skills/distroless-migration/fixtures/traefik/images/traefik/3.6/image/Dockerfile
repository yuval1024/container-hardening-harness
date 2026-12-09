# SafeContainers - Traefik 3.6
#
# Builds traefik from source at a pinned tag whose commit hash is verified
# (Chainguard melange "expected-commit" practice). The dashboard webui assets
# are built from the same checkout with the exact node image upstream pins in
# webui/buildx.Dockerfile (release CI: .github/workflows/template-webui.yaml).
#
# Class-B upstream testing (fallback — see ../../TESTING.md): the `test` build
# stage runs the official `go test` unit suite on the SAME checkout and
# toolchain that produced the shipped binary. The A-embedded integration/
# suite (execs an external binary) needs a host docker daemon + host netns +
# fixed host ports and is run by upstream as 12x90-minute CI shards — it is
# not runnable inside one runner here.
#
# Build:
#   docker build --build-arg VERSION=3.6.22 -t localhost/safecontainers/traefik:3.6.22-hardened .
#
# Upstream quick tests (Class B):
#   docker build --target test --build-arg TEST_PKGS='./pkg/config/...' .
#
# NOTE: the official Docker Hub image (github.com/traefik/traefik-library-image)
# does NOT compile traefik — it copies the prebuilt release binary onto alpine
# and apk-installs ca-certificates + tzdata. We build from source deliberately,
# mirroring the release build flags from .goreleaser.yml.tmpl (rendered by
# `go run ./internal/release` in the release workflow) at this tag. See
# BUILD.md for the full delta.

ARG VERSION=3.6.22
# Commit of lightweight tag v${VERSION}: git ls-remote refs/tags/v3.6.22
ARG COMMIT=e15c8f86ba7370d01f529682f3b28d2f1d2bb4b5
# Release codename for the 3.6 line (release.yaml env CODENAME at this tag)
ARG CODENAME=ramequin
# From go.mod of the exact tag: go 1.25.0 (.go-version: 1.25)
ARG GO_VERSION=1.25
# From webui/buildx.Dockerfile at the exact tag
ARG NODE_IMAGE=node:24-alpine3.22

# =============================================================================
# Stage 1: source — pinned, commit-verified checkout (shared by webui + builder)
# =============================================================================
FROM golang:${GO_VERSION}-alpine AS source

RUN apk add --no-cache git

ARG VERSION
ARG COMMIT

WORKDIR /src
RUN git clone --depth 1 --branch "v${VERSION}" https://github.com/traefik/traefik.git . \
    && test "$(git rev-parse HEAD)" = "${COMMIT}" \
        || (echo "FATAL: tag v${VERSION} resolved to $(git rev-parse HEAD), expected ${COMMIT}" && exit 1)

COPY patches/ /patches/
RUN if ls /patches/*.patch 1>/dev/null 2>&1; then \
        for patch in /patches/*.patch; do \
            echo "Applying patch: $patch"; \
            git apply "$patch" || exit 1; \
        done; \
    fi

# =============================================================================
# Stage 2: webui — dashboard assets (embedded into the binary via webui/embed.go)
# The repo ships webui/static/ EMPTY (placeholder .md only); the release builds
# the assets with node + corepack yarn (pinned by webui/package.json
# "packageManager") and `yarn build` (vite; outDir ./static). yarn.lock +
# .yarnrc.yml (enableScripts: false) pin and sandbox the dependency install.
# Release CI additionally runs `yarn tsc && yarn lint` — validation only, no
# codegen — omitted here.
# =============================================================================
FROM ${NODE_IMAGE} AS webui

ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
WORKDIR /src/webui
COPY --from=source /src/webui/ ./
RUN corepack enable \
    && yarn install --immutable \
    && yarn build \
    && test -f static/index.html

# =============================================================================
# Stage 3: builder
# =============================================================================
FROM source AS builder

ARG VERSION
ARG CODENAME

COPY --from=webui /src/webui/static/ ./webui/static/

# Build flags mirror the official release builds (.goreleaser.yml.tmpl at this
# tag, rendered by `go run ./internal/release`): CGO_ENABLED=0, -trimpath,
# ldflags "-s -w -X pkg/version.{Version,Codename,BuildDate}", main
# ./cmd/traefik. Version is stamped WITHOUT the v prefix (goreleaser
# {{.Version}} semantics; official `traefik version` prints "Version: 3.6.22").
# `go generate` (docs reference files, not embedded in the binary) is skipped.
RUN CGO_ENABLED=0 go build \
        -trimpath \
        -ldflags "-s -w \
            -X github.com/traefik/traefik/v3/pkg/version.Version=${VERSION} \
            -X github.com/traefik/traefik/v3/pkg/version.Codename=${CODENAME} \
            -X github.com/traefik/traefik/v3/pkg/version.BuildDate=$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        -o /out/traefik ./cmd/traefik \
    && (ldd /out/traefik 2>&1 | grep -qi "not a" || ! ldd /out/traefik 2>/dev/null) \
    && /out/traefik version \
    && /out/traefik version | grep -Eq "^Version:[[:space:]]+${VERSION}$"

# =============================================================================
# Stage: test (Class B upstream tests — NOT part of the shipped image)
# Same checkout + toolchain + CGO_ENABLED=0 as the binary above.
#   TEST_PKGS: packages to test (default = quick config/routing/middleware set;
#              full unit scope per upstream `make test-unit` is
#              './pkg/... ./cmd/...')
#   TEST_RUN:  -run regex; empty means all tests in TEST_PKGS
# =============================================================================
FROM builder AS test
ARG TEST_PKGS='./pkg/config/... ./pkg/muxer/... ./pkg/middlewares/headers/...'
ARG TEST_RUN=
ARG TEST_TIMEOUT=30m
# set -o pipefail: without it, `| tee` masks go test failures (busybox ash
# supports pipefail; verified in the caddy exemplar).
RUN set -o pipefail \
    && CGO_ENABLED=0 go test -count=1 -vet=off -timeout "${TEST_TIMEOUT}" \
        ${TEST_RUN:+-run "${TEST_RUN}"} ${TEST_PKGS} 2>&1 | tee /out/go-test.log

# =============================================================================
# Stage 4: Runtime
# =============================================================================
FROM debian:bookworm-slim

ARG VERSION

LABEL org.opencontainers.image.title="traefik"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.vendor="SafeContainers"
LABEL org.opencontainers.image.description="traefik ${VERSION} built from source on minimal base"

# Runtime deps mirror the official image's apk set: ca-certificates (TLS roots
# for ACME/upstreams), tzdata (time zones for e.g. time-based log fields).
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -r -g 10001 traefik \
    && useradd -r -u 10001 -g traefik -d /etc/traefik -s /usr/sbin/nologin traefik \
    && mkdir -p /etc/traefik \
    && chown -R traefik:traefik /etc/traefik

COPY --from=builder /out/traefik /usr/local/bin/traefik
# Same entrypoint semantics as the official Docker Hub image
# (traefik-library-image): flags or traefik subcommands as the container
# command are forwarded to the traefik binary.
COPY --chmod=0755 entrypoint.sh /entrypoint.sh

# Official image EXPOSEs 80 only; mirrored here.
EXPOSE 80

# With no configuration traefik creates a default entrypoint on :80 (404 on
# unmatched routes) — probe TCP connect only, not the HTTP status, so the
# probe also holds for custom entrypoint configs that keep :80.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/80"]

# Non-root (uid 10001) — the official image runs as root. Binding :80 works
# because Docker sets net.ipv4.ip_unprivileged_port_start=0 inside containers
# (>= 20.10); with --network=host the host sysctl applies instead.
# WORKDIR is the traefik-owned config dir so relative default paths (e.g. ACME
# storage acme.json) land somewhere writable.
USER traefik:traefik
WORKDIR /etc/traefik

ENTRYPOINT ["/entrypoint.sh"]
CMD ["traefik"]
